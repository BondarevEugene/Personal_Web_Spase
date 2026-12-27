"""Real account security acceptance: password rotation and session revocation."""
from datetime import timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select

from portal.db import engine, session_factory
from portal.models import Customer, PortalAccountMailEvent, PortalSession
from portal.security import password_matches
from server import app

ROOT = Path(__file__).resolve().parents[1]
ORIGINAL = "Strong-Password-2026"
UPDATED = "New-Strong-Password-2026"


@pytest.fixture
def db_ready(tmp_path, monkeypatch):
    url = "sqlite:///" + (tmp_path / "account_security.sqlite3").as_posix()
    monkeypatch.setenv("OMNI_PORTAL_DATABASE_URL", url)
    monkeypatch.setenv("OMNI_PORTAL_MIGRATION_URL", url)
    engine.cache_clear()
    session_factory.cache_clear()
    command.upgrade(Config(str(ROOT / "portal_alembic.ini")), "head")
    yield
    engine().dispose()
    engine.cache_clear()
    session_factory.cache_clear()


def register(name):
    client = TestClient(app)
    assert client.get("/account/register").status_code == 200
    response = client.post("/account/register", follow_redirects=False, data={
        "csrf_token": client.cookies.get("omni_portal_csrf"),
        "username": name, "email": name + "@security.test",
        "display_name": name.title(),
        "organization": name + " organization",
        "password": ORIGINAL,
        "password_repeat": ORIGINAL,
    })
    assert response.status_code == 303, response.text
    return client


def login(name, password):
    client = TestClient(app)
    assert client.get("/account/login").status_code == 200
    result = client.post("/account/login", follow_redirects=False, data={
        "csrf_token": client.cookies.get("omni_portal_csrf"),
        "login": name, "password": password,
    })
    assert result.status_code == 303, result.text
    return client


def csrf(client, path="/account/security"):
    response = client.get(path)
    assert response.status_code == 200, response.text[:500]
    return client.cookies.get("omni_portal_csrf")


def test_password_change_rotates_token_and_revokes_all_old_devices(db_ready):
    original = register("securityowner")
    second = login("securityowner", ORIGINAL)
    other_org = register("securityother")
    first_cookie = original.cookies.get("omni_portal_session")
    second_cookie = second.cookies.get("omni_portal_session")
    assert first_cookie and second_cookie and first_cookie != second_cookie

    assert "Сеансы входа" in original.get("/account/security").text
    assert original.post("/account/security/password", data={
        "current_password": ORIGINAL, "new_password": UPDATED,
        "repeat_password": UPDATED,
    }).status_code == 403
    assert original.post("/account/security/password", data={
        "csrf_token": csrf(original),
        "current_password": "incorrect", "new_password": UPDATED,
        "repeat_password": UPDATED,
    }).status_code == 403
    assert original.post("/account/security/password", data={
        "csrf_token": csrf(original),
        "current_password": ORIGINAL, "new_password": UPDATED,
        "repeat_password": "not matching",
    }).status_code == 422

    changed = original.post("/account/security/password", follow_redirects=False,
                            data={
        "csrf_token": csrf(original),
        "current_password": ORIGINAL, "new_password": UPDATED,
        "repeat_password": UPDATED,
    })
    assert changed.status_code == 303, changed.text
    assert changed.headers["location"].startswith("/account/security")
    assert first_cookie != original.cookies.get("omni_portal_session")
    assert original.get("/account/security").status_code == 200
    assert second.get("/account", follow_redirects=False).status_code == 303
    assert other_org.get("/account").status_code == 200

    with session_factory()() as db:
        user = db.scalar(select(Customer).where(Customer.username == "securityowner"))
        assert password_matches(user.password_hash, UPDATED)
        assert not password_matches(user.password_hash, ORIGINAL)
        sessions = db.scalars(select(PortalSession).where(
            PortalSession.customer_id == user.id,
        )).all()
        assert len(sessions) == 1
    assert login("securityowner", UPDATED).get("/account").status_code == 200


