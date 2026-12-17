"""Presentation only: do not recalculate or combine financial report figures."""
from __future__ import annotations

import re
from dataclasses import dataclass

from portal.bot_finance import PERIOD_OPTIONS, Period, Report, Table

CALENDAR = "Календарная сводка"
METRICS = ["Показатель", "Значение", "Единица"]
STATEMENT = (
    ("Выручка", "Выручка", "main"),
    ("Расходы всего", "Расходы всего", "main"),
    ("AI-расходы", "AI-сервисы", "detail"),
    ("Ручные расходы", "Прочие расходы, внесённые вручную", "detail"),
    ("Финансовый результат", "Финансовый результат", "total"),
)
SECTIONS = (
    ("income", "Выручка и рентабельность", (
        "Календарная выручка по продуктам", "Финансовый результат за выбранный год",
        "Помесячный финансовый результат", "Рентабельность продуктов", "Итог за всё время",
        "Финансы по годам",
    )),
    ("expenses", "Расшифровка расходов", ("Журнал расходов за выбранный период", "Ручные расходы по категориям")),
    ("tax", "Расчёт и уплата налогов", ("Налоговая сводка по месяцам",)),
    ("budget", "Бюджет и безубыточность", ("Бюджет: план и факт", "Регулярные статьи", "Точка безубыточности")),
    ("technical", "AI и технические данные", (
        "Сводка и AI-расходы за 30 дней", "Баланс OpenAI", "Списания OpenAI за 30 дней",
        "Типы списаний OpenAI", "Проекты OpenAI", "Ledger", "Ledger: внутренний баланс",
        "Ledger: операции за всё время",
    )),
)
GROUP_FOR_TITLE = {title: group for group, _, titles in SECTIONS for title in titles}
NUMBER = re.compile(r"-?[0-9]{1,32}(?:\.[0-9]{1,12})?")
UNITS = {"UAH": "грн", "USD": "USD", "EUR": "EUR", "Stars": "Stars", "%": "%", "шт.": "шт."}


@dataclass(frozen=True)
class Statement:
    lines: tuple[tuple[str, str, str], ...]
    note: str
    stars: str | None
    other_expenses: tuple[tuple[str, str], ...]
    ai_source: str | None


@dataclass(frozen=True)
class Display:
    statement: Statement | None
    sections: tuple[tuple[str, str, tuple[Table, ...]], ...]


def period_label(period: Period) -> str:
    key = f"{period.kind}-{period.index}"
    names = dict(option for _, options in PERIOD_OPTIONS for option in options)
    return str(period.year) if period.kind == "year" else f"{names[key]} {period.year}"


def financial_number(value: str) -> str:
    if not NUMBER.fullmatch(value):
        return value
    neg = value.startswith("-")
    integral, dot, remainder = value.lstrip("-").partition(".")
    spaced = f"{int(integral):,}".replace(",", "\u202f")
    result = spaced + (f",{remainder}" if dot else "")
    return f"({result})" if neg else result


def metric_amount(value: str, unit: str) -> str:
    if not NUMBER.fullmatch(value):
        return value if value == "—" or not unit else f"{value} {unit}"
    return f"{financial_number(value)} {UNITS.get(unit, unit)}".strip()


def _statement(calendar: Table | None) -> Statement | None:
    if calendar is None or calendar.columns != METRICS:
        return None
    values = {(name, unit): value for name, value, unit in calendar.rows}
    # A missing total is not a zero and must not be inferred from other sections.
    if any(not NUMBER.fullmatch(values.get((name, "UAH"), "")) for name, _, kind in STATEMENT if kind != "detail"):
        return None
    lines = tuple(
        (label, financial_number(values[(name, "UAH")]), style)
        for name, label, style in STATEMENT if NUMBER.fullmatch(values.get((name, "UAH"), ""))
    )
    star_value = values.get(("Поступления Stars", "Stars"), "")
    return Statement(
        lines=lines, note=calendar.note,
        stars=financial_number(star_value) if NUMBER.fullmatch(star_value) else None,
        other_expenses=tuple(
            (unit, financial_number(values[("Ручные расходы", unit)]))
            for unit in ("USD", "EUR") if NUMBER.fullmatch(values.get(("Ручные расходы", unit), ""))
        ),
        ai_source=values.get(("Источник AI-расходов", "")),
    )


def presentation(report: Report) -> Display:
    calendar = next((table for table in report.tables if table.title == CALENDAR), None)
    statement = _statement(calendar)
    groups: dict[str, list[Table]] = {key: [] for key, _, _ in SECTIONS}
    groups["other"] = []
    for table in report.tables:
        if table is calendar and statement is not None:
            continue
        groups[GROUP_FOR_TITLE.get(table.title, "other")].append(table)
    sections = (*SECTIONS, ("other", "Дополнительные данные", ()))
    return Display(statement, tuple((key, label, tuple(groups[key])) for key, label, _ in sections if groups[key]))
