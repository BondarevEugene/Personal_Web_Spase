"""Portal production intake and one-time release migrations."""
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_creative_content_studio import db_ready, operator  # noqa: F401

from omni_site import telegram_leads
from portal import db as portal_db
from portal.models import GrowthLead
from scripts import prepare_portal_release
from server import app

LEAD = {
    "name": "QA lead", "contact": "test@example.invalid", "topic": "CRM",
    "message": "Synthetic acceptance test for Growth CRM", "consent": True,
}


def test_railway_without_postgres_stops_before_collecting_contact(monkeypatch):
    monkeypatch.setenv("RAILWAY_ENVIRONMENT_ID", "test-railway")
    monkeypatch.delenv("OMNI_PORTAL_DATABASE_URL", raising=False)

    def unexpected_db():
        raise AssertionError("Must not store in Railway container SQLite")

    monkeypatch.setattr(telegram_leads, "session_factory", unexpected_db)
    client = TestClient(app)
    studio = client.get("/studio")
    assert studio.status_code == 200
    assert 'id="lead-form"' not in studio.text
    assert "Форма пока недоступна" in studio.text
    assert client.post("/studio/api/lead", json=LEAD).status_code == 503


def test_release_without_db_does_not_migrate_container_sqlite(monkeypatch):
    monkeypatch.delenv("OMNI_PORTAL_DATABASE_URL", raising=False)
    monkeypatch.delenv("OMNI_PORTAL_MIGRATION_URL", raising=False)
    calls = []
    monkeypatch.setattr(prepare_portal_release.command, "upgrade", lambda *args: calls.append(args))
    assert prepare_portal_release.main() == 0
    assert calls == []


def test_release_requires_matching_direct_db(monkeypatch):
    monkeypatch.setenv("OMNI_PORTAL_DATABASE_URL", "postgresql://pool.example.invalid/omni")
    monkeypatch.setenv("OMNI_PORTAL_MIGRATION_URL", "postgresql://direct.example.invalid/other")
    calls = []
    monkeypatch.setattr(prepare_portal_release.command, "upgrade", lambda *args: calls.append(args))
    assert prepare_portal_release.main() == 1
    assert calls == []
    monkeypatch.setenv("OMNI_PORTAL_MIGRATION_URL", "postgresql://direct.example.invalid/omni")
    assert prepare_portal_release.main() == 0
    assert len(calls) == 1 and calls[0][1] == "head"


def test_local_migrated_intake_inserts_one_visible_lead(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.delenv("RAILWAY_ENVIRONMENT_ID", raising=False)
    monkeypatch.delenv("OMNI_STUDIO_BOT_TOKEN", raising=False)
    monkeypatch.setattr(telegram_leads, "_CLIENT_HITS", telegram_leads.defaultdict(telegram_leads.deque))
    client = TestClient(app)
    assert 'id="lead-form"' in client.get("/studio").text
    result = client.post("/studio/api/lead", json=LEAD)
    assert result.status_code == 200 and result.json() == {"ok": True}
    assert client.get("/support/growth").status_code == 401
    staff = operator(monkeypatch)
    inbox = staff.get("/support/growth")
    assert inbox.status_code == 200
    assert LEAD["name"] in inbox.text and LEAD["message"] not in inbox.text
    with portal_db.session_factory()() as db:
        lead_id = db.scalars(select(GrowthLead.id).where(GrowthLead.message == LEAD["message"])).one()
    assert staff.get("/support/growth", params={"lead": lead_id}).text.count(LEAD["message"]) == 1


def test_bare_neon_url_uses_packaged_driver_for_runtime_and_migrations(monkeypatch):
    from sqlalchemy import create_engine, make_url

    url = "postgresql://app:p%40ss@direct.example.invalid/omni?sslmode=require"
    monkeypatch.setenv("OMNI_PORTAL_DATABASE_URL", url)
    monkeypatch.delenv("OMNI_PORTAL_MIGRATION_URL", raising=False)
    assert portal_db.has_portal_postgres()
    for configured in (portal_db.database_url(), portal_db.migration_url()):
        assert make_url(configured).set(drivername="postgresql") == make_url(url)
        engine = create_engine(configured)
        assert engine.dialect.driver == "psycopg2"
        engine.dispose()
