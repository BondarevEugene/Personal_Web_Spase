"""Exercise the operator registry and the separate machine-only pricing contract."""

import os
import socket
import time
from threading import Thread

import pytest
import uvicorn
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_creative_content_studio import db_ready, operator, registered  # noqa: F401

from portal.db import session_factory
from portal.models import Customer
from portal.numerologics_pricing import OWNER_ENV, TOKEN_ENV, PricingRevision
from portal.security import CSRF_COOKIE
from server import app

REGISTRY = "/admin/fleet/registry"
EDIT = REGISTRY + "/numerologicsbot/pdf-pricing"
API = "/api/internal/bots/numerologicsbot/pdf-pricing"
FIXTURE_TOKEN = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaAA"


def owner_client(monkeypatch):
    client = operator(monkeypatch)
    with session_factory()() as db:
        actor = db.scalar(select(Customer).where(Customer.username == "creativeowner"))
    monkeypatch.setenv(OWNER_ENV, actor.id)
    return client, actor.id


def form(client, **overrides):
    return {
        "csrf_token": client.cookies[CSRF_COOKIE], "mode": "paid", "amount": "7", "revision": "0", **overrides,
    }


def test_policy_machine_auth_is_separate_and_default_free(db_ready, monkeypatch):  # noqa: F811
    owner, _ = owner_client(monkeypatch)
    monkeypatch.delenv(TOKEN_ENV, raising=False)
    assert owner.get(API).status_code == 401
    header = {"Authorization": "Bearer " + FIXTURE_TOKEN}
    assert owner.get(API, headers=header).status_code == 401
    monkeypatch.setenv(TOKEN_ENV, FIXTURE_TOKEN)
    assert owner.get(API, params={"token": FIXTURE_TOKEN}).status_code == 401
    assert owner.get(API, headers={"Authorization": "Bearer incorrect"}).status_code == 401
    assert owner.get(REGISTRY, headers=header).status_code == 200
    assert TestClient(app).get(REGISTRY, headers=header, follow_redirects=False).status_code == 303
    response = TestClient(app).get(API, headers=header)
    assert response.json() == {"enabled": False, "currency": "XTR", "amount": 10}
    assert response.headers["cache-control"] == "private, no-store"
    assert "authorization" in {part.strip().lower() for part in response.headers["vary"].split(",")}
    assert FIXTURE_TOKEN not in response.text
    assert API not in owner.get("/openapi.json").json()["paths"]
    assert API not in owner.get("/admin/bots/api/openapi.json").json()["paths"]
    assert owner.post(API, headers=header).status_code == 405


def test_owner_only_csrf_versioned_write_and_audit(db_ready, monkeypatch):  # noqa: F811
    owner, owner_id = owner_client(monkeypatch)
    outsider = registered("tariffvisitor")
    with session_factory()() as db:
        visitor = db.scalar(select(Customer).where(Customer.username == "tariffvisitor"))
    assert outsider.get(REGISTRY).status_code == 403
    monkeypatch.setenv("OMNI_SUPPORT_OPERATOR_IDS", f"{owner_id},{visitor.id}")
    monkeypatch.setenv(TOKEN_ENV, FIXTURE_TOKEN)
    assert "Сохранить тариф" not in outsider.get(REGISTRY).text
    assert outsider.post(EDIT, data={"actor_id": owner_id}).status_code == 403
    page = owner.get(REGISTRY)
    assert "Сохранить тариф" in page.text and "Бесплатно" in page.text and FIXTURE_TOKEN not in page.text
    assert owner.post(EDIT, data=form(owner, csrf_token="wrong")).status_code == 403
    for bad in ("0", "1.2", "1e2", "10001", "-1", "٢"):
        assert owner.post(EDIT, data=form(owner, amount=bad)).status_code == 422
    response = owner.post(EDIT, data=form(owner, actor_id=visitor.id), follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == REGISTRY + "#numerologics-tariff"
    assert owner.post(EDIT, data=form(owner, amount="8")).status_code == 409
    gateway = TestClient(app)
    headers = {"Authorization": "Bearer " + FIXTURE_TOKEN}
    assert gateway.get(API, headers=headers).json() == {"enabled": True, "currency": "XTR", "amount": 7}
    assert owner.post(EDIT, data=form(owner, mode="free", revision="1"), follow_redirects=False).status_code == 303
    assert gateway.get(API, headers=headers).json() == {"enabled": False, "currency": "XTR", "amount": 7}
    with session_factory()() as db:
        revisions = list(db.scalars(select(PricingRevision).order_by(PricingRevision.revision)))
        assert [(rev.revision, rev.enabled, rev.amount, rev.actor_id) for rev in revisions] == [
            (1, True, 7, owner_id), (2, False, 7, owner_id),
        ]


def test_mobile_operator_updates_tariff_using_registered_card(db_ready, monkeypatch):  # noqa: F811
    owner, _ = owner_client(monkeypatch)
    browser_api = pytest.importorskip("playwright.sync_api")
    with socket.socket() as listener, browser_api.sync_playwright() as playwright:
        chromium = os.getenv("OMNI_TEST_CHROMIUM") or playwright.chromium.executable_path
        if not os.path.exists(chromium) and not os.getenv("OMNI_REQUIRE_WEB_BROWSER"):
            pytest.skip("Install Playwright Chromium to exercise the mobile tariff form.")
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="warning"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and time.monotonic() < deadline:
                time.sleep(.02)
            assert server.started
            with playwright.chromium.launch(executable_path=chromium) as browser:
                page = browser.new_page(viewport={"width": 360, "height": 780})
                page.context.add_cookies([{"name": k, "value": v, "url": origin} for k, v in owner.cookies.items()])
                page.goto(origin + REGISTRY)
                page.get_by_role("link", name="Тариф NumerologicsBot ↓").click()
                assert page.get_by_role("heading", name="NumerologicsBot · Тариф PDF").is_visible()
                page.get_by_label("Режим выдачи").select_option("paid")
                page.get_by_label("Цена при платном режиме").fill("12")
                with page.expect_response(lambda response: response.url == origin + EDIT) as saved:
                    page.get_by_role("button", name="Сохранить тариф").click()
                assert saved.value.status == 303
                browser_api.expect(page.get_by_text("Платно · 12 ⭐", exact=True)).to_be_visible(timeout=10_000)
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        finally:
            server.should_exit = True
            thread.join(5)
