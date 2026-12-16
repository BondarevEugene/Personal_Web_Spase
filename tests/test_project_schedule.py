"""Forecast dates, plan/actual worklogs, and private scheduling controls."""

from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import insert, select
from test_creative_content_studio import csrf, db_ready, operator, registered  # noqa: F401

from portal import client_projects
from portal.db import session_factory
from portal.models import (
    ClientProject,
    ClientProjectTask,
    ClientProjectTimeEntry,
    Customer,
)
from portal.project_schedule import ForecastTask, calculate_forecast, dependency_order
from portal.project_work import task_context

FRIDAY = date(2026, 12, 18)
MONDAY = date(2026, 12, 21)
TUESDAY = date(2026, 12, 22)
WEDNESDAY = date(2026, 12, 23)


def test_parallel_tasks_merge_at_late_predecessor_and_calculate_slack():
    tasks = [
        ForecastTask("design", duration=1, plan_finish=FRIDAY),
        ForecastTask("api", duration=2, plan_finish=MONDAY),
        ForecastTask("ship", duration=2, plan_finish=TUESDAY),
    ]
    result = calculate_forecast(tasks, {"ship": {"design", "api"}}, FRIDAY)
    assert result.baseline == TUESDAY
    assert result.finish == WEDNESDAY and result.incomplete == 0
    assert result.rows["design"].slack == 1 and not result.rows["design"].critical
    assert result.rows["api"].finish == MONDAY and result.rows["api"].critical
    assert result.rows["ship"].start == TUESDAY and result.rows["ship"].critical


def test_new_forecast_keeps_baseline_and_never_invents_remaining_effort():
    tasks = [
        ForecastTask("old", state="completed", actual_finish=FRIDAY),
        ForecastTask("in-progress", state="in_progress", plan_start=FRIDAY, plan_finish=MONDAY, duration=2),
        ForecastTask("after", duration=1),
    ]
    links = {"in-progress": {"old"}, "after": {"in-progress"}}
    result = calculate_forecast(tasks, links, MONDAY)
    assert result.incomplete == 2 and result.baseline == MONDAY
    assert result.rows["in-progress"].finish is None
    assert result.rows["after"].issue == "Нет прогноза по предшественнику"
    assert not any(row.critical for row in result.rows.values())
    tasks[1] = ForecastTask("in-progress", state="in_progress", remaining=2, plan_finish=MONDAY)
    result = calculate_forecast(tasks, links, MONDAY)
    assert result.rows["in-progress"].start == MONDAY
    assert result.finish == WEDNESDAY and result.baseline == MONDAY


def test_no_legacy_actual_date_is_invented_and_nonworking_dates_are_skipped():
    tasks = [ForecastTask("done", state="completed"), ForecastTask("next", duration=1)]
    result = calculate_forecast(tasks, {"next": {"done"}}, date(2026, 12, 19))
    assert result.rows["done"].finish is None
    assert result.rows["next"].start == result.finish == MONDAY


@pytest.mark.parametrize("links", [{"a": {"a"}}, {"a": {"b"}, "b": {"a"}}, {"a": {"foreign"}}])
def test_reject_invalid_dependencies(links):
    with pytest.raises(ValueError):
        dependency_order({"a", "b"}, links)


def test_operator_schedule_gates_and_customer_isolation(db_ready, monkeypatch):  # noqa: F811
    staff = operator(monkeypatch)
    customer = registered("plansowner")
    outsider = registered("plansoutside")
    monkeypatch.setattr(client_projects, "_project_today", lambda: FRIDAY)
    with session_factory()() as db:
        user = db.scalar(select(Customer).where(Customer.username == "plansowner"))
        other = db.scalar(select(Customer).where(Customer.username == "plansoutside"))
        project = ClientProject(org_id=user.org_id, created_by_id=user.id, title="Schedule project",
                                brief="Project intake acceptance description.")
        foreign_project = ClientProject(org_id=other.org_id, created_by_id=other.id, title="Another project",
                                        brief="Different organization private project.")
        db.add_all([project, foreign_project])
        db.flush()
        a = ClientProjectTask(project_id=project.id, title="Design")
        b = ClientProjectTask(project_id=project.id, title="Build")
        foreign = ClientProjectTask(project_id=foreign_project.id, title="Other task")
        db.add_all([a, b, foreign])
        db.flush()
        pid, a_id, b_id, foreign_id = project.id, a.id, b.id, foreign.id
        db.commit()

    op_path = f"/support/projects/{pid}"
    acct_path = f"/account/projects/{pid}"
    op_token = csrf(staff, op_path)
    client_token = csrf(customer, acct_path)

    def update(path, duration="2", before=None, who=staff, token=op_token):
        data = {"duration_days": duration, "csrf_token": token}
        if before:
            data["predecessor"] = before
        return who.post(f"{op_path}/tasks/{path}/schedule", data=data, follow_redirects=False)

    assert update(a_id, token="").status_code == 403
    assert update(a_id, who=customer, token=client_token).status_code == 403
    assert update(a_id, before=foreign_id).status_code == 422
    assert update(a_id, duration="0").status_code == 422
    assert update(a_id).status_code == 303
    assert update(b_id, duration="1", before=a_id).status_code == 303
    assert update(a_id, before=b_id).status_code == 422
    result = staff.get(op_path)
    assert result.status_code == 200
    assert "22.12.2026" in result.text and "Нулевой резерв" in result.text
    assert "После:" in result.text and "Design" in result.text
    assert "Уточнить длительность" not in customer.get(acct_path).text
    assert outsider.get(acct_path).status_code == 404

    def freeze(version):
        return staff.post(f"{op_path}/schedule/baseline", data={
            "expected_version": version, "csrf_token": csrf(staff, op_path),
        }, follow_redirects=False)

    assert freeze(0).status_code == 303
    assert freeze(0).status_code == 303  # replay does not write another version
    assert update(a_id, duration="3", token=csrf(staff, op_path)).status_code == 303
    rebound = staff.get(op_path)
    assert "Базовый план v1" in rebound.text
    assert "+1 кал. дн. к базовому плану" in rebound.text
    assert "22.12.2026" in rebound.text and "23.12.2026" in rebound.text
    assert freeze(1).status_code == 303
    assert "Базовый план v2" in staff.get(op_path).text

    def status(task_id, value):
        return staff.post(f"{op_path}/tasks/{task_id}/status",
                          data={"status": value, "csrf_token": csrf(staff, op_path)}, follow_redirects=False)

    assert status(b_id, "in_progress").status_code == 409
    assert status(a_id, "in_progress").status_code == 303
    assert "Укажите оставшиеся рабочие дни" in staff.get(op_path).text
    assert status(a_id, "completed").status_code == 303
    assert status(b_id, "in_progress").status_code == 303
    assert status(a_id, "in_progress").status_code == 409

    with session_factory()() as db:
        uid = db.scalar(select(Customer.id).where(Customer.username == "plansowner"))
        db.execute(insert(ClientProjectTimeEntry), [
            {"id": str(uuid4()), "task_id": a_id, "actor_id": uid, "minutes": 1, "note": "Synthetic"}
            for _ in range(5001)
        ])
        db.commit()
        assert task_context(db, pid)["work_actual_minutes"] == 5001