def test_logout_other_sessions_retains_current_login(db_ready):
    first = register("sessionowner")
    second = login("sessionowner", ORIGINAL)
    other_org = register("sessionother")
    request = first.post("/account/security/revoke-others", follow_redirects=False, data={
        "csrf_token": csrf(first), "password": ORIGINAL,
    })
    assert request.status_code == 303
    assert first.get("/account").status_code == 200
    assert second.get("/account", follow_redirects=False).status_code == 303
    assert other_org.get("/account").status_code == 200

    third = login("sessionowner", ORIGINAL)
    assert third.post("/account/security/logout-all", data={
        "csrf_token": csrf(third), "password": "incorrect",
    }).status_code == 403
    gone = third.post("/account/security/logout-all", follow_redirects=False, data={
        "csrf_token": csrf(third), "password": ORIGINAL,
    })
    assert gone.status_code == 303
    assert third.get("/account", follow_redirects=False).status_code == 303
    assert first.get("/account", follow_redirects=False).status_code == 303
    assert other_org.get("/account").status_code == 200


def test_security_page_is_localized_and_requires_login(db_ready):
    customer = register("securelocale")
    anonymous = TestClient(app)
    assert anonymous.get("/account/security", follow_redirects=False).status_code == 303
    for lang, expected in (
        ("uk", "Безпека облікового запису"),
        ("en", "Account security"),
        ("ru", "Безопасность аккаунта"),
    ):
        result = customer.post("/account/language", follow_redirects=False, data={
            "csrf_token": csrf(customer), "language": lang,
        })
        assert result.status_code == 303
        page = customer.get("/account/security")
        assert page.status_code == 200
        assert 'lang="' + lang + '"' in page.text
        assert expected in page.text
        assert 'action="/account/security/password"' in page.text
        assert 'action="/account/security/logout-all"' in page.text


def test_no_secrets_or_session_tokens_rendered(db_ready):
    client = register("secretviewer")
    page = client.get("/account/security")
    assert page.status_code == 200
    assert ORIGINAL not in page.text
    assert client.cookies.get("omni_portal_session") not in page.text
    assert "token_hash" not in page.text
    assert 'name="csrf_token"' in page.text


def test_multilingual_registration_and_login_keep_selected_language(db_ready):
    client = TestClient(app)
    response = client.get("/account/register?lang=uk")
    assert response.status_code == 200
    assert 'lang="uk"' in response.text
    assert "Створити обліковий запис" in response.text
    assert 'name="lang" value="uk"' in response.text
    response = client.post("/account/register", follow_redirects=False, data={
        "csrf_token": client.cookies.get("omni_portal_csrf"),
        "lang": "uk",
        "username": "uksecurity",
        "display_name": "UA client",
        "email": "uksecurity@security.test",
        "organization": "UA security org",
        "password": ORIGINAL,
        "password_repeat": ORIGINAL,
    })
    assert response.status_code == 303, response.text
    page = client.get("/account")
    assert 'lang="uk"' in page.text

    login_client = TestClient(app)
    page = login_client.get("/account/login?lang=en")
    assert page.status_code == 200
    assert 'lang="en"' in page.text
    assert "Sign in to OmniFactory" in page.text
    logged = login_client.post("/account/login", follow_redirects=False, data={
        "csrf_token": login_client.cookies.get("omni_portal_csrf"),
        "lang": "en",
        "login": "uksecurity",
        "password": ORIGINAL,
    })
    assert logged.status_code == 303
    # Stored UA preference takes precedence over the language of login form.
    assert 'lang="uk"' in login_client.get("/account").text

    with session_factory()() as db:
        from portal.models import CustomerSettings

        customer = db.scalar(select(Customer).where(
            Customer.username == "uksecurity"
        ))
        settings = db.get(CustomerSettings, customer.id)
        assert settings.language == "uk"


def test_missing_and_invalid_csrf_never_revoke_sessions(db_ready):
    first = register("csrfguard")
    second = login("csrfguard", ORIGINAL)
    for endpoint in ("/account/security/revoke-others",
                     "/account/security/logout-all"):
        assert first.post(endpoint, data={"password": ORIGINAL}).status_code == 403
        assert first.post(endpoint, data={
            "password": ORIGINAL, "csrf_token": "not-a-valid-csrf",
        }).status_code == 403
    assert second.get("/account").status_code == 200
    assert first.get("/account").status_code == 200


