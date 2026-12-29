"""Management cash plan: operator-confirmed closing balances, not a bank ledger."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from portal.db import Base
from portal.models import utcnow, uuid
from portal.reporting_schema import Table

CURRENCIES = ("UAH", "USD", "EUR")
CATEGORIES = (
    "Поставщики",
    "Хостинг и API",
    "Зарплата / подрядчики",
    "Налоги",
    "Возврат",
    "Выплата провайдера",
    "Оплата клиента",
    "Прочее",
)


class CashAccount(Base):
    __tablename__ = "portal_cash_accounts"
    __table_args__ = (
        UniqueConstraint("book_id", "label", "currency", name="uq_cash_account"),
        CheckConstraint("currency IN ('UAH','USD','EUR')", name="ck_cash_currency"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid)
    book_id: Mapped[str] = mapped_column(ForeignKey("portal_accounting_books.id"))
    actor_id: Mapped[str] = mapped_column(ForeignKey("portal_customers.id"))
    label: Mapped[str] = mapped_column(String(80))
    currency: Mapped[str] = mapped_column(String(3))
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow)


class CashSnapshot(Base):
    __tablename__ = "portal_cash_snapshots"
    __table_args__ = (Index("ix_cash_snapshot", "account_id", "day", "created_at"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("portal_cash_accounts.id"))
    actor_id: Mapped[str] = mapped_column(ForeignKey("portal_customers.id"))
    day: Mapped[date] = mapped_column(Date())
    amount_minor: Mapped[int] = mapped_column(BigInteger())
    proof: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow)


class CashPlan(Base):
    __tablename__ = "portal_cash_plans"
    __table_args__ = (
        Index("ix_cash_plan_account", "account_id", "due"),
        UniqueConstraint("account_id", "reference", name="uq_cash_plan_reference"),
        UniqueConstraint("account_id", "actual_ref", name="uq_cash_actual_reference"),
        CheckConstraint("amount_minor > 0", name="ck_cash_plan_amount"),
        CheckConstraint("direction IN ('in','out')", name="ck_cash_plan_direction"),
        CheckConstraint(
            "state IN ('open','settled','cancelled')", name="ck_cash_plan_state"
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("portal_cash_accounts.id"))
    actor_id: Mapped[str] = mapped_column(ForeignKey("portal_customers.id"))
    direction: Mapped[str] = mapped_column(String(3))
    due: Mapped[date] = mapped_column(Date())
    amount_minor: Mapped[int] = mapped_column(BigInteger())
    category: Mapped[str] = mapped_column(String(40))
    label: Mapped[str] = mapped_column(String(120))
    reference: Mapped[str] = mapped_column(String(120))
    state: Mapped[str] = mapped_column(String(12), default="open")
    actual_day: Mapped[date | None] = mapped_column(Date())
    actual_minor: Mapped[int | None] = mapped_column(BigInteger())
    actual_ref: Mapped[str | None] = mapped_column(String(120))
    resolved_by: Mapped[str | None] = mapped_column(ForeignKey("portal_customers.id"))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime())
    resolution_note: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow)


@dataclass(frozen=True)
class Day:
    day: date
    incoming: int
    outgoing: int
    base: int | None
    stress: int | None


@dataclass(frozen=True)
class Forecast:
    snapshot: CashSnapshot | None
    observed: int | None
    days: tuple[Day, ...]
    overdue: tuple[CashPlan, ...]
    first_gap: date | None
    first_stress_gap: date | None
    minimum: int | None
    minimum_stress: int | None
    actual_since: int


def forecast(snapshot, plans, today, horizon):
    if horizon not in (30, 60, 90):
        raise ValueError("Недопустимый горизонт")
    # Snapshot is last confirmed end-of-day balance; only later confirmed
    # settlements affect it. Open overdue receipts are NOT assumed today.
    actual = sum(
        (p.actual_minor if p.direction == "in" else -p.actual_minor)
        for p in plans
        if snapshot and p.state == "settled" and snapshot.day < p.actual_day <= today
    )
    observed = snapshot.amount_minor + actual if snapshot else None
    base = stress = observed
    overdue = tuple(p for p in plans if p.state == "open" and p.due < today)
    receipts, expenses = defaultdict(int), defaultdict(int)
    for item in plans:
        if item.state != "open":
            continue
        if item.direction == "in" and item.due >= today:
            receipts[item.due] += item.amount_minor
        elif item.direction == "out":
            expenses[max(item.due, today)] += item.amount_minor
    rows = []
    for offset in range(horizon):
        day = today + timedelta(days=offset)
        incoming, outgoing = receipts[day], expenses[day]
        if base is not None:
            base += incoming - outgoing
            stress -= outgoing
        rows.append(Day(day, incoming, outgoing, base, stress))
    return Forecast(
        snapshot,
        observed,
        tuple(rows),
        overdue,
        today
        if observed is not None and observed < 0
        else next((r.day for r in rows if r.base is not None and r.base < 0), None),
        today
        if observed is not None and observed < 0
        else next((r.day for r in rows if r.stress is not None and r.stress < 0), None),
        min([observed, *(r.base for r in rows)]) if observed is not None else None,
        min([observed, *(r.stress for r in rows)]) if observed is not None else None,
        actual,
    )


def money(minor):
    return Decimal(minor).scaleb(-2) if minor is not None else None


def chart(result):
    if result.observed is None:
        return None
    base = [result.observed, *(r.base for r in result.days)]
    stress = [result.observed, *(r.stress for r in result.days)]
    low, high = min(0, *base, *stress), max(0, *base, *stress)
    scale = high - low or 1

    def y(value):
        return round(90 - 80 * (value - low) / scale, 3)

    def points(values):
        return " ".join(
            f"{round(2 + 96 * i / (len(values) - 1), 3)},{y(v)}"
            for i, v in enumerate(values)
        )

    return {
        "base": points(base),
        "stress": points(stress),
        "zero": y(0),
        "low": money(low),
        "high": money(high),
    }


def report_tables(account, result, plans):
    unit = account.currency
    return [
        Table(
            "finance",
            "Ликвидность: сценарий",
            account.label,
            "Один счёт. Ручные данные, не банковский API.",
            ("Показатель", "Значение", "Валюта"),
            (
                (
                    "Дата закрытия выписки",
                    str(result.snapshot.day) if result.snapshot else None,
                    unit,
                ),
                (
                    "Документ остатка",
                    result.snapshot.proof if result.snapshot else None,
                    unit,
                ),
                ("Расчётный текущий остаток", money(result.observed), unit),
                (
                    "Учтённые факты после выписки",
                    money(result.actual_since) if result.snapshot else None,
                    unit,
                ),
                (
                    "Обязательства в ближайшие 7 дней",
                    money(sum(d.outgoing for d in result.days[:7])),
                    unit,
                ),
                (
                    "Планируемые поступления в ближайшие 7 дней",
                    money(sum(d.incoming for d in result.days[:7])),
                    unit,
                ),
                ("Минимум по плану", money(result.minimum), unit),
                ("Минимум без будущих поступлений", money(result.minimum_stress), unit),
                (
                    "Первый разрыв по плану",
                    str(result.first_gap) if result.first_gap else None,
                    unit,
                ),
                (
                    "Первый разрыв без поступлений",
                    str(result.first_stress_gap) if result.first_stress_gap else None,
                    unit,
                ),
            ),
        ),
        Table(
            "finance",
            "Платёжный календарь",
            account.label,
            "Просроченный расход на сегодня; просроченный приход исключён. Остатки на конец дня, не гарантия.",
            (
                "Дата",
                "Ожидаемые поступления",
                "Обязательства",
                "План",
                "Без будущих поступлений",
                "Валюта",
            ),
            tuple(
                (
                    str(r.day),
                    money(r.incoming),
                    money(r.outgoing),
                    money(r.base),
                    money(r.stress),
                    unit,
                )
                for r in result.days
            ),
        ),
        Table(
            "finance",
            "Реестр планов и исполнений",
            account.label,
            "Ручные планы, подтверждения и отмены; не проводки.",
            (
                "Срок",
                "Тип",
                "Категория",
                "Название",
                "Документ",
                "План",
                "Статус",
                "Факт дата",
                "Факт сумма",
                "Отклонение факт − план",
                "Документ факта",
                "Причина",
                "Валюта",
            ),
            tuple(
                (
                    str(p.due),
                    p.direction,
                    p.category,
                    p.label,
                    p.reference,
                    money(p.amount_minor),
                    p.state,
                    str(p.actual_day) if p.actual_day else None,
                    money(p.actual_minor),
                    money(p.actual_minor - p.amount_minor)
                    if p.actual_minor is not None
                    else None,
                    p.actual_ref,
                    p.resolution_note,
                    unit,
                )
                for p in plans
            ),
        ),
    ]
