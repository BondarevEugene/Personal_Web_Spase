"""Private task budgets and prospective time valuations."""

from fastapi.testclient import TestClient
from sqlalchemy import select
from test_creative_content_studio import csrf, db_ready, operator, registered  # noqa: F401

from portal.db import session_factory
from portal.models import ClientProject, ClientProjectTask, Customer
from portal.project_budget import ProjectTimeValuation, budget_context, labor_value
from server import app


def test_integer_minor_valuation_rounds_half_up():
    assert labor_value(30, 101) == 51
    assert labor_value(1, 29) == 0
    assert labor_value(90, 12000) == 18000


def test_private_budget_plan_amounts_and_immutable_labor_rates(db_ready, monkeypatch):  # noqa: F811
    staff, customer = operator(monkeypatch), registered("budgetclient")
    with session_factory()() as db:
        user = db.scalar(select(Customer).where(Customer.username == "budgetclient"))
        staff_id = db.scalar(select(Customer.id).where(Customer.id != user.id))
        project = ClientProject(org_id=user.org_id, created_by_id=user.id, title="Budget example",
                                brief="Synthetic internal budget scenario for test.")
        db.add(project)
        db.flush()
        task = ClientProjectTask(project_id=project.id, title="Prototype", assignee_id=staff_id, estimate_minutes=180)
        db.add(task)
        db.flush()
        pid, tid = project.id, task.id
        db.commit()
    route = f"/support/projects/{pid}/finance"
    project_route = f"/support/projects/{pid}"

    def post(path, values):
        return staff.post(path, data={
            **values, "csrf_token": csrf(staff, project_route),
        }, follow_redirects=False)

    def work(minutes):
        return post(project_route + f"/tasks/{tid}/time", {"minutes": minutes, "note": "Synthetic work"})

    assert TestClient(app).get(route).status_code == 401
    assert customer.get(route).status_code == 403
    assert customer.post(route + "/budget/direct", data={
        "amount": "10", "csrf_token": csrf(customer, f"/account/projects/{pid}"),
    }).status_code == 403
    assert work(30).status_code == 303  # before a rate: unpriced, not retroactively valued
    assert post(route + "/plan", {"currency": "UAH", "revenue": "2400", "cost": "1500"}).status_code == 303
    assert post(route + "/budget/direct", {"amount": "250"}).status_code == 303
    assert "Расчёт неполный" in staff.get(route).text
    assert post(route + "/budget/rate", {"amount": "400", "person_id": staff_id}).status_code == 303
    assert "1 450,00" in staff.get(route).text
    assert post(project_route + f"/tasks/{tid}/schedule", {"estimate_minutes": "150"}).status_code == 303
    assert "1 250,00" in staff.get(route).text
    assert post(project_route + f"/tasks/{tid}/schedule", {"estimate_minutes": "180"}).status_code == 303
    assert work(45).status_code == 303
    assert post(route + "/budget/rate", {"amount": "500", "person_id": staff_id}).status_code == 303
    assert work(15).status_code == 303
    with session_factory()() as db:
        b = budget_context(db, pid, 150000, 240000)
        assert b["cost"] == 175000 and b["variance"] == 25000 and b["margin"] == 65000
        assert b["time_minutes"] == 90 and b["valued_minutes"] == 60
        assert b["time_value"] == 42500
        vals = db.scalars(select(ProjectTimeValuation).order_by(ProjectTimeValuation.minutes.desc())).all()
        assert [(r.hourly_minor, r.amount_minor) for r in vals] == [(40000, 30000), (50000, 12500)]
    account = customer.get(f"/account/projects/{pid}")
    assert "Расчёт бюджета по задачам" not in account.text and "1 750,00" not in account.text
