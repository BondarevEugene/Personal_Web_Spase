"""Verify the protected board, filters and status moves with synthetic leads."""

from datetime import timedelta

from fastapi.testclient import TestClient
from test_creative_content_studio import csrf, db_ready, operator, registered  # noqa: F401

from portal.db import session_factory
from portal.models import GrowthLead, utcnow
from server import app

PATH = "/support/growth"


def add_lead(name, *, status="new", days=0):
    with session_factory()() as db:
        lead = GrowthLead(
            name=name, status=status, contact="board@example.invalid", topic="CRM",
            message="Синтетическая заявка", created_at=utcnow() - timedelta(days=days),
        )
        db.add(lead)
        db.flush()
        lead_id = lead.id
        db.commit()
    return lead_id


def test_board_default_and_list_pagination(db_ready, monkeypatch):  # noqa: F811
    old_id = add_lead("Old priority", days=2)
    for index in range(36):
        add_lead(f"Fresh sample {index:02d}")
    against = add_lead("Closed sample", status="won", days=3)
    assert TestClient(app).get(PATH).status_code == 401
    client = operator(monkeypatch)
    board = client.get(PATH)
    assert board.headers["Cache-Control"] == "no-store"
    assert board.headers["X-Robots-Tag"] == "noindex"
    assert board.text.count("data-lane=") == 6
    assert "Все заявки этапа (37)" in board.text
    assert f'id="lead-{old_id}"' in board.text
    assert f'id="lead-{against}"' in board.text
    waiting = client.get(PATH, params={"view": "list", "overdue": "true"})
    assert "Old priority" in waiting.text and "Fresh sample" not in waiting.text
    assert "Closed sample" not in waiting.text
    assert "Дальше →" in client.get(PATH, params={"view": "list", "status": "new"}).text
    page_two = client.get(PATH, params={"view": "list", "status": "new", "page": 2})
    assert "Страница 2" in page_two.text and "Old priority" in page_two.text
    found = client.get(PATH, params={"view": "list", "q": "closed SAMPLE"})
    assert "Closed sample" in found.text and "Old priority" not in found.text
    escaped = client.get(PATH, params={"q": "%"})
    assert "Old priority" not in escaped.text


def test_move_is_protected_persistent_and_rejects_stale_cards(db_ready, monkeypatch):  # noqa: F811
    lead_id = add_lead("Move me")
    url = f"{PATH}/{lead_id}/status"
    visitor = registered("growthvisitor")
    foreign_csrf = visitor.cookies.get("omni_portal_csrf")
    assert visitor.post(url, data={"csrf_token": foreign_csrf, "status": "review"}).status_code == 403
    client = operator(monkeypatch)
    assert client.post(url, data={"status": "review"}).status_code == 403
    token = csrf(client, PATH)
    assert client.post(url, data={"csrf_token": token, "status": "unknown"}).status_code == 422
    moved = client.post(url, data={
        "csrf_token": token, "expected_status": "new", "status": "review",
        "view": "list", "q": "Move me",
    }, follow_redirects=False)
    assert moved.status_code == 303
    assert "view=list" in moved.headers["location"] and "q=Move+me" in moved.headers["location"]
    assert "Этап заявки обновлён" in client.get(moved.headers["location"]).text
    stale = client.post(url, data={
        "csrf_token": client.cookies.get("omni_portal_csrf"), "expected_status": "new", "status": "won",
    }, follow_redirects=False)
    assert stale.status_code == 303 and "result=conflict" in stale.headers["location"]
    assert "Этап уже поменялся" in client.get(stale.headers["location"]).text
    with session_factory()() as db:
        assert db.get(GrowthLead, lead_id).status == "review"


def test_mobile_board_mounts_all_stages_and_reopens_destination(db_ready, monkeypatch):  # noqa: F811
    lead_id = add_lead("Mobile transfer")
    client = operator(monkeypatch)
    board = client.get(PATH)
    assert '<select id="mobile-lane" hidden aria-controls="growth-pipeline" data-lane-select>' in board.text
    assert '<option value="new">Новые (1)</option>' in board.text
    assert 'id="stage-won"' in board.text
    assert 'data-lane-picker' not in client.get(PATH, params={"view": "list"}).text
    assert board.text.count('data-stage-switch=') == 6
    assert 'aria-controls="stage-won"' in board.text
    assert 'class="mobile-stage-targets"' in board.text
    assert 'name="status" value="review" data-stage-color="review"' in board.text
    assert client.get("/studio-assets/growth-board.js?v=3").status_code == 200

    form = {"expected_status": "new", "status": "review"}
    moved = client.post(f"{PATH}/{lead_id}/status", follow_redirects=False, data={
        **form, "csrf_token": csrf(client, PATH), "mobile_board": "true",
    })
    assert moved.headers["location"].endswith("#stage-review")
    assert '<option value="review">На разборе (1)</option>' in client.get(PATH).text

    stale = client.post(f"{PATH}/{lead_id}/status", follow_redirects=False, data={
        "expected_status": "new", "status": "won", "csrf_token": csrf(client, PATH), "mobile_board": "true",
    })
    assert "result=conflict" in stale.headers["location"]
    assert stale.headers["location"].endswith("#stage-review")

    desktop = client.post(f"{PATH}/{lead_id}/status", follow_redirects=False, data={
        "expected_status": "review", "status": "won", "csrf_token": csrf(client, PATH),
    })
    assert "#" not in desktop.headers["location"]
