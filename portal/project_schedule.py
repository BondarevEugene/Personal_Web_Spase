"""Operator project forecast. Working-day duration is not labor effort."""
from __future__ import annotations

import json
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import select

from portal.models import (
    ClientProjectBaseline,
    ClientProjectTaskLink,
    ClientProjectTaskTiming,
)

_DAY = timedelta(days=1)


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


@dataclass
class ForecastRow:
    start: date | None = None
    finish: date | None = None
    issue: str = ""
    critical: bool = False
    slack: int | None = None


@dataclass(frozen=True)
class Forecast:
    rows: dict[str, ForecastRow]
    finish: date | None
    incomplete: int
    baseline: date | None


def _workday(day: date) -> date:
    return day if day.weekday() < 5 else day + timedelta(days=7 - day.weekday())


def _shift(day: date, steps: int) -> date:
    """Return a working date, offset by complete working days from a working date."""
    weeks, rest = divmod(day.weekday() + steps, 5)
    return day + timedelta(days=weeks * 7 + rest - day.weekday())


def _days(start: date, finish: date) -> int:
    if finish < start:
        return 0
    weeks, rest = divmod((finish - start).days + 1, 7)
    return weeks * 5 + sum((start.weekday() + i) % 7 < 5 for i in range(rest))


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
    tasks: list[ForecastTask], links: dict[str, set[str]], today: date,
) -> Forecast:
    """Finish-to-start, Mon–Fri, no resource leveling or inferred completion dates."""
    by_id = {task.id: task for task in tasks}
    if len(by_id) != len(tasks):
        raise ValueError("Дублирование задачи в плане")
    order, successors = dependency_order(by_id, links)
    rows = {}
    durations = {}
    for ident in order:
        task = by_id[ident]
        if task.state == "completed":
            rows[ident] = ForecastRow(task.actual_start, task.actual_finish)
            continue
        before = links.get(ident, set())
        if any(by_id[p].state != "completed" and not rows[p].finish for p in before):
            rows[ident] = ForecastRow(issue="Нет прогноза по предшественнику")
            continue
        duration = task.remaining if task.state == "in_progress" else task.duration
        if not duration and task.state != "in_progress" and task.plan_start and task.plan_finish:
            duration = _days(task.plan_start, task.plan_finish)
        if not duration:
            label = "Укажите оставшиеся рабочие дни" if task.state == "in_progress" else "Укажите длительность"
            rows[ident] = ForecastRow(issue=label)
            continue
        start_gate = max(today, task.plan_start or today)
        prior_finishes = [rows[p].finish for p in before if rows[p].finish]
        try:
            start = _workday(max([start_gate, *(f + _DAY for f in prior_finishes)]))
            finish = _shift(start, duration - 1)
        except OverflowError:
            rows[ident] = ForecastRow(issue="Срок вне поддерживаемого календаря")
            continue
        durations[ident] = duration
        rows[ident] = ForecastRow(start, finish)

    incomplete = sum(bool(row.issue) for row in rows.values())
    known_finishes = [row.finish for row in rows.values() if row.finish]
    finish = max(known_finishes, default=None)
    baseline = max((t.plan_finish for t in tasks if t.plan_finish), default=None)
    if finish and not incomplete and durations:
        latest_start = {}
        for ident in reversed(order):
            if ident not in durations:
                continue
            bounds = [_shift(latest_start[s], -1) for s in successors[ident] if s in latest_start]
            latest_finish = min(bounds, default=finish)
            latest_start[ident] = _shift(latest_finish, 1 - durations[ident])
            row = rows[ident]
            row.slack = _days(row.start, latest_start[ident]) - 1
            row.critical = row.slack == 0
    return Forecast(rows, finish, incomplete, baseline)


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
    inputs = []
    for task in tasks:
        item = timing.get(task.id)
        inputs.append(ForecastTask(
            task.id, task.status, task.start_on.date() if task.start_on else None,
            task.due_on.date() if task.due_on else None,
            item.duration_days if item else None, item.remaining_days if item else None,
            item.actual_start if item else None, item.actual_finish if item else None,
        ))
    try:
        forecast = calculate_forecast(inputs, links, today)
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
    delta = (forecast.finish - target).days if forecast.finish and target and not forecast.incomplete else None
    return {
        "schedule": forecast, "schedule_timing": timing, "schedule_links": links,
        "schedule_bars": rows, "schedule_origin": origin, "schedule_end": end,
        "schedule_target": target, "schedule_delta": delta, "schedule_baselines": baselines,
        "schedule_baseline": baseline,
        "schedule_baseline_delta": (forecast.finish - baseline.finish).days
        if baseline and forecast.finish and not forecast.incomplete else None,
    }
