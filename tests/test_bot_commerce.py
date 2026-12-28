"""Commercial policy: dedicated owner, safe release lifecycle and real signed HTTP receipt."""
import hashlib
import hmac
import time

from fastapi.testclient import TestClient
from test_bot_control import read as presentation_read
from test_bot_control import receipt as presentation_receipt
from test_creative_content_studio import db_ready, operator, registered  # noqa: F401
from test_fleet_direct import SECRET, heartbeat, signed_raw

from portal import bot_commerce_contract as contract
from portal import fleet_direct as direct
from portal.bot_commerce_routes import ADMIN_PATH, HUB_PATH, OWNER_ENV
from server import app


def read(client, nonce):
    stamp = str(int(time.time()))
    intent = f"GET\n{contract.PATH}\n{stamp}\n{nonce}\n456".encode()
    result = client.get(contract.PATH, headers={
        "X-Timestamp": stamp, "X-Nonce": nonce, "X-Bot-Id": "456",
        "X-Signature": hmac.digest(SECRET.encode(), intent, "sha256").hex(),
    })
    assert result.status_code == 200, result.text
    assert result.headers[contract.SIGNATURE_HEADER] == hmac.digest(
        SECRET.encode(), contract.DOMAIN + nonce.encode() + b"\n" + result.content, "sha256",
    ).hex()
    return result


def receipt(client, result, nonce, *, opted_in=True, gateway="configured", domain=contract.RECEIPT):
    raw = contract.encode({
        "bot_id": 456, "nonce": nonce, "version": result.json()["version"],
        "digest": hashlib.sha256(result.content).hexdigest(),
        "inventory": {"opted_in": opted_in, "gateway": gateway, "default_uah": "125.00"},
    })
    stamp = str(int(time.time()))
    return client.post(contract.PATH + "/receipt", content=raw, headers={
        "X-Timestamp": stamp, "X-Signature": hmac.digest(SECRET.encode(),
                                                        domain + stamp.encode() + b"\n" + raw,
                                                        "sha256").hex(),
    })


def form(client, rev, action, **extra):
    assert client.get(ADMIN_PATH).status_code == 200
    return client.post(ADMIN_PATH, follow_redirects=False, data={
        "csrf_token": client.cookies.get("omni_portal_csrf"),
        "revision": str(rev), "action": action, **extra,
    })


def test_commerce_isolated_and_versioned(db_ready, monkeypatch):  # noqa: F811
    import os

    monkeypatch.setenv(direct.SECRET_ENV, SECRET)
    monkeypatch.delenv(OWNER_ENV, raising=False)
    sender = TestClient(app)
    owner = operator(monkeypatch)
    ordinary = registered("commercevisitor")
    assert ordinary.get(HUB_PATH).status_code == 403
    assert ordinary.get(ADMIN_PATH).status_code == 403
    assert sender.get(contract.PATH).status_code == 403
    hub = owner.get(HUB_PATH)
    assert hub.status_code == 200, hub.text
    assert "NumerologicsBot" in hub.text and "Food_Porn" in hub.text
    assert SECRET not in hub.text
    assert form(owner, 0, "save", mode="override", price="150.00").status_code == 403
    monkeypatch.setenv(OWNER_ENV, os.environ["OMNI_SUPPORT_OPERATOR_IDS"])
    raw = heartbeat()
    assert sender.post("/api/v1/events", content=raw, headers=signed_raw(raw)).status_code == 200
    draft = {"mode": "override", "price": "150.00"}
    assert form(owner, 0, "preview", **draft).status_code == 200
    assert read(sender, "1" * 32).json()["version"] == 0
    assert form(owner, 0, "save", **draft).status_code == 303
    assert form(owner, 0, "save", **draft).status_code == 409
    assert form(owner, 1, "publish", confirm="1").status_code == 409
    prior = presentation_read(sender, "2" * 32)
    assert presentation_receipt(sender, prior, "2" * 32).status_code == 204
    assert form(owner, 1, "publish", confirm="1").status_code == 409
    result = read(sender, "3" * 32)
    assert receipt(sender, result, "3" * 32, opted_in=False).status_code == 204
    assert form(owner, 1, "publish", confirm="1").status_code == 409
    result = read(sender, "4" * 32)
    assert receipt(sender, result, "4" * 32, gateway="test").status_code == 204
    assert form(owner, 1, "publish", confirm="1").status_code == 409
    result = read(sender, "5" * 32)
    assert receipt(sender, result, "5" * 32, domain=b"wrong").status_code == 403
    assert receipt(sender, result, "5" * 32).status_code == 204
    assert receipt(sender, result, "5" * 32).status_code == 409
    assert form(owner, 1, "publish").status_code == 422
    assert form(owner, 1, "publish", confirm="1").status_code == 303
    result = read(sender, "6" * 32)
    assert result.json() == {"version": 1, "content": {
        "menu_wayforpay": {"mode": "override", "price_uah": "150.00"},
    }}
    assert receipt(sender, result, "6" * 32).status_code == 204
    assert "Подтверждено ботом" in owner.get(ADMIN_PATH).text
    assert form(owner, 2, "rollback", confirm="1", version="0").status_code == 303
    assert read(sender, "7" * 32).json()["version"] == 0
    for mode, price in (("override", "0.00"), ("override", "NaN"), ("override", "1e4"),
                        ("override", "100000.01"), ("pause", "1.00"), ("local", "1.00")):
        assert form(owner, 3, "save", mode=mode, price=price).status_code == 422
    assert form(owner, 3, "save", mode="pause", price="", secret="forbidden").status_code == 422


