"""Test the real admin page and signed pull/receipt against a migrated SQLite DB."""
import hashlib
import hmac
import time

from fastapi.testclient import TestClient
from test_creative_content_studio import db_ready, operator, registered  # noqa: F401
from test_fleet_direct import SECRET, heartbeat, signed_raw

from portal import fleet_direct as direct
from portal.bot_control_contract import DOMAIN, FIELDS, LANGUAGES, PATH, RECEIPT, encode
from portal.bot_control_routes import ADMIN_PATH
from server import app


def headers(nonce):
    stamp = str(int(time.time()))
    intent = f"GET\n{PATH}\n{stamp}\n{nonce}\n456".encode()
    return {"X-Timestamp": stamp, "X-Nonce": nonce, "X-Bot-Id": "456",
            "X-Signature": hmac.digest(SECRET.encode(), intent, "sha256").hex()}


def read(client, nonce):
    response = client.get(PATH, headers=headers(nonce))
    assert response.status_code == 200, response.text
    assert response.headers["X-Presentation-Signature"] == hmac.digest(
        SECRET.encode(), DOMAIN + nonce.encode() + b"\n" + response.content, "sha256",
    ).hex()
    return response


def receipt(client, result, nonce, digest=None):
    body = encode({"bot_id": 456, "version": result.json()["version"], "nonce": nonce,
                   "digest": digest or hashlib.sha256(result.content).hexdigest(),
                   "inventory": {"wayforpay": "test", "mono": "missing", "portmone": "configured", "stars": "local"}})
    stamp = str(int(time.time()))
    return client.post(PATH + "/receipt", content=body, headers={
        "X-Timestamp": stamp, "X-Signature": hmac.digest(
            SECRET.encode(), RECEIPT + stamp.encode() + b"\n" + body, "sha256",
        ).hex(),
    })


def form(client, rev, action, **extra):
    page = client.get(ADMIN_PATH)
    assert page.status_code == 200, page.text
    return client.post(ADMIN_PATH, follow_redirects=False, data={
        "csrf_token": client.cookies.get("omni_portal_csrf"), "revision": str(rev), "action": action, **extra,
    })


def draft():
    data = {f"{lang}_{field}": "" for lang in LANGUAGES for field in FIELDS}
    data["ru_home_menu"] = "Новое меню"
    data["ru_home_intro"] = "Коротко\nПонятно"
    data["wayforpay_first"] = "1"
    return data


def test_control_isolated_and_versioned(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.setenv(direct.SECRET_ENV, SECRET)
    sender = TestClient(app)
    owner = operator(monkeypatch)
    ordinary = registered("presentationvisitor")
    assert ordinary.get(ADMIN_PATH).status_code == 403
    assert sender.get(PATH).status_code == 403
    assert sender.get(PATH, headers=headers("1" * 32)).status_code == 409
    assert owner.post(ADMIN_PATH, data={"action": "save"}).status_code == 403
    raw = heartbeat()
    assert sender.post("/api/v1/events", content=raw, headers=signed_raw(raw)).status_code == 200
    assert SECRET not in owner.get(ADMIN_PATH).text
    assert form(owner, 0, "preview", **draft()).status_code == 200
    assert read(sender, "2" * 32).json()["version"] == 0
    assert form(owner, 0, "save", **draft()).status_code == 303
    assert form(owner, 0, "save", **draft()).status_code == 409
    assert form(owner, 1, "publish", confirm="1").status_code == 409
    result = read(sender, "3" * 32)
    assert receipt(sender, result, "3" * 32, digest="a" * 64).status_code == 409
    assert receipt(sender, result, "3" * 32).status_code == 204
    assert receipt(sender, result, "3" * 32).status_code == 409
    assert form(owner, 1, "publish", confirm="1").status_code == 303
    result = read(sender, "4" * 32)
    obj = result.json()
    assert obj["version"] == 1 and obj["content"]["locales"]["ru"]["home_menu"] == "Новое меню"
    assert obj["content"]["wayforpay_first"] is True
    assert "Подтверждено ботом" not in owner.get(ADMIN_PATH).text
    assert receipt(sender, result, "4" * 32).status_code == 204
    assert "Подтверждено ботом" in owner.get(ADMIN_PATH).text
    assert "Тестовый режим" in owner.get(ADMIN_PATH).text
    assert form(owner, 2, "rollback", confirm="1", version="0").status_code == 303
    assert read(sender, "5" * 32).json()["version"] == 0
    for invalid in [
        dict(draft(), ru_home_intro="<script>bad</script>"),
        dict(draft(), wayforpay_first="on"),
        dict(draft(), unknown="unexpected"),
    ]:
        assert form(owner, 3, "save", **invalid).status_code == 422
    assert form(owner, 3, "rollback", confirm="1", version="999").status_code == 422
    assert form(owner, 3, "rollback", confirm="1", version="1").status_code == 303
    assert read(sender, "6" * 32).json()["version"] == 1


def test_mobile_editor_preview_without_overflow(db_ready, monkeypatch):  # noqa: F811
    import os
    import socket
    from pathlib import Path
    from threading import Thread

    import pytest
    import uvicorn

    owner = operator(monkeypatch)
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
            with playwright.chromium.launch(executable_path=chromium, args=["--no-sandbox"]) as browser:
                page = browser.new_page(viewport={"width": 360, "height": 780})
                page.context.add_cookies([{"name": k, "value": v, "url": origin} for k, v in owner.cookies.items()])
                page.goto(origin + ADMIN_PATH)
                browser_api.expect(page.get_by_role("heading", name="Контент и оплата")).to_be_visible()
                page.locator('input[name="ru_home_menu"]').fill("Новое меню!")
                page.get_by_role("button", name="Предпросмотр").click()
                browser_api.expect(page.get_by_role("heading", name="Предпросмотр черновика")).to_be_visible()
                browser_api.expect(page.locator("#preview .bc-demo-button").filter(has_text="Новое меню!")).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.get_by_role("button", name="Сохранить черновик").click()
                browser_api.expect(page.locator('input[name="ru_home_menu"]')).to_have_value("Новое меню!")
                assert page.get_by_role("button", name="Опубликовать").is_disabled()
                if path := os.environ.get("OMNI_BOT_CONTROL_SCREENSHOT"):
                    page.screenshot(path=path, full_page=True)
        finally:
            server.should_exit = True
            thread.join(5)
