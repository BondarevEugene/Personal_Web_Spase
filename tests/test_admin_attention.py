"""Admin attention queues use real records, with no unsolicited fleet queries."""

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select
from test_creative_content_studio import csrf, db_ready, operator, registered  # noqa: F401
from test_growth_board import add_lead
from test_growth_next_step import plan, version

from portal.db import session_factory
from portal.fleet_gateway import Connection, Observation
from portal.growth_admin import _queue_today
from portal.models import Customer, SupportEvent, SupportMessage, SupportTicket, utcnow
from routers import admin
from server import app


def support_fixture():
    base = utcnow() - timedelta(days=2)
    with session_factory()() as db:
        client = db.scalar(select(Customer).where(Customer.username == "attentionvisitor"))
        staff = db.scalar(select(Customer).where(Customer.username == "creativeowner"))
        ids = {}
        for key, subject, status in (
            ("new", "New needs reply", "new"),
            ("answered", "Previously answered", "new"),
            ("replied", "Customer answered waiting", "waiting_customer"),
            ("waiting", "Still waiting on customer", "waiting_customer"),
            ("closed", "Closed with a new message", "closed"),
        ):
            ticket = SupportTicket(
                org_id=client.org_id, created_by_id=client.id, subject=subject,
                category="question", description="Private original body", status=status,
                created_at=base, updated_at=base,
            )
            db.add(ticket)
            db.flush()
            ids[key] = ticket.id
            if status == "waiting_customer":
                db.add(SupportEvent(
                    ticket_id=ticket.id, actor_id=staff.id, old_status="review",
                    new_status=status, created_at=base + timedelta(hours=2),
                ))
            if key != "new":
                db.add(SupportMessage(
                    ticket_id=ticket.id, author_id=staff.id if key == "answered" else client.id,
                    body="Private thread body", created_at=base + timedelta(hours=1 if key == "waiting" else 3),
                ))
        db.commit()
    return ids


def test_admin_is_private_and_links_to_exact_queue_entries(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.delenv("OMNI_FLEET_CRM_ORIGIN", raising=False)
    monkeypatch.delenv("OMNI_FLEET_CONNECTIONS", raising=False)

    def unexpected_network():
        raise AssertionError("Default Admin Center must not fetch remote signals")

    monkeypatch.setattr(admin, "fleet_observations", unexpected_network)
    assert TestClient(app).get("/admin").status_code == 401
    visitor = registered("attentionvisitor")
    assert visitor.get("/admin?check_bots=true").status_code == 403
    client = operator(monkeypatch)
    tickets = support_fixture()
    overdue = add_lead("Overdue client", status="qualified")
    plan(overdue, _queue_today() - timedelta(days=2), "Send overdue estimate")
    closed = add_lead("Won client", status="won")
    plan(closed, _queue_today() - timedelta(days=5), "Closed estimate")
    today = add_lead("Today client", status="contacted")
    plan(today, _queue_today(), "Today's estimate")

    response = client.get("/admin")
    assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Robots-Tag"] == "noindex"
    assert "Требует внимания" in response.text and "Send overdue estimate" in response.text
    assert "Closed estimate" not in response.text and "Today's estimate" not in response.text
    assert "Состояние ботов неизвестно" in response.text and "board@example.invalid" not in response.text
    assert "Private original body" not in response.text and "Private thread body" not in response.text
    for key in ("new", "replied"):
        assert f'/support/desk/{tickets[key]}' in response.text
    for key in ("answered", "waiting", "closed"):
        assert f'/support/desk/{tickets[key]}' not in response.text
    queue = client.get("/support/desk?attention=true")
    assert "New needs reply" in queue.text and "Customer answered waiting" in queue.text
    assert "Previously answered" not in queue.text and "Still waiting on customer" not in queue.text

    path = f"/support/growth?lead={overdue}"
    assert f'href="{path}#lead-{overdue}"' in response.text
    assert visitor.get(path).status_code == 403
    selected = client.get(path)
    assert f'id="lead-{overdue}"' in selected.text and f'id="lead-{today}"' not in selected.text
    changed = client.post(f"/support/growth/{overdue}/next-step", data={
        "csrf_token": csrf(client, path), "expected_update": version(overdue),
        "intent": "done", "focus_lead": overdue,
    }, follow_redirects=False)
    assert changed.status_code == 303 and f"lead={overdue}" in changed.headers["location"]
    assert "Send overdue estimate" not in client.get("/admin").text


def test_bot_signals_are_opt_in_and_never_report_health_from_railway(db_ready, monkeypatch):  # noqa: F811
    client = operator(monkeypatch)
    monkeypatch.setattr(admin, "fleet_configuration", lambda: (
        "https://registry.example.invalid", (Connection("pilot", "PilotStudioBot", 123, "sensitive_key"),),
    ))
    calls = []

    def check_signals():
        calls.append(1)
        return [Observation("pilot", "PilotStudioBot", "Signal stale", heartbeat_utc="2026-12-15 14:00:00 UTC")], ""

    monkeypatch.setattr(admin, "fleet_observations", check_signals)
    pending = client.get("/admin")
    assert "ещё не проверены" in pending.text and not calls
    checked = client.get("/admin?check_bots=true")
    assert calls == [1] and checked.status_code == 200
    assert "Сигнал устарел" in checked.text and "@PilotStudioBot" in checked.text
    assert "обработку заказов" in checked.text and "sensitive_key" not in checked.text