def test_control_hub_and_policy_mobile_browser(db_ready, monkeypatch):  # noqa: F811
    import os
    import socket
    from pathlib import Path
    from threading import Thread

    import pytest
    import uvicorn

    owner = operator(monkeypatch)
    monkeypatch.setenv(OWNER_ENV, os.environ["OMNI_SUPPORT_OPERATOR_IDS"])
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
                for width in (320, 390, 1440):
                    page = browser.new_page(viewport={"width": width, "height": 800})
                    page.context.add_cookies([{"name": k, "value": v, "url": origin} for k, v in owner.cookies.items()])
                    page.goto(origin + HUB_PATH)
                    browser_api.expect(page.get_by_role("heading", name="Центр управления ботами")).to_be_visible()
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    page.goto(origin + ADMIN_PATH)
                    page.locator('select[name="mode"]').select_option("override")
                    page.locator('input[name="price"]').fill("125.00")
                    page.get_by_role("button", name="Предпросмотр").click()
                    browser_api.expect(page.get_by_role("heading", name="До → После")).to_be_visible()
                    browser_api.expect(page.get_by_role("button", name="Опубликовать")).to_be_disabled()
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    page.close()
        finally:
            server.should_exit = True
            thread.join(timeout=5)


def test_direct_operator_links_get_html_login_and_restore_target(db_ready, monkeypatch):  # noqa: F811
    operator(monkeypatch)
    guest = TestClient(app)
    paths = (
        HUB_PATH, ADMIN_PATH, "/admin/fleet", "/admin/fleet/food_porn/presentation",
        "/admin/fleet/food_porn/channels", "/admin/fleet/food_porn/passport",
        "/admin/fleet/web_factory/passport", "/automation/canvas/managed/food-porn-menu-steps",
        "/automation/canvas/managed/food-porn-storefront",
        "/automation/canvas/managed/web-factory-confirmation",
    )
    for path in paths:
        challenge = guest.get(path + "?next=https://bad.invalid", follow_redirects=False)
        assert challenge.status_code == 303
        assert challenge.headers["location"] == "/account/login?next=" + path
        login = guest.get(challenge.headers["location"])
        assert login.status_code == 200
        assert login.headers["content-type"].startswith("text/html")
        assert f'name="next" value="{path}"' in login.text
    # Actual form submission, with the session cookie and existing operator role.
    guest.get("/account/login", params={"next": HUB_PATH})
    result = guest.post("/account/login", follow_redirects=False, data={
        "csrf_token": guest.cookies["omni_portal_csrf"],
        "login": "creativeowner", "password": "Strong-Password-2026", "next": HUB_PATH,
    })
    assert result.status_code == 303 and result.headers["location"] == HUB_PATH
    assert guest.get(HUB_PATH).status_code == 200
    assert registered("controlvisitor").get(HUB_PATH).status_code == 403
    # The login allowlist must not accept URLs or new API/runtime destinations.
    for target in ("//bad.invalid", "https://bad.invalid", HUB_PATH + "?next=//bad.invalid", contract.PATH):
        login = guest.get("/account/login", params={"next": target})
        assert 'name="next"' not in login.text
    sender = TestClient(app)
    monkeypatch.setenv(direct.SECRET_ENV, SECRET)
    assert sender.get(contract.PATH, follow_redirects=False).status_code == 403
    assert sender.get("/automation/canvas/managed/food-porn-menu-steps/runtime",
                      follow_redirects=False).status_code == 401
    assert sender.post(ADMIN_PATH, data={"action": "save"}, follow_redirects=False).status_code == 403
