"""Owner-only native handoff, isolated tokens, real protected read model and browser UI."""
import json
import os
import socket
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_creative_content_studio import db_ready, operator, registered  # noqa: F401

from portal import control_mobile as auth
from portal import control_releases as control_registry
from portal.db import session_factory
from portal.models import Customer, GrowthLead, SupportTicket
from routers import control_mobile as routes
from server import app

API = routes.API
DEVICE = routes.DEVICE
SECURITY = routes.SECURITY
MARKER = {"X-Omni-Control": "1"}
PROOF = "p" * 43


@pytest.fixture(autouse=True)
def reset_rate():
    routes._RATE.clear()
    yield
    routes._RATE.clear()


def _owner(monkeypatch):
    client = operator(monkeypatch)
    with session_factory()() as db:
        user = db.scalar(select(Customer).where(Customer.username == "creativeowner"))
        monkeypatch.setenv("OMNI_NEXUS_OWNER_ID", user.id)
    return client


def _start(client=None):
    client = client or TestClient(app)
    r = client.post(API + "/device-start", headers=MARKER, json={"proof_sha256": auth.digest(PROOF)})
    assert r.status_code == 200, r.text
    return r.json()


def _approve(owner, pair, code=None, **values):
    url = DEVICE + "?request=" + pair["challenge"]
    assert owner.get(url).status_code == 200
    form = {"challenge": pair["challenge"], "code": code if code is not None else pair["code"],
            "confirm": "approve", "csrf_token": owner.cookies["omni_portal_csrf"]}
    return owner.post(DEVICE, data={**form, **values})


def _redeem(client, pair, proof=PROOF):
    return client.post(API + "/device-redeem", headers=MARKER, json={
        "challenge": pair["challenge"], "proof": proof,
    })


def _headers(value):
    return {**MARKER, "Authorization": "Bearer " + value}


def test_device_handoff_and_bearer_scope(db_ready, monkeypatch):  # noqa: F811
    guest = TestClient(app)
    assert guest.post(API + "/device-start", json={"proof_sha256": auth.digest(PROOF)}).status_code == 400
    assert guest.get(API + "/snapshot", headers=MARKER).status_code == 401
    assert guest.post(API + "/device-start", headers=MARKER, json={"proof_sha256": "bad"}).status_code == 422
    pair = _start(guest)
    assert len(pair["code"]) == 6 and pair["expires_in"] == 300
    url = DEVICE + "?request=" + pair["challenge"]
    redirect = guest.get(url, follow_redirects=False)
    assert redirect.status_code == 303 and parse_qs(urlsplit(redirect.headers["location"]).query)["next"] == [url]
    assert pair["code"] not in redirect.headers["location"]
    basic = registered("controlvisitor")
    assert basic.get(url).status_code == 403
    assert _redeem(guest, pair).json()["error"] == "pending"
    assert _redeem(guest, pair, "q" * 43).status_code == 403
    owner = _owner(monkeypatch)
    assert owner.get(API + "/snapshot", headers=MARKER).status_code == 401
    assert _approve(owner, pair, csrf_token="bad").status_code == 403
    assert _approve(owner, pair, confirm="no").status_code == 422
    wrong = "000000" if pair["code"] != "000000" else "999999"
    assert "Цифры не совпадают" in _approve(owner, pair, wrong).text
    approved = _approve(owner, pair)
    assert "Доступ подтверждён" in approved.text
    grant = _redeem(guest, pair)
    assert grant.status_code == 200 and grant.json()["token"].startswith("ocm_")
    assert grant.json()["expires_in"] <= 3600
    token = grant.json()["token"]
    assert _redeem(guest, pair).status_code == 409
    with session_factory()() as db:
        row = db.get(auth.MobileControlSession, auth.digest(token))
        assert row is not None and row.token_hash != token and row.browser_session_hash != owner.cookies.get("omni_portal_session")
        user = db.scalar(select(Customer).where(Customer.username == "creativeowner"))
        db.add(GrowthLead(name="PRIVATE_NAME_99", contact="private-contact@invalid.test", topic="PRIVATE_TOPIC_99",
                          message="PRIVATE_MSG_99", status="new"))
        db.add(SupportTicket(org_id=user.org_id, created_by_id=user.id, subject="PRIVATE_SUBJECT_99",
                             category="test", description="PRIVATE_BODY_99"))
        db.commit()
    response = guest.get(API + "/snapshot", headers=_headers(token))
    assert response.status_code == 200 and response.headers["cache-control"] == "private, no-store"
    snapshot = response.json()
    assert set(snapshot) == {"schema", "as_of", "incidents", "bots", "sites", "releases", "control_releases", "security"}
    assert snapshot["incidents"]["new_leads"] >= 1 and snapshot["incidents"]["support_waiting"] >= 1
    assert len(snapshot["bots"]) == 2 and len(snapshot["sites"]) == 2
    assert snapshot["security"]["role"] == "owner" and snapshot["security"]["scope"] == "read_only"
    assert "PRIVATE_" not in response.text and "private-contact" not in response.text
    assert "token_hash" not in response.text and "browser_session_hash" not in response.text
    assert guest.get("/admin", headers=_headers(token)).status_code == 401
    assert guest.post(API + "/snapshot", headers=_headers(token), json={}).status_code == 405
    assert guest.get(API + "/snapshot?scope=finance", headers=_headers(token)).status_code == 400
    assert guest.post(API + "/logout", headers=_headers(token)).json() == {"revoked": True}
    assert guest.get(API + "/snapshot", headers=_headers(token)).status_code == 401


