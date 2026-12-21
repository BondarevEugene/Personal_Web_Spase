"""Operator permissions and private, one-time account setup through the real API."""
import re

from fastapi.testclient import TestClient
from sqlalchemy import select
from test_creative_content_studio import db_ready, operator, registered  # noqa: F401

from portal.db import session_factory
from portal.models import Customer
from portal.platform_roles import PlatformRole, RegistrationInvite, role_ids
from server import app

HUB = "/admin/roles"
INVITE = "/account/invite"
PASSWORD = "Distinct-Test-Password-26"


def _form(browser, path=HUB, **fields):
    assert browser.get(path).status_code == 200
    return {"csrf_token": browser.cookies["omni_portal_csrf"], **fields}


def _admin(monkeypatch):
    client = operator(monkeypatch)
    monkeypatch.setenv("OMNI_ROLE_ADMIN_IDS", next(iter(role_ids("support"))))
    return client


def _issue(client, login="pilot_invitee", mail="pilot-invite@example.test", **more):
    result = client.post(HUB + "/invites", data=_form(
        client, username=login, email=mail, name="Pilot Person", organization="Pilot Company", **more,
    ))
    assert result.status_code == 200, result.text
    code, = set(re.findall(r"/account/invite#([A-Za-z0-9_-]{43})", result.text))
    return code


def test_role_console_is_private_and_operator_cannot_escalate(db_ready, monkeypatch):  # noqa: F811
    ordinary = registered("ordinaryroles")
    assert ordinary.get(HUB).status_code == 403
    assert TestClient(app).get(HUB, follow_redirects=False).headers["location"] == "/account/login?next=/admin/roles"
    ops = operator(monkeypatch)
    read_only = ops.get(HUB)
    assert "ID аккаунта" in read_only.text
    assert 'aria-label="Таблица ролей"' in read_only.text
    assert 'aria-label="Таблица приглашений"' not in read_only.text
    assert "Назначения" not in ops.get(HUB).text
    assert ops.post(HUB + "/assignment", data=_form(
        ops, username="ordinaryroles", role="support", action="grant",
    )).status_code == 403
    monkeypatch.setenv("OMNI_ROLE_ADMIN_IDS", next(iter(role_ids("support"))))
    assert ops.post(HUB + "/assignment", data=_form(
        ops, username="ordinaryroles", role="role_admin", action="grant",
    )).status_code == 422
    assert ops.post(HUB + "/assignment", data=_form(
        ops, username="ordinaryroles", role="support", action="grant",
    ), follow_redirects=False).status_code == 303
    assert ordinary.get("/admin").status_code == 200
    assert "Назначения" not in ordinary.get(HUB).text
    assert ops.post(HUB + "/assignment", data=_form(
        ops, username="ordinaryroles", role="support", action="revoke",
    ), follow_redirects=False).status_code == 303
    assert ordinary.get("/admin").status_code == 403


def test_one_time_invitation_fixes_identity_and_does_not_grant_roles(db_ready, monkeypatch):  # noqa: F811
    admin = _admin(monkeypatch)
    persisted = registered("alreadythere")
    code = _issue(admin)
    with session_factory()() as db:
        row = db.scalar(select(RegistrationInvite).where(RegistrationInvite.username == "pilot_invitee"))
        assert row.token_hash != code and row.used_at is None
    console = admin.get(HUB)
    assert code not in console.text
    assert all(f'aria-label="{title}"' in console.text for title in (
        "Таблица ролей", "Таблица назначений", "Таблица приглашений", "Журнал изменений",
    ))
    would_overwrite = admin.post(HUB + "/invites", data=_form(
        admin, username="alreadythere", email="elsewhere@example.test", name="Pilot", organization="Company",
    ))
    assert would_overwrite.status_code == 409
    assert persisted.get("/account").status_code == 200
    browser = TestClient(app)
    page = browser.post(INVITE + "/open", data=_form(browser, INVITE, code=code))
    assert "pilot_invitee" in page.text and 'name="username"' not in page.text
    assert page.headers["referrer-policy"] == "no-referrer"
    fields = {"code": code, "password": PASSWORD, "password_repeat": PASSWORD, "username": "wrong-name"}
    assert browser.post(INVITE + "/accept", data=_form(browser, INVITE, **fields), follow_redirects=False).status_code == 303
    assert "просрочено" in browser.post(INVITE + "/accept", data=_form(browser, INVITE, **fields)).text
    assert browser.get("/admin").status_code == 403
    with session_factory()() as db:
        user = db.scalar(select(Customer).where(Customer.username == "pilot_invitee"))
        assert user.email == "pilot-invite@example.test"
        assert user.password_hash != PASSWORD
        assert list(db.scalars(select(PlatformRole).where(PlatformRole.user_id == user.id))) == []
    assert browser.get("/account").status_code == 200


