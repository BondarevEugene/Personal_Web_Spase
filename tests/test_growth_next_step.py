"""Test deadlines in the protected Growth CRM against synthetic data."""

from datetime import date, timedelta
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from test_creative_content_studio import csrf, db_ready, operator, registered  # noqa: F401
from test_growth_board import add_lead

from portal import growth_admin
from portal.db import session_factory
from portal.models import GrowthLead
from server import app

PATH = "/support/growth"
TODAY = date(2026, 12, 15)


def plan(lead_id, day, description="Отправить смету"):
    with session_factory()() as db:
        lead = db.get(GrowthLead, lead_id)
        lead.next_step = description
        lead.next_step_due = day
        db.commit()


def version(lead_id):
    with session_factory()() as db:
        return db.get(GrowthLead, lead_id).updated_at.isoformat()


def test_follow_up_queue_prioritizes_deadlines_and_excludes_closed(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.setattr(growth_admin, "_queue_today", lambda: TODAY)
    plan(add_lead("Late lead", status="qualified", days=2), TODAY - timedelta(days=1))
    plan(add_lead("Today lead", status="qualified", days=1), TODAY)
    plan(add_lead("Future lead", status="qualified"), TODAY + timedelta(days=1))
    plan(add_lead("Closed lead", status="won"), TODAY - timedelta(days=1))
    add_lead("Unscheduled lead", status="qualified")
    client = operator(monkeypatch)
    board = client.get(PATH)
    assert board.status_code == 200
    assert board.text.index("Late lead") < board.text.index("Today lead") < board.text.index("Future lead")
    assert "Просрочено" in board.text and "Сегодня" in board.text
    for due, eligible in [("late", "Late"), ("today", "Today"), ("unscheduled", "Unscheduled")]:
        page = client.get(PATH, params={"view": "list", "due": due})
        assert page.status_code == 200
        assert f"{eligible} lead" in page.text
        assert all(other + " lead" not in page.text for other in ("Late", "Today", "Future", "Closed", "Unscheduled")
                   if other != eligible)


def test_save_and_complete_step_only_changes_the_plan(monkeypatch, db_ready):  # noqa: F811
    monkeypatch.setattr(growth_admin, "_queue_today", lambda: TODAY)
    lead_id = add_lead("Work in progress", status="qualified")
    url = f"{PATH}/{lead_id}/next-step"
    client = operator(monkeypatch)
    old = version(lead_id)
    fields = {
        "next_step": "  Отправить смету  ", "next_step_due": str(TODAY), "expected_update": old,
    }
    assert TestClient(app).post(url, data=fields).status_code == 403
    visitor = registered("growthstepvisitor")
    assert visitor.post(url, data={
        **fields, "csrf_token": visitor.cookies.get("omni_portal_csrf"),
    }).status_code == 403
    token = csrf(client, PATH)

    def submit(**overrides):
        return client.post(url, follow_redirects=False, data={**fields, "csrf_token": token, **overrides})

    assert "step_invalid" in submit(next_step_due="2026-02-30").headers["location"]
    assert "step_invalid" in submit(next_step=" \t ").headers["location"]
    assert "step_saved" in submit().headers["location"]
    assert "step_conflict" in submit(next_step="Не затереть свежий шаг").headers["location"]
    with session_factory()() as db:
        saved = db.get(GrowthLead, lead_id)
        assert saved.next_step == "Отправить смету"
        assert saved.next_step_due == TODAY

    result = submit(intent="done", next_step="", next_step_due="", expected_update=version(lead_id))
    assert result.status_code == 303 and "step_done" in result.headers["location"]
    with session_factory()() as db:
        saved = db.get(GrowthLead, lead_id)
        assert saved.status == "qualified" and saved.next_step is None and saved.next_step_due is None

    closed = add_lead("Closed lead", status="lost")
    rejected = client.post(f"{PATH}/{closed}/next-step", follow_redirects=False, data={
        **fields, "csrf_token": token, "expected_update": version(closed),
    })
    assert "step_conflict" in rejected.headers["location"]


def test_upgrade_preserves_existing_inquiries(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'upgrade.sqlite3'}"
    monkeypatch.setenv("OMNI_PORTAL_MIGRATION_URL", url)
    monkeypatch.setenv("OMNI_PORTAL_DATABASE_URL", url)
    config = Config(str(Path(__file__).resolve().parents[1] / "portal_alembic.ini"))
    command.upgrade(config, "20261214_portal_24")
    database = create_engine(url)
    try:
        with database.begin() as conn:
            conn.execute(text(
                "INSERT INTO portal_growth_leads "
                "(id,name,contact,topic,message,source_path,utm_source,utm_medium,utm_campaign,"
                "status,telegram_status,created_at,updated_at) VALUES "
                "('legacy-test','Existing','a@example.invalid','CRM','Keep this','/studio','','','',"
                "'review','sent',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"
            ))
        command.upgrade(config, "head")
        with database.connect() as conn:
            row = conn.execute(text(
                "SELECT name, status, telegram_status, next_step, next_step_due FROM portal_growth_leads"
            )).one()
            assert tuple(row) == ("Existing", "review", "sent", None, None)
        assert "next_step_due" in {c["name"] for c in inspect(database).get_columns("portal_growth_leads")}
    finally:
        database.dispose()