def test_revoke_all_role_recheck_and_code_lockout(db_ready, monkeypatch):  # noqa: F811
    owner = _owner(monkeypatch)
    guest = TestClient(app)
    pair = _start(guest)
    wrong = "000000" if pair["code"] != "000000" else "999999"
    for _ in range(5):
        _approve(owner, pair, wrong)
    assert _redeem(guest, pair).status_code == 429
    assert "Слишком много попыток" in _approve(owner, pair).text
    pair = _start(guest)
    _approve(owner, pair)
    token = _redeem(guest, pair).json()["token"]
    with session_factory()() as db:
        user = db.scalar(select(Customer).where(Customer.username == "creativeowner"))
        owner_id = user.id
    monkeypatch.delenv("OMNI_NEXUS_OWNER_ID")
    assert guest.get(API + "/snapshot", headers=_headers(token)).status_code == 403
    monkeypatch.setenv("OMNI_NEXUS_OWNER_ID", owner_id)
    assert guest.get(API + "/snapshot", headers=_headers(token)).status_code == 200
    second = _start(guest)
    _approve(owner, second)
    assert owner.get(SECURITY).status_code == 200
    form = {"csrf_token": owner.cookies["omni_portal_csrf"], "confirm": "revoke"}
    assert owner.post(SECURITY, data={**form, "csrf_token": "bad"}).status_code == 403
    assert "Все мобильные доступы отозваны" in owner.post(SECURITY, data=form).text
    assert guest.get(API + "/snapshot", headers=_headers(token)).status_code == 401
    assert _redeem(guest, second).status_code == 409


def test_browser_session_revocation_and_expiry(db_ready, monkeypatch):  # noqa: F811
    from datetime import timedelta

    from portal.models import PortalSession, utcnow

    owner = _owner(monkeypatch)
    guest = TestClient(app)
    pair = _start(guest)
    _approve(owner, pair)
    token = _redeem(guest, pair).json()["token"]
    with session_factory()() as db:
        mobile = db.get(auth.MobileControlSession, auth.digest(token))
        browser = db.get(PortalSession, mobile.browser_session_hash)
        browser.expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
    assert guest.get(API + "/snapshot", headers=_headers(token)).status_code == 403
    with session_factory()() as db:
        mobile = db.get(auth.MobileControlSession, auth.digest(token))
        mobile.expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
    assert guest.get(API + "/snapshot", headers=_headers(token)).status_code == 401


