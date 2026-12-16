"""Growth CRM lead conversion neither claims accounts nor shares private lead data."""

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from test_creative_content_studio import csrf, db_ready, operator, registered  # noqa: F401
from test_growth_board import add_lead

from portal.db import session_factory
from portal.models import (
    ClientProject,
    ClientProjectNotification,
    Customer,
    GrowthLead,
    GrowthLeadProject,
    GrowthLeadRecord,
    Organization,
)
from server import app

ROOT = "/support/growth"


def test_operator_creates_only_one_tenant_scoped_project(db_ready, monkeypatch):  # noqa: F811
    staff = operator(monkeypatch)
    customer = registered("clientorg")
    other_customer = registered("otherorg")
    lead_id = add_lead("Synthetic private CRM person")
    card = f"{ROOT}?lead={lead_id}"
    action = f"{ROOT}/{lead_id}/create-project"
    with session_factory()() as db:
        chosen = db.scalar(select(Customer).where(Customer.username == "clientorg")).org_id
        other = db.scalar(select(Customer).where(Customer.username == "otherorg")).org_id
        db.add(Organization(name="No active portal customer"))
        db.commit()
    detail = staff.get(card).text
    assert "Создать проект для клиента" in detail and f'value="{chosen}"' in detail
    assert "No active portal customer" not in detail
    assert "Создать проект для клиента" not in staff.get(ROOT).text
    token = csrf(staff, card)
    client_token = csrf(customer, "/account/projects")
    payload = {
        "csrf_token": token, "organization_id": chosen,
        "title": "Approved client portal", "brief": "Only the agreed public brief for this client organization.",
        "confirm_visibility": "yes",
    }
    bad = staff.post(action, data={**payload, "csrf_token": ""})
    assert bad.status_code == 403
    assert customer.post(action, data={**payload, "csrf_token": client_token}).status_code == 403
    assert TestClient(app).post(action, data=payload).status_code == 403
    assert staff.post(action, data={**payload, "confirm_visibility": ""}).status_code == 422
    assert staff.post(action, data={**payload, "organization_id": "absent"}).status_code == 422
    first = staff.post(action, data=payload, follow_redirects=False)
    assert first.status_code == 303
    project_path = first.headers["location"]
    project_id = project_path.rsplit("/", 1)[-1]
    assert project_path == f"/support/projects/{project_id}"
    assert staff.post(action, data=payload, follow_redirects=False).headers["location"] == project_path
    assert staff.post(action, data={**payload, "organization_id": other}).status_code == 409
    assert staff.get(project_path).status_code == 200
    assert "Открыть проект клиента" in staff.get(card).text
    account_path = f"/account/projects/{project_id}"
    portal = customer.get(account_path)
    assert portal.status_code == 200
    assert payload["brief"] in portal.text
    assert "Synthetic private CRM person" not in portal.text
    assert "board@example.invalid" not in portal.text
    assert other_customer.get(account_path).status_code == 404
    with session_factory()() as db:
        assert db.scalar(select(func.count()).select_from(ClientProject)) == 1
        assert db.scalar(select(func.count()).select_from(GrowthLeadProject)) == 1
        assert db.scalar(select(func.count()).select_from(ClientProjectNotification)) == 0
        assert db.get(GrowthLead, lead_id).status == "new"
        assert db.get(GrowthLeadProject, lead_id).project_id == project_id
        event = db.scalar(select(GrowthLeadRecord).where(GrowthLeadRecord.lead_id == lead_id))
        assert event.label == "Создан проект клиента"
