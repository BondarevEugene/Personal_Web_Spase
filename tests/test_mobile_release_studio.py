"""Exercise authenticated administration and the actual public update-manifest route."""
import os
import socket
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_creative_content_studio import db_ready, operator, registered  # noqa: F401
from test_mobile_release_core import PIN, TOKEN, configured, receipt  # noqa: F401

from portal import mobile_releases as r
from portal.db import session_factory
from portal.models import Customer
from server import app

ROOT = "/admin/sites/mobile"
MANIFEST = r.MANIFEST_PATH
INGEST = r.INGEST_PATH
AUTH = {"Authorization": "Bearer " + TOKEN}


def _owner(monkeypatch):
    client = operator(monkeypatch)
    with session_factory()() as db:
        owner = db.scalar(select(Customer).where(Customer.username == "creativeowner"))
        monkeypatch.setenv("OMNI_NEXUS_OWNER_ID", owner.id)
    return client


def _form(client, revision, code=4, **kwargs):
    assert client.get(ROOT).status_code == 200
    return {
        "csrf_token": client.cookies["omni_portal_csrf"], "revision": revision,
        "version_code": code, **kwargs,
    }


def test_owner_permissions_and_fail_closed_default(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.delenv(r.TOKEN_ENV, raising=False)
    monkeypatch.delenv(r.PIN_ENV, raising=False)
    guest = TestClient(app)
    assert guest.get(ROOT, follow_redirects=False).headers["location"] == "/account/login?next=" + ROOT
    assert guest.get(MANIFEST).status_code == 404
    assert guest.get(MANIFEST).headers["cache-control"] == "no-store"
    assert guest.post(INGEST, headers=AUTH, json=receipt()).status_code == 503
    basic = registered("ordinarymobile")
    assert basic.get(ROOT).status_code == 403
    admin = operator(monkeypatch)
    assert admin.get(ROOT).status_code == 403
    assert ROOT not in admin.get("/admin/sites").text
    with session_factory()() as db:
        owner = db.scalar(select(Customer).where(Customer.username == "creativeowner"))
        monkeypatch.setenv("OMNI_NEXUS_OWNER_ID", owner.id)
    assert ROOT in admin.get("/admin/sites").text
    page = admin.get(ROOT)
    assert page.status_code == 200 and "Нет зарегистрированных сборок" in page.text
    assert "private, no-store" == page.headers["cache-control"]
    assert "Content-Security-Policy" in page.headers
    assert guest.get(MANIFEST).json() == {"error": "no_release"}
    assert ROOT not in guest.get("/sitemap").text


def test_ci_ingest_and_owner_publish_verified_bytes_only(db_ready, configured, monkeypatch):  # noqa: F811
    owner = _owner(monkeypatch)
    client = TestClient(app)
    assert client.post(INGEST, json=receipt()).status_code == 401
    assert client.post(INGEST, headers=AUTH, content=b"{}").status_code == 415
    assert client.post(INGEST, headers={**AUTH, "Content-Type": "application/json"},
                       content=b"x" * (r.MAX_BODY + 1)).status_code == 413
    assert client.post(INGEST, headers=AUTH, json=receipt(signer_sha256="2" * 64)).status_code == 422
    assert client.post(INGEST, headers=AUTH, json=receipt(launch_verified=False)).status_code == 422
    assert client.post(INGEST, headers=AUTH, json=receipt()).json() == {
        "version_code": 4, "status": "candidate", "created": True,
    }
    assert client.post(INGEST, headers=AUTH, json=receipt()).json()["created"] is False
    assert client.post(INGEST, headers=AUTH, json=receipt(notes="changed")).status_code == 409
    assert client.get(MANIFEST).status_code == 404
    assert "Кандидат" in owner.get(ROOT).text
    calls = []

    def broken(row, mode):
        calls.append((row.version_code, mode))
        raise r.ReleaseError("asset_mismatch")

    monkeypatch.setattr(r, "verify_asset", broken)
    form = _form(owner, 1, visibility="public", confirm="publish")
    assert owner.post(ROOT + "/publish", data={**form, "csrf_token": "wrong"}).status_code == 403
    assert owner.post(ROOT + "/publish", data={**form, "confirm": "no"}).status_code == 422
    assert not calls
    response = owner.post(ROOT + "/publish", data=form)
    assert response.status_code == 200 and "SHA-256 не совпадают" in response.text
    assert calls == [(4, "public")] and client.get(MANIFEST).status_code == 404

    def verified(row, mode):
        calls.append((row.version_code, mode))

    monkeypatch.setattr(r, "verify_asset", verified)
    form = _form(owner, 1, visibility="public", confirm="publish")
    response = owner.post(ROOT + "/publish", data=form)
    assert response.status_code == 200 and "Предложение обновления опубликовано" in response.text
    offer = client.get(MANIFEST)
    assert offer.status_code == 200 and offer.json()["version_code"] == 4
    assert set(offer.json()) == {
        "schema", "app", "platform", "channel", "package", "version_code", "version_name",
        "sha256", "signer_sha256", "bytes", "url", "published_at", "notes",
    }
    assert TOKEN not in offer.text and "source_commit" not in offer.text
    assert offer.headers["cache-control"] == "no-store"
    form = _form(owner, 2, confirm="withdraw")
    assert owner.post(ROOT + "/withdraw", data={**form, "revision": 1}).status_code == 200
    assert client.get(MANIFEST).status_code == 200
    form = _form(owner, 2, confirm="withdraw")
    assert "Предложение обновления отозвано" in owner.post(ROOT + "/withdraw", data=form).text
    assert client.get(MANIFEST).status_code == 404
    assert client.post(INGEST, json=receipt(3), headers=AUTH).status_code == 409
    assert client.post(INGEST, json=receipt(5), headers=AUTH).status_code == 201
    assert "Понижение версии запрещено" in owner.get(ROOT).text


def test_owner_visual_mobile_and_desktop(db_ready, configured, monkeypatch):  # noqa: F811
    import uvicorn
    api = pytest.importorskip("playwright.sync_api")
    owner = _owner(monkeypatch)
    assert TestClient(app).post(INGEST, headers=AUTH, json=receipt()).status_code == 201
    monkeypatch.setattr(r, "verify_asset", lambda row, mode: None)
    with socket.socket() as listener, api.sync_playwright() as playwright:
        chromium = os.getenv("OMNI_TEST_CHROMIUM") or playwright.chromium.executable_path
        if not Path(chromium).is_file():
            if os.getenv("OMNI_REQUIRE_WEB_BROWSER"):
                pytest.fail("Chromium unavailable")
            pytest.skip("Chromium unavailable")
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and time.monotonic() < deadline:
                time.sleep(.02)
            assert server.started
            with playwright.chromium.launch(executable_path=chromium, args=["--no-sandbox"]) as browser:
                for width in (320, 390, 1440):
                    page = browser.new_page(viewport={"width": width, "height": 900})
                    page.context.add_cookies([{"name": k, "value": v, "url": origin} for k, v in owner.cookies.items()])
                    page.goto(origin + "/admin/sites")
                    page.get_by_role("link", name="Mobile Release Studio").click()
                    page.get_by_role("heading", name="Mobile Release Studio").wait_for(state="visible")
                    page.get_by_role("heading", name="Конвейер релиза").wait_for(state="visible")
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    page.get_by_text("Паспорт сборки и контрольная сумма").click()
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    if width == 1440:
                        page.get_by_label("Проверить APK и сделать").check()
                        page.get_by_role("button", name="Проверить и выпустить").click()
                        page.get_by_text("Предложение обновления опубликовано.").wait_for(state="visible")
                        assert page.get_by_role("button", name="Отозвать предложение").is_visible()
                        page.get_by_label("Отозвать обновление").check()
                        page.get_by_role("button", name="Отозвать предложение").click()
                        page.get_by_text("Предложение обновления отозвано.", exact=False).first.wait_for(state="visible")
                    page.close()
        finally:
            server.should_exit = True
            thread.join(5)