class StaticHandler(SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


BRIDGE = """window.androidBridge={};window.Capacitor={PluginHeaders:[
{name:'CapacitorHttp',methods:[{name:'request',rtype:'promise'}]},
{name:'App',methods:[{name:'addListener',rtype:'callback'},{name:'minimizeApp',rtype:'promise'}]},
{name:'Browser',methods:[{name:'open',rtype:'promise'}]},
{name:'ControlRelease',methods:[{name:'installedInfo',rtype:'promise'}]}],
nativePromise:(plugin,method,opts)=>plugin==='CapacitorHttp'?window.fixtureTransport(opts):
(plugin==='Browser'&&method==='open'?(window.fixtureOpened=opts.url,Promise.resolve({})): 
plugin==='ControlRelease'?Promise.resolve({package:'ua.omnifactory.control.mobile',version_code:1,version_name:'0.1.0',signer_sha256:'2'.repeat(64)}):Promise.resolve({})),
nativeCallback:()=> 'fixture-listener'};"""


def test_actual_packaged_screen_and_browser_handoff(db_ready, monkeypatch):  # noqa: F811
    import uvicorn
    api = pytest.importorskip("playwright.sync_api")
    owner = _owner(monkeypatch)
    # Actual authenticated manifest API, synthetic published candidate only.
    pin = "2" * 64
    monkeypatch.setenv(control_registry.PIN_ENV, pin)
    monkeypatch.setenv(control_registry.TOKEN_ENV, "fixture-control-" + "x" * 32)
    asset = control_registry.REPO_URL + "/releases/download/control-android-c2/OmniFactory-Control.apk"
    with session_factory()() as db:
        control_registry.stage(db, control_registry.Candidate.model_validate({
            "schema": 1, "app": "omni-control", "platform": "android", "channel": "stable",
            "package": control_registry.PACKAGE, "version_code": 2, "version_name": "0.2.0",
            "sha256": "a" * 64, "signer_sha256": pin, "bytes": 12345, "url": asset,
            "published_at": "2026-12-25T00:00:00Z", "notes": "Synthetic native test",
            "source_commit": "b" * 40, "release_commit": "c" * 40, "run_id": 1,
            "signature_verified": True, "launch_verified": True,
        }))
        control_registry.publish(db, 1, 2, "test-owner", "repository")
    root = Path(__file__).resolve().parents[1]
    if not (root / "control_mobile/dist/app.js").exists():
        pytest.fail("Build the bundled control_mobile UI before browser tests")
    with socket.socket() as listener, ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(StaticHandler, directory=str(root / "control_mobile/dist")),
    ) as static, api.sync_playwright() as p:
        executable = os.getenv("OMNI_TEST_CHROMIUM") or p.chromium.executable_path
        if not Path(executable).is_file():
            if os.getenv("OMNI_REQUIRE_WEB_BROWSER"):
                pytest.fail("Chromium unavailable")
            pytest.skip("Chromium unavailable")
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        local = f"http://127.0.0.1:{static.server_port}/"
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        static_thread = threading.Thread(target=static.serve_forever, daemon=True)
        static_thread.start()

        def transport(options):
            url = urlsplit(options["url"])
            assert url.scheme == "https" and url.hostname == "omnifactory.up.railway.app"
            assert options["disableRedirects"] is True
            body = json.dumps(options["data"]).encode() if options.get("data") is not None else None
            req = Request(origin + url.path, headers=options["headers"], method=options["method"], data=body)
            try:
                response = urlopen(req, timeout=7)
            except HTTPError as exc:
                response = exc
            with response:
                return {"status": response.status, "data": json.loads(response.read())}

        try:
            deadline = time.monotonic() + 5
            while not server.started and time.monotonic() < deadline:
                time.sleep(.02)
            assert server.started
            with p.chromium.launch(executable_path=executable, args=["--no-sandbox"]) as browser:
                for width in (320, 390, 1440):
                    ctx = browser.new_context(viewport={"width": width, "height": 850}, locale="ru")
                    page = ctx.new_page()
                    errors = []
                    page.on("pageerror", lambda exc, errors=errors: errors.append(str(exc)))
                    page.goto(local)
                    page.get_by_role("button", name="Демо").click()
                    assert "ВЫМЫШЛЕННЫЕ" in page.locator(".demo-banner").inner_text()
                    for tab in ("overview", "bots", "sites", "releases", "profile"):
                        page.locator(f'button[data-tab="{tab}"]').click()
                        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    for lang in ("uk", "en", "ru"):
                        page.locator(f'button[data-lang="{lang}"]').click()
                        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    assert not errors
                    ctx.close()
                native = browser.new_context(viewport={"width": 390, "height": 850}, locale="ru")
                native.expose_function("fixtureTransport", transport)
                native.add_init_script(BRIDGE)
                page = native.new_page()
                page.goto(local)
                page.get_by_role("button", name="Войти", exact=True).click()
                page.locator(".code").wait_for()
                code = page.locator(".code").inner_text()
                page.get_by_role("button", name="Открыть браузер").click()
                page.wait_for_function("Boolean(window.fixtureOpened)")
                opened = urlsplit(page.evaluate("window.fixtureOpened"))
                assert opened.hostname == "omnifactory.up.railway.app" and opened.path == DEVICE
                assert list(parse_qs(opened.query)) == ["request"]
                web = browser.new_context(viewport={"width": 390, "height": 850})
                web.add_cookies([{"name": k, "value": v, "url": origin} for k, v in owner.cookies.items()])
                owner_page = web.new_page()
                owner_page.goto(origin + opened.path + "?" + opened.query)
                owner_page.get_by_label("Код на телефоне").fill(code)
                owner_page.get_by_role("checkbox").check()
                owner_page.get_by_role("button", name="Подтвердить устройство").click()
                owner_page.get_by_text("Доступ подтверждён.", exact=False).wait_for()
                page.get_by_role("button", name="Завершить вход").click()
                page.locator(".hero").wait_for()
                assert page.locator(".demo-banner").count() == 0
                # Check happens automatically after login; only explicit tap opens GitHub.
                page.get_by_role("button", name="Открыть закрытый APK").wait_for()
                assert page.evaluate("window.fixtureOpened") == "https://omnifactory.up.railway.app" + opened.path + "?" + opened.query
                page.get_by_role("button", name="Открыть закрытый APK").click()
                page.wait_for_function("window.fixtureOpened === " + json.dumps(asset))
                page.locator('button[data-tab="releases"]').click()
                assert page.get_by_role("heading", name="Реестр версий GEN-OS").is_visible()
                page.locator('button[data-tab="profile"]').click()
                assert "Только чтение" in page.locator(".shell").inner_text()
                assert page.evaluate("localStorage.length===0 && sessionStorage.length===0")
                page.get_by_role("button", name="Выйти", exact=True).click()
                page.get_by_role("button", name="Войти", exact=True).wait_for()
                native.close()
                web.close()
                # Native trusted-device bridge double performs real ECDSA signing
                # against the HTTP API; reloading the WebView must not require a code.
                import base64

                from cryptography.hazmat.primitives import hashes, serialization
                from cryptography.hazmat.primitives.asymmetric import ec

                key = ec.generate_private_key(ec.SECP256R1())
                def encode(raw):
                    return base64.urlsafe_b64encode(raw).decode().rstrip("=")
                public = encode(key.public_key().public_bytes(
                    serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo))
                _, fingerprint = auth.public_key(public)
                kept = {"exists": False}

                def device_bridge(method, opts):
                    if method == "identity":
                        if opts.get("create"):
                            kept["exists"] = True
                        if not kept["exists"]:
                            return {"available": False}
                        return {"available": True, "device_key": public, "device_id": fingerprint,
                                "device_label": "Fixture phone"}
                    if method == "sign":
                        value = f'omni-control:{opts["purpose"]}:{opts["challenge"]}'.encode()
                        return {"signature": encode(key.sign(value, ec.ECDSA(hashes.SHA256())))}
                    if method == "clear":
                        kept["exists"] = False
                        return {}
                    raise AssertionError(method)

                ctx = browser.new_context(viewport={"width": 390, "height": 850}, locale="ru")
                ctx.expose_function("fixtureTransport", transport)
                ctx.expose_function("fixtureDevice", device_bridge)
                ctx.add_init_script(BRIDGE + """
window.Capacitor.PluginHeaders.push({name:'ControlDevice',methods:[
{name:'identity',rtype:'promise'},{name:'sign',rtype:'promise'},{name:'clear',rtype:'promise'}]});
const prior=window.Capacitor.nativePromise;
window.Capacitor.nativePromise=(plugin,method,opts)=>plugin==='ControlDevice'?
window.fixtureDevice(method,opts):prior(plugin,method,opts);
""")
                page = ctx.new_page()
                page.goto(local)
                page.get_by_role("button", name="Войти", exact=True).click()
                page.locator(".code").wait_for()
                code = page.locator(".code").inner_text()
                page.get_by_role("button", name="Открыть браузер").click()
                page.wait_for_function("Boolean(window.fixtureOpened)")
                opened = urlsplit(page.evaluate("window.fixtureOpened"))
                web = browser.new_context(viewport={"width": 390, "height": 850})
                web.add_cookies([{"name": k, "value": v, "url": origin} for k, v in owner.cookies.items()])
                owner_page = web.new_page()
                owner_page.goto(origin + opened.path + "?" + opened.query)
                owner_page.get_by_label("Код на телефоне").fill(code)
                owner_page.get_by_text("до отзыва доступа", exact=False).wait_for()
                owner_page.get_by_role("checkbox").check()
                owner_page.get_by_role("button", name="Подтвердить устройство").click()
                owner_page.get_by_text("Доступ подтверждён.", exact=False).wait_for()
                page.get_by_role("button", name="Завершить вход").click()
                page.locator(".hero").wait_for()
                page.reload()
                page.locator(".hero").wait_for()
                assert page.evaluate("localStorage.length===0 && sessionStorage.length===0")
                page.locator('button[data-tab="profile"]').click()
                page.get_by_text(fingerprint[:12], exact=True).wait_for()
                owner_page.goto(origin + SECURITY)
                owner_page.get_by_text("Fixture phone", exact=False).wait_for()
                owner_page.locator('form[action$="/revoke-device"] input[type="checkbox"]').check()
                owner_page.get_by_role("button", name="Отвязать устройство").click()
                page.reload()
                page.get_by_role("button", name="Войти", exact=True).wait_for()
                ctx.close()
                web.close()
        finally:
            server.should_exit = True
            thread.join(5)
            static.shutdown()


