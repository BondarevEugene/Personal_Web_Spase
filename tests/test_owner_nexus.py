"""Integration: login + account button + route + CSRF + revoked access."""
from datetime import timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from portal.db import Base, engine, session_factory
from portal.models import Customer, Organization, PortalSession, utcnow
from portal.nexus import NODES
from portal.routes import router
from portal.security import SESSION_COOKIE, hash_password, token_hash

OWNER = "2d7ae866-2360-4921-b438-1f37271946ff"
PEER = "7855d535-0f8f-4cb7-a388-ede064be2248"
PASSWORD = "Example-Test-Nexus-2026"


@pytest.fixture
def clients(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNI_PORTAL_DATABASE_URL", f"sqlite:///{tmp_path / 'nexus.sqlite3'}")
    monkeypatch.setenv("OMNI_NEXUS_OWNER_ID", OWNER)
    engine.cache_clear()
    session_factory.cache_clear()
    Base.metadata.create_all(engine())
    encoded = hash_password(PASSWORD)
    with session_factory()() as db:
        org = Organization(name="Nexus support team")
        db.add(org)
        db.flush()
        for cid, name in ((OWNER, "test_owner"), (PEER, "test_peer")):
            db.add(Customer(id=cid, org_id=org.id, username=name, email=f"{name}@example.test",
                            display_name=name, password_hash=encoded, role="owner"))
        db.commit()
    app = FastAPI()
    app.include_router(router)
    owner, peer, guest = [TestClient(app, base_url="https://testserver") for _ in range(3)]
    yield owner, peer, guest
    for client in (owner, peer, guest):
        client.close()
    engine().dispose()
    engine.cache_clear()
    session_factory.cache_clear()


def login(client, username, next_url=""):
    path = "/account/login"
    form = client.get(path, params={"next": next_url})
    assert form.status_code == 200
    token = client.cookies["omni_portal_csrf"]
    result = client.post(path, data={
        "csrf_token": token, "login": username, "password": PASSWORD, "next": next_url,
    }, follow_redirects=False)
    assert result.status_code == 303
    return result.headers["location"]


def test_existing_session_and_private_link(clients):
    owner, peer, guest = clients
    r = guest.get("/account/nexus", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/account/login?next=%2Faccount%2Fnexus"
    assert guest.post("/account/nexus/matrix").status_code == 404
    assert login(owner, "test_owner", "/account/nexus") == "/account/nexus"
    login(peer, "test_peer")
    r = owner.get("/account/nexus")
    assert r.status_code == 200 and "Реестр модулей" in r.text
    assert '<table aria-label="Модули Nexus">' in r.text
    assert "Интерактивный граф Nexus" not in r.text
    assert peer.get("/account/nexus?view=graph").status_code == 404
    assert r.headers["Cache-Control"] == "private, no-store"
    assert r.headers["X-Robots-Tag"] == "noindex, nofollow"
    assert 'href="/account/nexus"' in owner.get("/account").text
    assert 'href="/account/nexus"' not in peer.get("/account").text
    for key in NODES:
        assert peer.get(f"/account/nexus/{key}").status_code == 404
        assert peer.post(f"/account/nexus/{key}").status_code == 404


def test_checks_need_valid_csrf_and_archived_nodes_are_inert(clients):
    owner, *_ = clients
    login(owner, "test_owner")
    for key in ("matrix", "archetype", "pair", "pdf"):
        page = owner.get(f"/account/nexus/{key}")
        assert page.status_code == 200
        assert owner.post(f"/account/nexus/{key}", data={"csrf_token": "wrong"}).status_code == 403
        result = owner.post(f"/account/nexus/{key}", data={"csrf_token": owner.cookies["omni_portal_csrf"]})
        assert result.status_code == 200 and "Проверка пройдена" in result.text
    assert owner.get("/account/nexus/forge").status_code == 404
    for key in ("core", "admin", "profile"):
        assert owner.post(f"/account/nexus/{key}", data={"csrf_token": owner.cookies["omni_portal_csrf"]}).status_code == 405


@pytest.mark.parametrize("setting", ["", "test_owner", f"{OWNER},{PEER}"])
def test_not_configured_is_closed(clients, monkeypatch, setting):
    owner, *_ = clients
    login(owner, "test_owner")
    monkeypatch.setenv("OMNI_NEXUS_OWNER_ID", setting)
    assert 'href="/account/nexus"' not in owner.get("/account").text
    assert owner.get("/account/nexus").status_code == 404


def test_expired_session_loses_access(clients):
    owner, *_ = clients
    login(owner, "test_owner")
    with session_factory()() as db:
        token = token_hash(owner.cookies[SESSION_COOKIE])
        db.get(PortalSession, token).expires_at = utcnow() - timedelta(minutes=1)
        db.commit()
    assert owner.get("/account/nexus", follow_redirects=False).status_code == 303
    assert owner.post("/account/nexus/pdf").status_code == 404


def test_sections_and_diagnostics_round_trip(clients):
    owner, *_ = clients
    login(owner, "test_owner")
    graph = owner.get("/account/nexus?view=graph")
    assert graph.status_code == 200 and "Интерактивный граф Nexus" in graph.text
    assert "?view=graph#inspector" in graph.text
    checks = owner.get("/account/nexus?view=checks")
    assert checks.status_code == 200 and checks.text.count('aria-label="Проверить:') == 4
    assert "Forge / админка" not in checks.text
    archive = owner.get("/account/nexus?view=archive")
    assert "Forge / админка" in archive.text and 'aria-label="Проверить:' not in archive.text
    assert owner.get("/account/nexus?view=unknown").status_code == 404
    result = owner.post("/account/nexus/matrix?view=checks", data={
        "csrf_token": owner.cookies["omni_portal_csrf"],
    })
    assert result.status_code == 200 and "Проверка пройдена" in result.text
    assert 'href="/account/nexus?view=checks" aria-current="page"' in result.text
