from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session
from test_creative_content_studio import operator

from portal.db import engine, session_factory
from portal.models import GrowthLead
from scripts.studio_intake_pilot import SYNTHETIC
from scripts.studio_intake_pipeline import PilotPipeline, queue, sheet
from server import app

CONFIRMED = {"inputs": SYNTHETIC, "choices": {"welcome": 0, "consent": 0}}


@pytest.fixture
def pipeline(tmp_path):
    flow = PilotPipeline(tmp_path)
    yield flow
    flow.close()


def count(engine_, table):
    with engine_.connect() as conn:
        return conn.scalar(select(func.count()).select_from(table))


def test_wait_and_decline_leave_both_stores_empty(pipeline):
    for choices in ({}, {"welcome": 1}, {"welcome": 0, "consent": 1}):
        assert pipeline.accept("a", inputs=SYNTHETIC, choices=choices)["lead_id"] is None
    assert count(pipeline.crm, GrowthLead) == count(pipeline.crm, queue) == count(pipeline.sheets, sheet) == 0


def test_repeated_and_concurrent_event_is_one_lead_and_job(pipeline):
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: pipeline.accept("test-1", **CONFIRMED), range(8)))
    assert len({r["lead_id"] for r in results}) == 1
    assert sum(not r["duplicate"] for r in results) == 1
    assert count(pipeline.crm, GrowthLead) == count(pipeline.crm, queue) == 1


def test_queue_error_rolls_back_crm_row(pipeline):
    def fail_queue(_conn, _cursor, statement, *_args):
        if statement.startswith("INSERT INTO pilot_sheet_queue"):
            raise RuntimeError("synthetic queue failure")

    event.listen(pipeline.crm, "before_cursor_execute", fail_queue)
    with pytest.raises(RuntimeError, match="synthetic queue failure"):
        pipeline.accept("test-2", **CONFIRMED)
    assert count(pipeline.crm, GrowthLead) == count(pipeline.crm, queue) == 0


def test_timeout_after_write_then_restart_recovers_without_second_row(pipeline, tmp_path):
    lead_id = pipeline.accept("test-3", **CONFIRMED)["lead_id"]

    def lost_ack(*args):
        pipeline.local_sheet_write(*args)
        raise TimeoutError("synthetic")

    assert pipeline.deliver(lead_id, writer=lost_ack)["status"] == "retry"
    assert count(pipeline.crm, GrowthLead) == count(pipeline.sheets, sheet) == 1
    pipeline.close()
    reopened = PilotPipeline(tmp_path)
    try:
        result = reopened.deliver(lead_id)
        assert (result["status"], result["attempts"]) == ("delivered", 2)
        assert reopened.deliver(lead_id)["attempts"] == 2
        assert count(reopened.sheets, sheet) == 1
        with Session(reopened.crm) as db:
            assert db.get(GrowthLead, lead_id).contact == SYNTHETIC["contact"]
        with reopened.sheets.connect() as conn:
            row = conn.execute(select(sheet)).mappings().one()
            assert set(row) == {"lead_id", "row_number", "topic"}
    finally:
        reopened.close()


def test_test_lead_appears_in_actual_operator_crm(tmp_path, monkeypatch):
    # Migrate an independent database for the existing CRM/operator routes.
    directory = tmp_path / "migrated"
    directory.mkdir()
    url = "sqlite:///" + (directory / "pilot-crm.sqlite3").as_posix()
    monkeypatch.setenv("OMNI_PORTAL_DATABASE_URL", url)
    monkeypatch.setenv("OMNI_PORTAL_MIGRATION_URL", url)
    engine.cache_clear()
    session_factory.cache_clear()
    command.upgrade(Config(str(Path(__file__).resolve().parents[1] / "portal_alembic.ini")), "head")
    flow = PilotPipeline(directory)
    try:
        lead_id = flow.accept("test-console", **CONFIRMED)["lead_id"]
        assert TestClient(app).get("/support/growth").status_code == 401
        client = operator(monkeypatch)
        card = client.get("/support/growth", params={"lead": lead_id})
        assert card.status_code == 200
        assert SYNTHETIC["name"] in card.text
        assert SYNTHETIC["contact"] in card.text
    finally:
        flow.close()
        engine().dispose()
        engine.cache_clear()
        session_factory.cache_clear()