def test_persistent_device_pair_renew_revoke(db_ready, monkeypatch):  # noqa: F811
    import base64
    from datetime import timedelta

    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    from portal.models import PortalSession, utcnow

    def enc(raw):
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    key = ec.generate_private_key(ec.SECP256R1())
    wrong_key = ec.generate_private_key(ec.SECP256R1())
    public = enc(key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo))
    _, device_id = auth.public_key(public)

    def signed(purpose, challenge, signer=key):
        return enc(signer.sign(f"omni-control:{purpose}:{challenge}".encode(), ec.ECDSA(hashes.SHA256())))

    owner = _owner(monkeypatch)
    guest = TestClient(app)
    pair = guest.post(API + "/device-start-v2", headers=MARKER, json={
        "proof_sha256": auth.digest(PROOF), "device_key": public, "device_label": "Test Android",
    }).json()
    assert "до отзыва доступа" in owner.get(DEVICE + "?request=" + pair["challenge"]).text
    _approve(owner, pair)
    data = {"challenge": pair["challenge"], "proof": PROOF}
    assert _redeem(guest, pair).status_code == 422
    assert guest.post(API + "/device-redeem-v2", headers=MARKER, json={
        **data, "signature": signed("pair", pair["challenge"], wrong_key),
    }).status_code == 403
    grant = guest.post(API + "/device-redeem-v2", headers=MARKER, json={
        **data, "signature": signed("pair", pair["challenge"]),
    })
    assert grant.status_code == 200, grant.text
    token = grant.json()["token"]
    with session_factory()() as db:
        device = db.get(auth.MobileControlDevice, device_id)
        assert device is not None and device.public_key == public
        web = db.get(PortalSession, device.browser_session_hash)
        web.expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
    assert guest.get(API + "/snapshot", headers=_headers(token)).status_code == 200
    with session_factory()() as db:
        session = db.get(auth.MobileControlSession, auth.digest(token))
        session.expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
    assert guest.get(API + "/snapshot", headers=_headers(token)).status_code == 401
    renew = guest.post(API + "/renewal-start", headers=MARKER, json={"device_id": device_id})
    assert renew.status_code == 200
    challenge = renew.json()["challenge"]
    assert guest.post(API + "/renewal-start", headers=MARKER, json={"device_id": device_id}).json()["challenge"] == challenge
    payload = {"device_id": device_id, "challenge": challenge, "signature": signed("renew", challenge)}
    assert guest.post(API + "/renewal-finish", headers=MARKER, json={
        **payload, "signature": signed("renew", challenge, wrong_key),
    }).status_code == 403
    resumed = guest.post(API + "/renewal-finish", headers=MARKER, json=payload)
    assert resumed.status_code == 200
    assert guest.post(API + "/renewal-finish", headers=MARKER, json=payload).status_code in (409, 410)
    token2 = resumed.json()["token"]
    assert guest.get(API + "/snapshot", headers=_headers(token2)).status_code == 200
    assert guest.get(API + "/snapshot", headers=_headers(token)).status_code == 401
    # Sign in again in the browser; individual revoke is owner/CSRF gated.
    with session_factory()() as db:
        row = db.get(auth.MobileControlDevice, device_id)
        assert row is not None
        # server-side security invalidation revokes the key and all its tokens.
        auth.revoke_device(db, row.owner_id, device_id)
        db.commit()
    assert guest.get(API + "/snapshot", headers=_headers(token2)).status_code == 401
    assert guest.post(API + "/renewal-start", headers=MARKER, json={"device_id": device_id}).status_code == 401
