"""A report is a bounded read-only view, not a new source of accounting truth."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

KYIV = ZoneInfo("Europe/Kyiv")
Cell = str | int | Decimal | None
SECTIONS = {
    "summary": "Сводная отчётность", "finance": "Финансовая отчётность",
    "accounting": "Бухгалтерская отчётность", "management": "Управленческая отчётность",
    "technical": "Техническая отчётность",
}


@dataclass(frozen=True)
class Period:
    first: date
    last: date
    now: datetime

    def __post_init__(self):
        if self.now.tzinfo is None:
            raise ValueError("Timezone required")
        if (self.first < date(2000, 1, 1) or self.last < self.first
                or self.last > self.now.astimezone(KYIV).date()
                or (self.last - self.first).days >= 366):
            raise ValueError("Выберите не более 366 дней до сегодняшней даты")

    @property
    def end_day(self):
        return self.last + timedelta(days=1)

    @property
    def start_utc(self):
        return datetime.combine(self.first, time.min, KYIV).astimezone(UTC).replace(tzinfo=None)

    @property
    def end_utc(self):
        return min(datetime.combine(self.end_day, time.min, KYIV).astimezone(UTC),
                   self.now.astimezone(UTC)).replace(tzinfo=None)

    @property
    def days(self):
        return (self.end_day - self.first).days

    @property
    def label(self):
        return f"{self.first:%d.%m.%Y} – {self.last:%d.%m.%Y} · Киев"


@dataclass(frozen=True)
class Table:
    section: str
    title: str
    source: str
    basis: str
    columns: tuple[str, ...]
    rows: tuple[tuple[Cell, ...], ...]

    def __post_init__(self):
        if self.section not in SECTIONS or not self.columns or any(len(row) != len(self.columns) for row in self.rows):
            raise ValueError("Invalid report table")
        if len(self.columns) > 16 or len(self.rows) > 1500:
            raise ValueError("Report table exceeds bounded output")


def parse_period(first: str, last: str, now=None):
    now = now or datetime.now(UTC)
    today = now.astimezone(KYIV).date()
    if not first and not last:
        return Period(today.replace(day=1), today, now)
    if len(first) != 10 or len(last) != 10:
        raise ValueError("Укажите обе даты")
    start, end = date.fromisoformat(first), date.fromisoformat(last)
    if start.isoformat() != first or end.isoformat() != last:
        raise ValueError("Некорректная дата")
    return Period(start, end, now)


def amount(minor: int, currency: str):
    """A typed numeric spreadsheet cell in major units (XTR is integer)."""
    return int(minor) if currency == "XTR" else Decimal(int(minor)).scaleb(-2)