def test_email_verification_and_independent_recovery(db_ready, monkeypatch):
    import re

    from portal import account_recovery

    for key,value in {"OMNI_ACCOUNT_MAIL_ENABLED":"1","OMNI_ACCOUNT_RECOVERY_PEPPER":"fixture-only-pepper-ABCDEF9876543210zzz",
                      "OMNI_ACCOUNT_SMTP_HOST":"smtp.example.test","OMNI_ACCOUNT_SMTP_USER":"fixture",
                      "OMNI_ACCOUNT_SMTP_PASSWORD":"fixture","OMNI_ACCOUNT_SMTP_FROM":"no-reply@example.test"}.items():
        monkeypatch.setenv(key,value)
    sent=[]
    monkeypatch.setattr(account_recovery,"send_code",lambda address,purpose,code: sent.append((address,purpose,code)) or True)
    client=register("verifyowner")
    alternate=login("verifyowner",ORIGINAL)
    other=register("verifyother")
    guest=TestClient(app)
    path="/account/security/recover"
    def recovery(**data):
        return guest.post(path,follow_redirects=False,data={"csrf_token":csrf(guest,path),**data})
    before=recovery(action="request",login="verifyowner")
    assert before.status_code==303 and "result=sent" in before.headers["location"] and not sent
    assert client.post("/account/security/email",data={"csrf_token":csrf(client),"action":"request","password":ORIGINAL},follow_redirects=False).status_code==303
    assert sent[-1][:2]==("verifyowner@security.test","verify")
    code=sent[-1][2]
    assert re.fullmatch(r"[0-9]{8}",code)
    assert other.post("/account/security/email",data={"csrf_token":csrf(other),"action":"verify","code":code},follow_redirects=False).status_code==303
    assert client.post("/account/security/email",data={"csrf_token":csrf(client),"action":"verify","code":code},follow_redirects=False).status_code==303
    with session_factory()() as db:
        user=db.scalar(select(Customer).where(Customer.username=="verifyowner"))
        assert user.email_verified
        for entry in db.scalars(select(PortalAccountMailEvent).where(PortalAccountMailEvent.customer_id==user.id)):
            entry.created_at-=timedelta(seconds=61)
        db.commit()
    result=recovery(action="request",login="verifyowner")
    assert result.headers["location"]==before.headers["location"]
    assert sent[-1][:2]==("verifyowner@security.test","recover")
    reset_code=sent[-1][2]
    assert "result=wrong" in recovery(action="reset",login="verifyother",code=reset_code,password=UPDATED,repeat=UPDATED).headers["location"]
    assert "result=changed" in recovery(action="reset",login="verifyowner",code=reset_code,password=UPDATED,repeat=UPDATED).headers["location"]
    assert "result=wrong" in recovery(action="reset",login="verifyowner",code=reset_code,password=ORIGINAL,repeat=ORIGINAL).headers["location"]
    assert client.get("/account",follow_redirects=False).status_code==303
    assert alternate.get("/account",follow_redirects=False).status_code==303
    assert other.get("/account").status_code==200
    assert login("verifyowner",UPDATED).get("/account").status_code==200


def test_profile_export_and_data_request(db_ready):
    customer=register("exportowner")
    other=register("exportother")
    path="/account/security/data"
    result=customer.post(path,data={"csrf_token":csrf(customer),"action":"export","password":ORIGINAL,"confirm":"1"})
    assert result.status_code==200 and result.json()["account"]["username"]=="exportowner"
    assert "exportother" not in result.text and "password_hash" not in result.text and ORIGINAL not in result.text
    result=customer.post(path,data={"csrf_token":csrf(customer),"action":"request","password":ORIGINAL,"confirm":"1"},follow_redirects=False)
    assert result.status_code==303
    assert "Запрос на удаление рассматривается" in customer.get("/account/security").text
    assert other.get("/account/security/operations",follow_redirects=False).status_code in (403,404)
    assert customer.post(path,data={"csrf_token":csrf(customer),"action":"cancel","password":ORIGINAL,"confirm":"1"},follow_redirects=False).status_code==303
    assert customer.get("/account").status_code==200


