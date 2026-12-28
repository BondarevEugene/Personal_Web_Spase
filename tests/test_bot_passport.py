"""Bot passports show verified summaries without leaking customer data or control."""
import hmac
import os
import socket
import time
from datetime import UTC, datetime
from pathlib import Path
from threading import Thread
from unittest.mock import Mock

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from test_creative_content_studio import db_ready, operator, registered  # noqa: F401
from test_fleet_direct import SECRET, heartbeat, signed_raw

from portal import bot_passport, operator_attention
from portal.fleet_direct import SECRET_ENV
from portal.fleet_gateway import Observation
from routers import admin
from server import app

PATH = "/admin/fleet/food_porn/passport"


def report():
    return {
        "generated_at": datetime.now(UTC),
        "counts": dict(zip(bot_passport.FOOD_LABELS, (2, 0, 0, 1), strict=True)),
        "passport": {
            "menus_7d": {"created": 12, "ready": 7},
            "build": {"git_sha": "a" * 40, "deployment_id": "12345678-abcd-abcd-abcd-123456789abc",
                      "network_password": "unexpected-secret-value"},
        },
        "raw_details": "customer-phone-and-mail",
    }


def setup_food(monkeypatch):
    monkeypatch.setenv(SECRET_ENV, SECRET)
    fetch = Mock(return_value=report())
    monkeypatch.setattr(bot_passport, "fetch_food_report", fetch)
    client = operator(monkeypatch)
    raw = heartbeat()
    assert TestClient(app).post("/api/v1/events", content=raw, headers=signed_raw(raw)).status_code == 200
    return client, fetch


def test_passport_uses_direct_signal_and_hides_nonallowlisted_fields(db_ready, monkeypatch):  # noqa: F811
    owner, fetch = setup_food(monkeypatch)
    outsider = registered("passportvisitor")
    assert outsider.get(PATH).status_code == 403
    login = TestClient(app).get(PATH, follow_redirects=False)
    assert login.status_code == 303
    assert login.headers["location"] == "/account/login?next=" + PATH
    fetch.assert_not_called()
    assert 'href="' + PATH + '"' in owner.get("/admin/fleet").text
    response = owner.get(PATH)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    assert "Cookie" in {v.strip() for v in response.headers["vary"].split(",")}
    for phrase in ("Паспорт", "Сигнал получен", "456", "Меню начато за 7 дней", "Из них готово",
                   "Оплачено, но файлы не выданы", "12345678-abcd-abcd-abcd-123456789abc"):
        assert phrase.lower() in response.text.lower()
    for secret in (SECRET, "unexpected-secret-value", "customer-phone-and-mail"):
        assert secret not in response.text
    assert "https://t.me/MenuDishesForLove_bot?start=fleet_recovery_payments" in response.text
    assert "https://t.me/MenuDishesForLove_bot?start=fleet_recovery_menu" in response.text
    fetch.assert_called_once_with(SECRET, timeout=4)
    fetch.return_value = None
    text = owner.get(PATH).text
    assert "не вернул свежий снимок" in text and "Из них готово" not in text
    fetch.return_value = {**report(), "passport": None}
    assert "Количество созданных и готовых меню пока не передаётся" in owner.get(PATH).text


def test_observed_identity_can_never_open_own_controls(db_ready, monkeypatch):  # noqa: F811
    owner = operator(monkeypatch)
    monkeypatch.setattr(admin, "fleet_observations", lambda: ([Observation(
        "food_porn", "Client_Bot", "Signal received", 888, "2026-12-18 18:00:00 UTC",
        swarm="<script>outsider</script>", mini_crm_url="https://unexpected.invalid",
    )], ""))
    outsider = registered("observervisitor")
    path = "/admin/fleet/observed/food_porn/passport"
    assert outsider.get(path).status_code == 403
    assert owner.get("/admin/fleet/observed/unknown/passport").status_code == 404
    page = owner.get(path)
    assert page.status_code == 200
    assert "@Client_Bot" in page.text and "Только наблюдение".lower() in page.text.lower()
    assert "888" in page.text and "&lt;script&gt;" in page.text
    assert "Открыть сценарий" not in page.text and "unexpected.invalid" not in page.text
    assert owner.get("/admin/fleet/unknown/passport").status_code == 404


@pytest.mark.parametrize("summary", [
    {"menus_7d": {"created": 4, "ready": 6}, "build": {"git_sha": "<script>", "deployment_id": True}},
    {"menus_7d": {"created": True, "ready": 0}},
    {"menus_7d": {"created": 10, "ready": 1, "list": [1]}},
])
def test_optional_metadata_validated_separately_from_critical_counters(monkeypatch, summary):
    monkeypatch.setattr(bot_passport, "fetch_food_report", lambda *_, **__: {**report(), "passport": summary})
    snapshot = bot_passport.food_telemetry(SECRET)
    assert snapshot["state"] == "known" and snapshot["menus"] is None
    assert snapshot["build"].sha is None and snapshot["build"].deployment_id is None
    assert snapshot["incidents"][0]["count"] == 2


def test_food_passport_preserves_existing_attention_and_only_exposes_safe_data(monkeypatch):
    now = datetime.now(UTC)
    payload = {
        **report(), "version": 1, "bot_key": "food_porn", "generated_at": now.isoformat(),
    }
    calls = []

    def respond(request):
        path = "/internal/omni/v1/attention"
        assert str(request.url) == bot_passport.FOOD_ORIGIN + path
        intent = f"omni.food-porn.attention.v1.{int(now.timestamp())}.GET.{path}".encode()
        assert request.headers["X-Omni-Signature"] == hmac.digest(SECRET.encode(), intent, "sha256").hex()
        calls.append(request.url.path)
        return httpx.Response(200, json=payload)

    with httpx.Client(transport=httpx.MockTransport(respond)) as connector:
        assert operator_attention.fetch_food_attention(SECRET, now=now, client=connector) == payload["counts"]
        source = operator_attention.fetch_food_report
        monkeypatch.setattr(
            bot_passport, "fetch_food_report", lambda key, **_: source(key, now=now, client=connector),
        )
        snapshot = bot_passport.food_telemetry(SECRET)
    assert len(calls) == 2
    assert snapshot["menus"] == {"created": 12, "ready": 7}
    assert snapshot["build"].sha == "a" * 40
    assert "unexpected-secret" not in repr(snapshot) and "customer-phone-and-mail" not in repr(snapshot)


def test_operator_opens_passport_at_phone_width(db_ready, monkeypatch):  # noqa: F811
    owner, _ = setup_food(monkeypatch)
    browser_api = pytest.importorskip("playwright.sync_api")
    with socket.socket() as listener, browser_api.sync_playwright() as playwright:
        chromium = os.getenv("OMNI_TEST_CHROMIUM") or playwright.chromium.executable_path
        if not Path(chromium).exists():
            if os.getenv("OMNI_REQUIRE_WEB_BROWSER"):
                pytest.fail("Chromium required")
            pytest.skip("Chromium unavailable")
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
                page.goto(origin + "/admin/fleet")
                page.get_by_role("link", name="Паспорт Food_Porn ↗").click()
                page.wait_for_url("**" + PATH)
                browser_api.expect(page.get_by_role("heading", name="Food_Porn", exact=True)).to_be_visible()
                browser_api.expect(page.get_by_role("link", name="Открыть сценарий")).to_be_visible()
                browser_api.expect(page.get_by_text("Из них готово")).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                if path := os.environ.get("OMNI_PASSPORT_SCREENSHOT"):
                    page.screenshot(path=path, full_page=True)
        finally:
            server.should_exit = True
            thread.join(5)
