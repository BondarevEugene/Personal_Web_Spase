"""Operator project forecast. Working-day duration is not labor effort."""
from __future__ import annotations

import json
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import pairwise

from sqlalchemy import select

from portal.models import (
    ClientProjectBaseline,
    ClientProjectCalendar,
    ClientProjectTaskLink,
    ClientProjectTaskTiming,
)
from portal.project_calendar import WorkingCalendar

_DAY = timedelta(days=1)
_DEFAULT_CALENDAR = WorkingCalendar()


@dataclass(frozen=True)
class ForecastTask:
    id: str
    state: str = "planned"
    plan_start: date | None = None
    plan_finish: date | None = None
    duration: int | None = None
    remaining: int | None = None
    actual_start: date | None = None
    actual_finish: date | None = None
    assignee: str | None = None


@dataclass
class ForecastRow:
    start: date | None = None
    finish: date | None = None
    issue: str = ""
    critical: bool = False
    slack: int | None = None
    resource_delay: int = 0


@dataclass(frozen=True)
class Forecast:
    rows: dict[str, ForecastRow]
    finish: date | None
    incomplete: int
    baseline: date | None
    unassigned: int = 0


def dependency_order(ids, links: dict[str, set[str]]) -> tuple[list[str], dict[str, set[str]]]:
    ids = set(ids)
    if set(links) - ids or any(predecessors - ids for predecessors in links.values()):
        raise ValueError("Связывать можно только задачи этого проекта")
    before = {task: set(links.get(task, ())) for task in ids}
    after = defaultdict(set)
    for task, predecessors in before.items():
        for predecessor in predecessors:
            after[predecessor].add(task)
    ready = deque(sorted(task for task in ids if not before[task]))
    order = []
    while ready:
        task = ready.popleft()
        order.append(task)
        for successor in sorted(after[task]):
            before[successor].discard(task)
            if not before[successor]:
                ready.append(successor)
    if len(order) != len(ids):
        raise ValueError("Зависимости образуют цикл")
    return order, after


def calculate_forecast(
    tasks: list[ForecastTask], links: dict[str, set[str]], today: date, *,
    calendar: WorkingCalendar | None = None, level: bool = False,
) -> Forecast:
    """Forecast a precedence DAG with optional exclusive assignee slots in one project."""
    calendar = calendar or _DEFAULT_CALENDAR
    by_id = {task.id: task for task in tasks}
    if len(by_id) != len(tasks):
        raise ValueError("Дублирование задачи в плане")
    order, successors = dependency_order(by_id, links)
    position = {task.id: i for i, task in enumerate(tasks)}
    rows = {}
    durations = {}
    slots = defaultdict(list)
    if level:
        # Schedule ready tasks by earliest date; reprioritize after each new reservation.
        remaining = {ident: len(links.get(ident, ())) for ident in order}
        ready = {ident for ident in order if remaining[ident] == 0}
    else:
        ready = set()

    def free_start(ident: str):
        task = by_id[ident]
        prior = [rows[p].finish for p in links.get(ident, ()) if rows[p].finish]
        dates = [today, task.plan_start or today, *(p + _DAY for p in prior)]
        return calendar.next_open(max(dates))

    def prio(ident: str):
        task = by_id[ident]
        if task.state == "completed":
            return (0, date.min, date.min, position[ident])
        try:
            earliest = free_start(ident)
        except OverflowError:
            earliest = date.max
        if task.state == "in_progress":
            return (1, task.actual_start or date.max, earliest, position[ident])
        return (2, earliest, date.min, position[ident])

    def execution_order():
        if not level:
            yield from order
            return
        while ready:
            task = min(ready, key=prio)
            ready.remove(task)
            yield task
            for successor in successors[task]:
                remaining[successor] -= 1
                if remaining[successor] == 0:
                    ready.add(successor)

    scheduled = []
    for ident in execution_order():
        task = by_id[ident]
        scheduled.append(ident)
        if task.state == "completed":
            rows[ident] = ForecastRow(task.actual_start, task.actual_finish)
            continue
        before = links.get(ident, set())
        if any(by_id[p].state != "completed" and not rows[p].finish for p in before):
            rows[ident] = ForecastRow(issue="Нет прогноза по предшественнику")
            continue
        duration = task.remaining if task.state == "in_progress" else task.duration
        if not duration and task.state != "in_progress" and task.plan_start and task.plan_finish:
            # Old date pairs encode an original Mon–Fri duration, not a moving estimate.
            duration = _DEFAULT_CALENDAR.count(task.plan_start, task.plan_finish)
        if not duration:
            label = "Укажите оставшиеся рабочие дни" if task.state == "in_progress" else "Укажите длительность"
            rows[ident] = ForecastRow(issue=label)
            continue
        try:
            initial = free_start(ident)
            start = initial
            if level and task.assignee:
                for reserved_start, reserved_end, _reserved_task in sorted(slots[task.assignee]):
                    if reserved_end < start:
                        continue
                    if calendar.shift(start, duration - 1) < reserved_start:
                        break
                    start = calendar.next_open(reserved_end + _DAY)
            finish = calendar.shift(start, duration - 1)
        except OverflowError:
            rows[ident] = ForecastRow(issue="Срок вне поддерживаемого календаря")
            continue
        durations[ident] = duration
        rows[ident] = ForecastRow(start, finish, resource_delay=calendar.count(initial, start) - 1)
        if level and task.assignee:
            slots[task.assignee].append((start, finish, ident))

    incomplete = sum(bool(row.issue) for row in rows.values())
    known_finishes = [row.finish for row in rows.values() if row.finish]
    finish = max(known_finishes, default=None)
    baseline = max((t.plan_finish for t in tasks if t.plan_finish), default=None)
    unassigned = sum(task.state != "completed" and not task.assignee for task in tasks)
    if finish and not incomplete and durations and not (level and unassigned):
        # Strict chronological order is topological once resource serialisation is included.
        forecast_successors = {ident: set(successors[ident]) for ident in scheduled}
        for reservations in slots.values():
            ids = [ident for _, _, ident in sorted(reservations)]
            for earlier, later in pairwise(ids):
                forecast_successors[earlier].add(later)
        latest_start = {}
        planned_finish = max(rows[ident].finish for ident in durations)
        for ident in sorted(durations, key=lambda key: rows[key].start, reverse=True):
            bounds = [calendar.shift(latest_start[s], -1)
                      for s in forecast_successors[ident] if s in latest_start]
            latest_finish = min(bounds, default=planned_finish)
            latest_start[ident] = calendar.shift(latest_finish, 1 - durations[ident])
            row = rows[ident]
            row.slack = calendar.count(row.start, latest_start[ident]) - 1
            row.critical = row.slack == 0
    return Forecast(rows, finish, incomplete, baseline, unassigned)


