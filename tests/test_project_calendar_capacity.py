"""Working calendar exceptions, resource leveling, and operator-only controls."""

from datetime import date, timedelta

import pytest
from sqlalchemy import select
from test_creative_content_studio import csrf, db_ready, operator, registered  # noqa: F401

from portal import client_projects
from portal.db import session_factory
from portal.models import ClientProject, ClientProjectTask, Customer
from portal.project_calendar import WorkingCalendar, parse_exceptions
from portal.project_schedule import ForecastTask, calculate_forecast

FRI = date(2026, 12, 18)
SAT = date(2026, 12, 19)
MON = date(2026, 12, 21)
TUE = date(2026, 12, 22)
WED = date(2026, 12, 23)
THU = date(2026, 12, 24)


def test_calendar_bidirectional_workday_arithmetic():
    calendar = WorkingCalendar(closed=(MON, THU), extra=(SAT,))
    assert calendar.shift(FRI, 1) == SAT
    assert calendar.shift(SAT, 1) == TUE
    assert calendar.shift(WED, -2) == SAT
    assert calendar.count(FRI, WED) == 4
    assert calendar.next_open(MON) == TUE
    for anchor in (FRI, SAT, TUE):
        for count in range(-60, 61):
            step = 1 if count >= 0 else -1
            expected = anchor
            for _ in range(abs(count)):
                expected += timedelta(days=step)
                while not calendar.is_open(expected):
                    expected += timedelta(days=step)
            assert calendar.shift(anchor, count) == expected


def test_configuration_rejects_contradictory_or_invalid_dates():
    assert parse_exceptions("2026-12-19; 2026-12-19\n2026-12-21") == (SAT, MON)
    for value in ["26-12-19", "2026-W51-6", "2026-02-29", "1300-01-01", " ".join(["2026-12-19"] * 181)]:
        with pytest.raises(ValueError):
            parse_exceptions(value)
    with pytest.raises(ValueError):
        WorkingCalendar(closed=(MON,), extra=(MON,))


def test_combined_resource_and_dependency_plan_does_not_overwrite_original():
    calendar = WorkingCalendar(closed=(MON,), extra=(SAT,))
    tasks = [
        ForecastTask("design", duration=2, plan_finish=MON, assignee="alice"),
        ForecastTask("build", duration=2, plan_finish=WED, assignee="alice"),
        ForecastTask("content", duration=3, assignee="bob"),
        ForecastTask("launch", duration=1, assignee="bob"),
    ]
    links = {"launch": {"content", "build"}}
    plain = calculate_forecast(tasks, links, FRI, calendar=calendar)
    level = calculate_forecast(tasks, links, FRI, calendar=calendar, level=True)
    assert plain.finish == WED and level.finish == THU
    assert level.baseline == plain.baseline == WED
    assert level.rows["design"].finish == SAT
    assert level.rows["build"].start == TUE
    assert level.rows["content"].finish == TUE
    assert level.rows["build"].resource_delay == 2
    assert level.rows["design"].critical and not level.rows["content"].critical


def test_calendar_exception_moves_legacy_dates_instead_of_shrinking_estimate():
    task = ForecastTask("pair", plan_start=MON, plan_finish=TUE)
    result = calculate_forecast([task], {}, FRI, calendar=WorkingCalendar(closed=(MON,)))
    assert result.rows["pair"].start == TUE
    assert result.rows["pair"].finish == WED
    assert result.baseline == TUE


def test_resources_can_backfill_and_unassigned_tasks_disable_resource_criticality():
    tasks = [
        ForecastTask("active", state="in_progress", remaining=2, plan_start=WED, assignee="same"),
        ForecastTask("now", duration=2, assignee="same"),
        ForecastTask("unassigned", duration=1),
    ]
    result = calculate_forecast(tasks, {}, FRI, level=True)
    assert result.rows["now"].start == FRI and result.rows["now"].finish == MON
    assert result.rows["active"].start == WED
    assert result.unassigned == 1 and not any(row.critical for row in result.rows.values())


def test_operator_can_save_calendar_and_assign_task_but_client_cannot(db_ready, monkeypatch):  # noqa: F811
    staff, client = operator(monkeypatch), registered("calendarbuyer")
    monkeypatch.setattr(client_projects, "_project_today", lambda: FRI)
    with session_factory()() as db:
        customer = db.scalar(select(Customer).where(Customer.username == "calendarbuyer"))
        executor = db.scalars(select(Customer).where(Customer.id.in_(client_projects.operator_ids()))).one()
        project = ClientProject(org_id=customer.org_id, created_by_id=customer.id, title="Calendar and leveling",
                                brief="Synthetic operator scheduling fixture")
        db.add(project)
        db.flush()
        a = ClientProjectTask(project_id=project.id, title="Analysis", assignee_id=executor.id)
        b = ClientProjectTask(project_id=project.id, title="Delivery")
        db.add_all([a, b])
        db.flush()
        pid, aid, bid, eid, cid = project.id, a.id, b.id, executor.id, customer.id
        db.commit()
    op = f"/support/projects/{pid}"
    acct = f"/account/projects/{pid}"
    route = op + "/schedule/calendar"
    calendar = {"closed": MON.isoformat(), "extra": SAT.isoformat(), "level": "true"}
    assert client.post(route, data={**calendar, "csrf_token": csrf(client, acct)}).status_code == 403
    assert staff.post(route, data={**calendar, "csrf_token": ""}).status_code == 403
    assert staff.post(route, data={
        **calendar, "extra": MON.isoformat(), "csrf_token": csrf(staff, op),
    }).status_code == 422
    assert staff.post(route, data={
        **calendar, "csrf_token": csrf(staff, op),
    }, follow_redirects=False).status_code == 303

    def schedule(task, assignee):
        return staff.post(op + "/tasks/" + task + "/schedule", data={
            "assignee_id": assignee, "duration_days": "2", "csrf_token": csrf(staff, op),
        }, follow_redirects=False)

    assert schedule(aid, eid).status_code == 303
    assert schedule(bid, cid).status_code == 422
    assert schedule(bid, eid).status_code == 303
    view = staff.get(op).text
    assert "23.12.2026" in view and "Ожидание исполнителя: 2 раб. дн." in view
    assert "Влияние загрузки на общий срок: +4 кал. дн." in view
    assert "Календарь и загрузка исполнителей" not in client.get(acct).text
    assert schedule(bid, "unassigned").status_code == 303
    assert staff.post(op + "/schedule/baseline", data={
        "expected_version": 0, "csrf_token": csrf(staff, op),
    }).status_code == 409
    assert "Без исполнителя: 1" in staff.get(op).text
