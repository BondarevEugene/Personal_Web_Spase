"""Omnichannel editor and signed delivery, separate from Telegram/payment control."""
import hashlib
import hmac
import os
import socket
import time
from pathlib import Path
from threading import Thread

import pytest
import uvicorn
from fastapi.testclient import TestClient
from test_bot_control import read as presentation_read
from test_bot_control import receipt as presentation_receipt
from test_creative_content_studio import db_ready, operator, registered  # noqa: F401
from test_fleet_direct import SECRET, heartbeat, signed_raw

from portal import bot_channels_contract as contract
from portal import fleet_direct as direct
from portal.bot_channel_routes import ADMIN_PATH
from server import app


def headers(nonce):
    stamp = str(int(time.time()))
    data = f"GET\n{contract.PATH}\n{stamp}\n{nonce}\n456".encode()
    return {"X-Timestamp": stamp, "X-Nonce": nonce, "X-Bot-Id": "456",
            "X-Signature": hmac.digest(SECRET.encode(), data, "sha256").hex()}


def read(client, nonce):
    result = client.get(contract.PATH, headers=headers(nonce))
    assert result.status_code == 200, result.text
    assert result.headers[contract.SIGNATURE_HEADER] == hmac.digest(
        SECRET.encode(), contract.DOMAIN + nonce.encode() + b"\n" + result.content, "sha256",
    ).hex()
    return result


