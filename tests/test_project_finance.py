"""Operator-only planned and actual figures on a migrated portal database."""
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_creative_content_studio import db_ready, operator, registered  # noqa: F401

from portal.db import session_factory
from portal.models import ClientProject, Customer
from portal.project_finance import (
    ProjectFinanceEntry,
    ProjectFinancePlan,
    parse_minor,
    project_finance_summary,
)
from server import app

PLAN = {"currency": "EUR", "revenue": "1000,10", "cost": "600.01"}
NOTE = "Confidential cost of project delivery"


def _project(username, title):
    with session_factory()() as db:
        owner = db.scalar(select(Customer).where(Customer.username == username))
        project = ClientProject(org_id=owner.org_id, created_by_id=owner.id, title=title,
                                brief="Project request", status="planning")
        db.add(project)
        db.flush()
        project_id = project.id
        db.commit()
    return project_id


def _post(client, path, data, expected=303):
    response = client.post(path, follow_redirects=False, data={
        **data, "csrf_token": client.cookies.get("omni_portal_csrf"),
    })
    assert response.status_code == expected, response.text[:500]
    return response


def test_money_uses_exact_minor_units_without_rounding():
    assert parse_minor("1000,10") == 100010
    assert parse_minor("001.01") == 101
    assert parse_minor("0", allow_zero=True) == 0
    for bad in ("0", "NaN", "0.001", "1e2", "+1", "-0.01", "1000000000", "1 000", "๑"):
        with pytest.raises(ValueError):
            parse_minor(bad)


def test_portal_accounting_requires_staff_and_preserves_ledger(db_ready, monkeypatch):  # noqa: F811
    customer = registered("accountingclient")
    client = operator(monkeypatch)
    project_id = _project("accountingclient", "Test project for management")
    second_id = _project("accountingclient", "Separate project")
    base = f"/support/projects/{project_id}/finance"
    second = f"/support/projects/{second_id}/finance"
    assert TestClient(app).get(base).status_code == 401
    assert customer.get(base).status_code == 403
    assert client.get(base).headers["Cache-Control"] == "no-store"
    assert customer.get(f"/account/projects/{project_id}").status_code == 200
    assert client.post(base + "/plan", data=PLAN).status_code == 403
    _post(customer, base + "/plan", PLAN, 403)
    _post(client, base + "/entries", {}, 409)
    _post(client, base + "/plan", PLAN)
    _post(client, second + "/plan", PLAN)
    _post(client, base + "/plan", {**PLAN, "currency": "USD"}, 409)
    key = str(uuid4())
    payload = {"request_id": key, "kind": "revenue", "amount": "500.05",
               "occurred_on": "2026-01-07", "note": "Recorded revenue"}
    _post(client, base + "/entries", {**payload, "occurred_on": "2036-01-07"}, 422)
    _post(client, base + "/entries", payload)
    _post(client, base + "/entries", payload)
    _post(client, base + "/entries", {**payload, "amount": "500.06"}, 409)
    _post(client, base + "/entries", {**payload, "request_id": str(uuid4()),
                                      "kind": "labor", "amount": "33,31", "note": NOTE})
    with session_factory()() as db:
        assert db.get(ProjectFinancePlan, project_id).currency == "EUR"
        assert project_finance_summary(db, project_id) == {
            "revenue": 50005, "direct_cost": 0, "labor": 3331, "cost": 3331, "margin": 46674,
        }
        assert project_finance_summary(db, second_id)["revenue"] == 0
        labor = db.scalar(select(ProjectFinanceEntry).where(ProjectFinanceEntry.kind == "labor"))
        labor_id = labor.id
    assert NOTE in client.get(base).text
    customer_view = customer.get(f"/account/projects/{project_id}").text
    assert NOTE not in customer_view and base not in customer_view
    assert NOTE not in client.get(second).text
    _post(client, second + f"/entries/{labor_id}/reverse", {"reason": "No other project access"}, 404)
    reversal = base + f"/entries/{labor_id}/reverse"
    _post(client, reversal, {"reason": "Wrong project cost"})
    _post(client, reversal, {"reason": "Retry request"})
    with session_factory()() as db:
        entries = db.scalars(select(ProjectFinanceEntry).where(ProjectFinanceEntry.project_id == project_id)).all()
        assert len(entries) == 3
        assert project_finance_summary(db, project_id)["margin"] == 50005
        correction = next(row for row in entries if row.reversal_of_id)
        original = next(row for row in entries if row.id == labor_id)
        assert correction.amount_minor == -original.amount_minor
        assert correction.occurred_on == original.occurred_on
        db.get(ClientProject, project_id).status = "accepted"
        db.commit()
    _post(client, base + "/plan", PLAN, 409)
    # Final revenue/costs can arrive after work has been accepted.
    _post(client, base + "/entries", {**payload, "request_id": str(uuid4()), "kind": "direct_cost"})
    assert "Сторнировано" in client.get(base).text
