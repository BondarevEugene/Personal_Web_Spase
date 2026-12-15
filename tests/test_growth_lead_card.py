"""Exercise private lead detail, priorities, records and scoped downloads."""

from datetime import timedelta
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select, text
from test_creative_content_studio import csrf, db_ready, operator, registered  # noqa: F401
from test_growth_board import add_lead
from test_growth_next_step import version

from portal.db import session_factory
from portal.growth_admin import _queue_today
from portal.models import GrowthLead, GrowthLeadRecord

PATH = "/support/growth"


def test_planning_card_and_admin_deadline_queue(db_ready, monkeypatch):  # noqa: F811
    client = operator(monkeypatch)
    lead_id = add_lead("Example lead")
    card = f"{PATH}?lead={lead_id}"
    assert "board@example.invalid" not in client.get(PATH).text
    assert "Синтетическая заявка" not in client.get(PATH).text
    detail = client.get(card)
    assert "board@example.invalid" in detail.text and "Синтетическая заявка" in detail.text
    assert "История изменений" in detail.text
    date = _queue_today() - timedelta(days=1)
    old = version(lead_id)
    token = csrf(client, card)
    changed = client.post(f"{PATH}/{lead_id}/planning", data={
        "csrf_token": token, "priority": "urgent", "deadline": date.isoformat(), "expected_update": old,
    }, follow_redirects=False)
    assert changed.status_code == 303 and "planning_saved" in changed.headers["location"]
    stale = client.post(f"{PATH}/{lead_id}/planning", data={
        "csrf_token": token, "priority": "low", "deadline": "", "expected_update": old,
    }, follow_redirects=False)
    assert "step_conflict" in stale.headers["location"]
    assert "Приоритет: Срочно" in client.get(card).text
    dashboard = client.get("/admin").text
    assert "Дедлайны заявок" in dashboard and "Просрочен " + date.strftime("%d.%m.%Y") in dashboard
    assert f'id="lead-{lead_id}"' in client.get(PATH, params={"ending": "true"}).text
    with session_factory()() as db:
        lead = db.get(GrowthLead, lead_id)
        assert lead.priority == "urgent" and lead.deadline == date and lead.next_step_due is None


def test_private_materials_and_history(db_ready, monkeypatch):  # noqa: F811
    client = operator(monkeypatch)
    visitor = registered("cardvisitor")
    lead_id = add_lead("Example lead")
    other_id = add_lead("Other lead")
    card = f"{PATH}?lead={lead_id}"
    token = csrf(client, card)
    base = f"{PATH}/{lead_id}"
    payload = b"%PDF-1.4\n%%EOF\n"

    invalid = client.post(base + "/links", data={
        "csrf_token": token, "label": "Bad", "url": "javascript:alert(1)",
    }, follow_redirects=False)
    assert "link_invalid" in invalid.headers["location"]
    unsafe = client.post(base + "/files", data={"csrf_token": token},
                         files={"attachment": ("fake.pdf", b"not a PDF", "application/pdf")},
                         follow_redirects=False)
    assert "file_invalid" in unsafe.headers["location"]
    csrf_failure = client.post(base + "/files", files={"attachment": ("spec.pdf", payload, "application/pdf")})
    assert csrf_failure.status_code == 403
    outsider = visitor.post(base + "/files", files={"attachment": ("spec.pdf", payload, "application/pdf")})
    assert outsider.status_code == 403
    assert client.post(base + "/files", data={"csrf_token": token},
                       files={"attachment": ("бриф.pdf", payload, "application/pdf")},
                       follow_redirects=False).status_code == 303
    assert client.post(base + "/links", data={
        "csrf_token": token, "label": "Смета", "url": "https://example.invalid/estimate",
    }, follow_redirects=False).status_code == 303
    new_stage = client.post(base + "/status", data={
        "csrf_token": token, "status": "review", "expected_status": "new", "focus_lead": lead_id,
    }, follow_redirects=False)
    assert new_stage.status_code == 303
    opened = client.get(card)
    assert "бриф.pdf" in opened.text and "Смета" in opened.text
    assert "Прикреплён файл" in opened.text and "Добавлена ссылка" in opened.text
    assert "Этап: Новые → На разборе" in opened.text
    assert 'rel="noopener noreferrer"' in opened.text
    with session_factory()() as db:
        file_id = db.scalar(select(GrowthLeadRecord.id).where(GrowthLeadRecord.kind == "file"))
    download = f"{base}/files/{file_id}"
    assert visitor.get(download).status_code == 403
    assert client.get(f"{PATH}/{other_id}/files/{file_id}").status_code == 404
    result = client.get(download)
    assert result.status_code == 200 and result.content == payload
    assert result.headers["Content-Disposition"].startswith("attachment;")
    assert result.headers["Cache-Control"] == "private, no-store"


def test_additive_upgrade_keeps_existing_leads(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'card.sqlite3'}"
    monkeypatch.setenv("OMNI_PORTAL_MIGRATION_URL", url)
    monkeypatch.setenv("OMNI_PORTAL_DATABASE_URL", url)
    config = Config(str(Path(__file__).resolve().parents[1] / "portal_alembic.ini"))
    command.upgrade(config, "20261215_portal_25")
    engine = create_engine(url)
    try:
        with engine.begin() as db:
            db.execute(text(
                "INSERT INTO portal_growth_leads "
                "(id,name,contact,topic,message,source_path,utm_source,utm_medium,utm_campaign,"
                "status,telegram_status,created_at,updated_at) VALUES "
                "('prior-card','Existing','x@example.invalid','CRM','info','/studio','','','',"
                "'review','sent',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"
            ))
        command.upgrade(config, "head")
        with engine.connect() as db:
            assert tuple(db.execute(text(
                "SELECT id, priority, deadline FROM portal_growth_leads"
            )).one()) == ("prior-card", "normal", None)
            assert db.execute(text("SELECT count(*) FROM portal_growth_lead_records")).scalar_one() == 0
    finally:
        engine.dispose()