def schedule_inputs(db, tasks):
    ids = [task.id for task in tasks]
    if not ids:
        return {}, {}
    timing = {item.task_id: item for item in db.scalars(
        select(ClientProjectTaskTiming).where(ClientProjectTaskTiming.task_id.in_(ids))
    )}
    links = defaultdict(set)
    for item in db.scalars(select(ClientProjectTaskLink).where(ClientProjectTaskLink.task_id.in_(ids))):
        links[item.task_id].add(item.predecessor_id)
    return timing, dict(links)


def forecast_context(db, project_id: str, tasks, today: date, target: date | None = None):
    timing, links = schedule_inputs(db, tasks)
    setting = db.get(ClientProjectCalendar, project_id)
    calendar = WorkingCalendar(
        tuple(date.fromisoformat(x) for x in json.loads(setting.closed_json)) if setting else (),
        tuple(date.fromisoformat(x) for x in json.loads(setting.extra_json)) if setting else (),
    )
    level = setting is not None and setting.level_assignees
    inputs = []
    for task in tasks:
        item = timing.get(task.id)
        inputs.append(ForecastTask(
            task.id, task.status, task.start_on.date() if task.start_on else None,
            task.due_on.date() if task.due_on else None,
            item.duration_days if item else None, item.remaining_days if item else None,
            item.actual_start if item else None, item.actual_finish if item else None,
            task.assignee_id,
        ))
    try:
        forecast = calculate_forecast(inputs, links, today, calendar=calendar, level=level)
    except ValueError:
        return {"schedule_error": "План содержит повреждённые зависимости."}
    baselines = db.scalars(select(ClientProjectBaseline).where(
        ClientProjectBaseline.project_id == project_id,
    ).order_by(ClientProjectBaseline.version.desc()).limit(10)).all()
    baseline = baselines[0] if baselines else None
    fixed = json.loads(baseline.task_dates_json) if baseline else {}
    plan_dates = {
        item.id: tuple(date.fromisoformat(x) for x in fixed[item.id])
        if item.id in fixed else (None, None) if baseline else (item.plan_start, item.plan_finish)
        for item in inputs
    }
    edges = [day for dates in plan_dates.values() for day in dates if day]
    edges.extend(d for row in forecast.rows.values() for d in (row.start, row.finish) if d)
    origin, end = (min(edges), max(edges)) if edges else (today, today)
    span = max(1, (end - origin).days + 1)

    def bar(start, finish):
        if not start or not finish:
            return None
        return (round((start - origin).days * 100 / span, 3),
                round((finish - start).days * 100 / span + 100 / span, 3))

    rows = {}
    for item in inputs:
        row = forecast.rows[item.id]
        rows[item.id] = (bar(*plan_dates[item.id]), bar(row.start, row.finish))
    complete = not forecast.incomplete and not (level and forecast.unassigned)
    delta = (forecast.finish - target).days if forecast.finish and target and complete else None
    capacity_delta = None
    if level and complete and forecast.finish:
        concurrent = calculate_forecast(inputs, links, today, calendar=calendar)
        if concurrent.finish and not concurrent.incomplete:
            capacity_delta = (forecast.finish - concurrent.finish).days
    return {
        "schedule": forecast, "schedule_timing": timing, "schedule_links": links,
        "schedule_bars": rows, "schedule_origin": origin, "schedule_end": end,
        "schedule_target": target, "schedule_delta": delta, "schedule_baselines": baselines,
        "schedule_baseline": baseline, "schedule_level": level, "schedule_capacity_delta": capacity_delta,
        "schedule_closed": "\n".join(d.isoformat() for d in calendar.closed),
        "schedule_extra": "\n".join(d.isoformat() for d in calendar.extra),
        "schedule_baseline_delta": (forecast.finish - baseline.finish).days
        if baseline and forecast.finish and complete else None,
    }