def test_technical_accounts_are_independent_and_scoped(db_ready,monkeypatch):
    import re

    owner=register("techowner")
    client=register("techclient")
    guest=TestClient(app)
    with session_factory()() as db:
        uid=db.scalar(select(Customer).where(Customer.username=="techowner")).id
    monkeypatch.setenv("OMNI_SUPPORT_OPERATOR_IDS",uid)
    monkeypatch.setenv("OMNI_NEXUS_OWNER_ID",uid)
    monkeypatch.delenv("OMNI_ROLE_ADMIN_IDS",raising=False)
    route="/admin/roles/technical"
    api="/api/tech/v1"
    assert guest.get(api+"/openapi.json").status_code==200
    assert "OmniTechnicalBearer" in guest.get(api+"/openapi.json").text
    assert owner.get(api+"/status").status_code==401
    assert client.get(route,follow_redirects=False).status_code in (403,404)
    assert "Технические аккаунты" in owner.get(route).text
    result=owner.post(route,data={"csrf_token":csrf(owner,route),"action":"create","name":"external reader",
                                  "scopes":"status:read","days":30,"confirm":"1"})
    assert result.status_code==200, result.text[:500]
    key=re.search(r"omnitech_[a-f0-9]{16}\.[A-Za-z0-9_-]{43}", result.text).group()
    assert key not in owner.get(route).text
    def auth(token):
        return {"Authorization":"Bearer "+token}
    assert guest.get(api+"/status",headers=auth(key)).json()["accounts"]==2
    assert "techowner" not in guest.get(api+"/status",headers=auth(key)).text
    assert guest.get(api+"/content",headers=auth(key)).status_code==403
    assert guest.get(api+"/projects",headers=auth(key)).status_code==403
    identifier=key[9:].split(".")[0]
    result=owner.post(route,data={"csrf_token":csrf(owner,route),"action":"rotate","id":identifier,"confirm":"1"})
    new_key=re.search(r"omnitech_[a-f0-9]{16}\.[A-Za-z0-9_-]{43}",result.text).group()
    assert new_key!=key and guest.get(api+"/status",headers=auth(key)).status_code==401
    assert guest.get(api+"/status",headers=auth(new_key)).status_code==200
    assert owner.post(route,data={"csrf_token":csrf(owner,route),"action":"revoke","id":identifier,"confirm":"1"},follow_redirects=False).status_code==303
    assert guest.get(api+"/status",headers=auth(new_key)).status_code==401


def test_footer_directory_managed_without_losing_fixed_links(db_ready,monkeypatch):
    owner=register("footeradmin")
    guest=TestClient(app)
    with session_factory()() as db:
        uid=db.scalar(select(Customer).where(Customer.username=="footeradmin")).id
    monkeypatch.setenv("OMNI_SUPPORT_OPERATOR_IDS",uid)
    monkeypatch.setenv("OMNI_ROLE_ADMIN_IDS",uid)
    route="/admin/footer"
    assert guest.get(route,follow_redirects=False).status_code==401
    other=register("footerreader")
    assert other.get(route,follow_redirects=False).status_code==403
    homepage = guest.get("/").text
    assert "Обсудить проект" in homepage
    assert '<div class="omni-footer-directory">' in homepage
    assert homepage.count('rel="stylesheet"') == 1
    assert "Восстановление пароля" in guest.get("/services").text
    assert "Политика конфиденциальности" not in guest.get("/").text  # unconfigured default remains hidden
    data={"csrf_token":csrf(owner,route),"action":"save","section":"contact","label":"Тестовая связь",
          "href":"https://example.test/feedback","position":"10","visible":"1","confirm":"1"}
    assert owner.post(route,data={**data,"href":"javascript:alert(1)"}).status_code==400
    data["csrf_token"]=csrf(owner,route)
    assert owner.post(route,data=data,follow_redirects=False).status_code==303
    for path in ("/","/services","/cases","/studio"):
        result=guest.get(path).text
        assert "Тестовая связь" in result and "https://example.test/feedback" in result
        assert "GEN-OS" in result
    from omni_site.footer_store import PortalFooterLink
    with session_factory()() as db:
        rid=db.scalar(select(PortalFooterLink.id).where(PortalFooterLink.label=="Тестовая связь"))
    assert owner.post(route,data={**data,"csrf_token":csrf(owner,route),"id":rid,"visible":"0"},follow_redirects=False).status_code==303
    assert "Тестовая связь" not in guest.get("/").text