def receipt(client, response, nonce, *, inventory=None, digest=None, domain=contract.RECEIPT):
    if inventory is None:
        inventory = contract.empty_inventory()
        inventory["whatsapp"]["checks"] = dict.fromkeys(contract.CHANNELS["whatsapp"], True)
        inventory["whatsapp"]["activity"] = {"state": "handled", "at": int(time.time()) // 60 * 60}
        inventory["instagram"]["checks"] = dict.fromkeys(contract.CHANNELS["instagram"], False)
    body = contract.encode({
        "bot_id": 456, "version": response.json()["version"], "nonce": nonce,
        "digest": digest or hashlib.sha256(response.content).hexdigest(), "inventory": inventory,
    })
    stamp = str(int(time.time()))
    return client.post(contract.PATH + "/receipt", content=body, headers={
        "X-Timestamp": stamp, "X-Signature": hmac.digest(
            SECRET.encode(), domain + stamp.encode() + b"\n" + body, "sha256",
        ).hex(),
    })


def form(client, rev, action, **extra):
    assert client.get(ADMIN_PATH).status_code == 200
    return client.post(ADMIN_PATH, follow_redirects=False, data={
        "csrf_token": client.cookies.get("omni_portal_csrf"), "revision": str(rev), "action": action, **extra,
    })


def draft():
    data = {f"{channel}_fallback": "en" for channel in contract.CHANNELS}
    data.update({f"{channel}_{lang}_{field}": "" for channel in contract.CHANNELS
                 for lang in contract.LANGUAGES for field in contract.FIELDS})
    data["whatsapp_fallback"] = "ru"
    data["whatsapp_ru_welcome"] = "Добро пожаловать"
    data["whatsapp_ru_cta"] = "Открыть мастерскую"
    data["suppress_whatsapp_preview"] = "1"
    return data


def test_channel_wire_separate_from_previous_control(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.setenv(direct.SECRET_ENV, SECRET)
    sender = TestClient(app)
    owner = operator(monkeypatch)
    ordinary = registered("channelvisitor")
    assert ordinary.get(ADMIN_PATH).status_code == 403
    assert sender.get(contract.PATH).status_code == 403
    assert sender.get(contract.PATH, headers=headers("1" * 32)).status_code == 409
    assert owner.post(ADMIN_PATH, data={"action": "save"}).status_code == 403
    raw = heartbeat()
    assert sender.post("/api/v1/events", content=raw, headers=signed_raw(raw)).status_code == 200
    assert SECRET not in owner.get(ADMIN_PATH).text
    assert "Нет свежих данных" in owner.get(ADMIN_PATH).text
    assert form(owner, 0, "preview", **draft()).status_code == 200
    assert read(sender, "2" * 32).json()["version"] == 0
    assert form(owner, 0, "save", **draft()).status_code == 303
    assert form(owner, 0, "save", **draft()).status_code == 409
    # A v1 payment/presentation receipt must NOT unlock the channels publisher.
    prior = presentation_read(sender, "8" * 32)
    assert presentation_receipt(sender, prior, "8" * 32).status_code == 204
    assert form(owner, 1, "publish", confirm="1").status_code == 409
    result = read(sender, "3" * 32)
    assert receipt(sender, result, "3" * 32, digest="a" * 64).status_code == 409
    assert receipt(sender, result, "3" * 32, domain=b"BOT-PRESENTATION-RECEIPT-V1\n").status_code == 403
    wrong = contract.empty_inventory()
    wrong["whatsapp"]["checks"]["token_value"] = "should-never-be-stored"
    assert receipt(sender, result, "3" * 32, inventory=wrong).status_code == 422
    assert receipt(sender, result, "3" * 32).status_code == 204
    assert receipt(sender, result, "3" * 32).status_code == 409
    page = owner.get(ADMIN_PATH).text
    for phrase in ("Локальные параметры заполнены", "Настройка не завершена",
                   "Внешняя авторизация: не проверена", "Локальная обработка завершена"):
        assert phrase in page
    assert "should-never-be-stored" not in page
    assert form(owner, 1, "publish", confirm="1").status_code == 303
    result = read(sender, "4" * 32)
    assert result.json()["version"] == 1
    assert result.json()["content"]["channels"]["whatsapp"]["locales"]["ru"]["welcome"] == "Добро пожаловать"
    assert result.json()["content"]["suppress_whatsapp_preview"] is True
    assert presentation_read(sender, "7" * 32).json()["version"] == 0
    assert "Другая версия" in owner.get(ADMIN_PATH).text
    assert receipt(sender, result, "4" * 32).status_code == 204
    assert "Версия подтверждена" in owner.get(ADMIN_PATH).text
    assert form(owner, 2, "rollback", confirm="1", version="0").status_code == 303
    assert read(sender, "5" * 32).json()["version"] == 0
    for invalid in [
        dict(draft(), whatsapp_ru_cta="https://evil.example"),
        dict(draft(), telegram_ru_cta="unexpected"),
        dict(draft(), discord_en_cta="@everyone"),
    ]:
        assert form(owner, 3, "save", **invalid).status_code == 422
    assert form(owner, 3, "rollback", confirm="1", version="999").status_code == 422
    assert form(owner, 3, "rollback", confirm="1", version="1").status_code == 303
    assert read(sender, "6" * 32).json()["version"] == 1


def test_mobile_channel_editor_preview_and_save(db_ready, monkeypatch):  # noqa: F811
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
                page.context.add_cookies([{"name": key, "value": value, "url": origin}
                                          for key, value in owner.cookies.items()])
                page.goto(origin + ADMIN_PATH)
                browser_api.expect(page.get_by_role("heading", name="Каналы связи", exact=True)).to_be_visible()
                assert page.locator(".bc-channel-overview .bc-channel-tile").count() == 6
                page.locator('textarea[name="whatsapp_ru_welcome"]').fill("Добро пожаловать")
                page.locator('input[name="whatsapp_ru_cta"]').fill("Открыть мастерскую")
                page.locator('select[name="whatsapp_fallback"]').select_option("ru")
                page.get_by_role("button", name="Предпросмотр").click()
                browser_api.expect(page.get_by_role("heading", name="Предпросмотр черновика")).to_be_visible()
                browser_api.expect(page.locator("#channel-preview").get_by_text("Добро пожаловать", exact=True)).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.get_by_role("button", name="Сохранить черновик").click()
                browser_api.expect(page.locator('textarea[name="whatsapp_ru_welcome"]')).to_have_value("Добро пожаловать")
                assert page.get_by_role("button", name="Опубликовать").is_disabled()
                for width in (320, 390, 1440):
                    page.set_viewport_size({"width": width, "height": 780})
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                if path := os.getenv("OMNI_CHANNELS_SCREENSHOT"):
                    page.set_viewport_size({"width": 390, "height": 780})
                    page.screenshot(path=path, full_page=True)
        finally:
            server.should_exit = True
            thread.join(5)