def test_cancelled_invite_and_mail_mode(db_ready, monkeypatch):  # noqa: F811
    admin = _admin(monkeypatch)
    captured = []
    monkeypatch.setattr("portal.invite_mail.send_invite", lambda *args: captured.append(args) or True)
    code = _issue(admin, send_email="true")
    assert captured == [("pilot-invite@example.test", "pilot_invitee",
                         "https://omnifactory.up.railway.app/account/invite#" + code)]
    with session_factory()() as db:
        identifier = db.scalar(select(RegistrationInvite.id).where(RegistrationInvite.username == "pilot_invitee"))
    assert admin.post(f"{HUB}/invites/{identifier}/revoke", data=_form(admin),
                      follow_redirects=False).status_code == 303
    browser = TestClient(app)
    assert "просрочено" in browser.post(INVITE + "/open", data=_form(browser, INVITE, code=code)).text


def test_android_sized_page_accepts_fragment_invite(db_ready, monkeypatch):  # noqa: F811
    import os
    import socket
    import threading
    import time
    from pathlib import Path

    import pytest
    import uvicorn

    browser_api = pytest.importorskip("playwright.sync_api")
    admin = _admin(monkeypatch)
    invitation = _issue(admin)
    with browser_api.sync_playwright() as playwright:
        chromium = os.getenv("OMNI_TEST_CHROMIUM") or playwright.chromium.executable_path
        if not Path(chromium).is_file():
            if os.getenv("OMNI_REQUIRE_WEB_BROWSER"):
                pytest.fail("Chromium unavailable")
            pytest.skip("Chromium unavailable")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
        worker = threading.Thread(target=server.run, daemon=True)
        worker.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(.05)
            assert server.started
            origin = f"http://127.0.0.1:{port}"
            with playwright.chromium.launch(executable_path=chromium, args=["--no-sandbox"]) as browser:
                public = browser.new_page(viewport={"width": 360, "height": 780}, is_mobile=True, has_touch=True)
                public.goto(origin + INVITE + "#" + invitation)
                public.get_by_role("button", name="Продолжить").click()
                assert invitation not in public.url
                public.get_by_label("Пароль", exact=True).fill(PASSWORD)
                public.get_by_label("Повторите пароль").fill(PASSWORD)
                public.get_by_role("button", name="Создать аккаунт и войти").click()
                public.wait_for_url("**/account")
                roles = browser.new_page(viewport={"width": 360, "height": 780}, is_mobile=True, has_touch=True)
                roles.context.add_cookies([{"name": name, "value": value, "url": origin}
                                           for name, value in admin.cookies.items()])
                roles.goto(origin + HUB)
                assert roles.evaluate("document.documentElement.scrollWidth === innerWidth")
                roles.get_by_role("link", name="Приглашения", exact=True).click()
                roles.get_by_role("heading", name="Приглашения", exact=True).wait_for()
                assert roles.evaluate("location.hash") == "#invitations"
        finally:
            server.should_exit = True
            worker.join(5)
