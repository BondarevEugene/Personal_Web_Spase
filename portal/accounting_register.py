"""Private, append-only finance register. Source dashboards are not postings."""
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    and_,
    case,
    func,
    select,
)
from sqlalchemy.orm import Mapped, mapped_column

from portal.db import Base
from portal.models import utcnow, uuid

CURRENCIES = ("UAH", "USD", "EUR", "XTR")
KINDS = {
    "sale": "Продажа / доход", "refund": "Возврат клиенту", "expense": "Расход",
    "fee": "Комиссия", "payout": "Выплата от провайдера",
    "transfer": "Внутренний перевод", "tax_paid": "Уплата налога",
}
TAX_KINDS = ("sale", "refund")
TAX_STATES = {
    "pending": "На сверке", "include": "Отмечено для налогового учёта",
    "exclude": "Не включать", "separate": "Не относится к налоговому доходу",
}
KYIV = ZoneInfo("Europe/Kyiv")


def local_today() -> date:
    return datetime.now(KYIV).date()


def month_end(first: date) -> date:
    return (first.replace(day=28) + timedelta(days=4)).replace(day=1)


def money(value: int, currency: str) -> str:
    if currency == "XTR":
        return f"{int(value):,}".replace(",", "\u202f")
    return f"{Decimal(int(value)).scaleb(-2):,.2f}".replace(",", "\u202f").replace(".", ",")


class AccountingBook(Base):
    """A taxpayer/legal entity, distinct from a customer organization."""
    __tablename__ = "portal_accounting_books"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid)
    name: Mapped[str] = mapped_column(String(160), unique=True)
    creator_id: Mapped[str] = mapped_column(ForeignKey("portal_customers.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow)


class AccountingOperation(Base):
    __tablename__ = "portal_accounting_operations"
    __table_args__ = (
        Index("ix_acc_operations_period", "book_id", "occurred_on", "id"),
        UniqueConstraint("source", "source_ref", name="uq_acc_source_ref"),
        UniqueConstraint("book_id", "request_id", name="uq_acc_book_request"),
        UniqueConstraint("reverses_id", name="uq_acc_reversal"),
        CheckConstraint("currency IN ('UAH','USD','EUR','XTR')", name="ck_acc_currency"),
        CheckConstraint(
            "kind IN ('sale','refund','expense','fee','payout','transfer','tax_paid')", name="ck_acc_kind",
        ),
        CheckConstraint(
            "(amount_minor > 0 AND reverses_id IS NULL) OR (amount_minor < 0 AND reverses_id IS NOT NULL)",
            name="ck_acc_operation_sign",
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid)
    book_id: Mapped[str] = mapped_column(ForeignKey("portal_accounting_books.id"))
    actor_id: Mapped[str] = mapped_column(ForeignKey("portal_customers.id"))
    request_id: Mapped[str] = mapped_column(String(36))
    occurred_on: Mapped[date] = mapped_column(Date())
    tax_period: Mapped[date | None] = mapped_column(Date())
    currency: Mapped[str] = mapped_column(String(3))
    amount_minor: Mapped[int] = mapped_column(BigInteger())
    kind: Mapped[str] = mapped_column(String(16))
    direction: Mapped[str] = mapped_column(String(80))
    document: Mapped[str] = mapped_column(String(160))
    memo: Mapped[str] = mapped_column(String(240))
    source: Mapped[str] = mapped_column(String(30))
    source_ref: Mapped[str | None] = mapped_column(String(180))
    related_id: Mapped[str | None] = mapped_column(ForeignKey("portal_accounting_operations.id"))
    reverses_id: Mapped[str | None] = mapped_column(ForeignKey("portal_accounting_operations.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow)


class AccountingTaxDecision(Base):
    __tablename__ = "portal_accounting_tax_decisions"
    __table_args__ = (CheckConstraint("decision IN ('include','exclude')", name="ck_acc_tax_decision"),)
    operation_id: Mapped[str] = mapped_column(ForeignKey("portal_accounting_operations.id"), primary_key=True)
    actor_id: Mapped[str] = mapped_column(ForeignKey("portal_customers.id"))
    decision: Mapped[str] = mapped_column(String(10))
    reason: Mapped[str] = mapped_column(String(240))
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow)


class AccountingMonthClose(Base):
    __tablename__ = "portal_accounting_month_closes"
    book_id: Mapped[str] = mapped_column(ForeignKey("portal_accounting_books.id"), primary_key=True)
    month: Mapped[date] = mapped_column(Date(), primary_key=True)
    actor_id: Mapped[str] = mapped_column(ForeignKey("portal_customers.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow)


def entries_for(book_id: str, start: date, end: date):
    return and_(AccountingOperation.book_id == book_id,
                AccountingOperation.occurred_on >= start, AccountingOperation.occurred_on < end)


def effective_decision():
    op = AccountingOperation
    review = AccountingTaxDecision
    return case(
        ((op.currency == "XTR") | op.kind.not_in(TAX_KINDS), "separate"),
        else_=func.coalesce(review.decision, "pending"),
    )


def operation_rows(book_id: str, start: date, end: date):
    op = AccountingOperation
    review = AccountingTaxDecision
    return (select(op, effective_decision().label("tax_state"), review.reason)
            .outerjoin(review, review.operation_id == func.coalesce(op.reverses_id, op.id))
            .where(entries_for(book_id, start, end))
            .order_by(op.occurred_on.desc(), op.created_at.desc(), op.id))


def aggregate(db, book_id: str, start: date, end: date):
    op = AccountingOperation
    review = AccountingTaxDecision
    rows = db.execute(
        select(op.currency, op.kind, effective_decision(), func.sum(op.amount_minor))
        .outerjoin(review, review.operation_id == func.coalesce(op.reverses_id, op.id))
        .where(entries_for(book_id, start, end))
        .group_by(op.currency, op.kind, effective_decision()),
    )
    totals = {}
    for cur, kind, state, amount in rows:
        row = totals.setdefault(cur, dict.fromkeys((*KINDS, "tax_sales", "tax_refunds", "pending_sales", "pending_refunds"), 0))
        row[kind] += int(amount)
        if state == "include":
            row["tax_sales" if kind == "sale" else "tax_refunds"] += int(amount)
        if state == "pending":
            row["pending_sales" if kind == "sale" else "pending_refunds"] += int(amount)
    for row in totals.values():
        row["result"] = row["sale"] - row["refund"] - row["expense"] - row["fee"]
    return totals


def tax_paid_for(db, book_id: str, month: date):
    """Attribute paid tax to its selected period independently of the cash date."""
    op = AccountingOperation
    return db.execute(select(op.currency, func.sum(op.amount_minor))
                      .where(op.book_id == book_id, op.tax_period == month, op.kind == "tax_paid")
                      .group_by(op.currency).order_by(op.currency)).all()


def directions(db, book_id: str, start: date, end: date):
    op = AccountingOperation
    return db.execute(select(op.direction, op.currency,
                             func.sum(case((op.kind == "sale", op.amount_minor), else_=0)),
                             func.sum(case((op.kind == "refund", op.amount_minor), else_=0)),
                             func.sum(case((op.kind.in_(("expense", "fee")), op.amount_minor), else_=0)))
                      .where(entries_for(book_id, start, end), op.kind.in_(("sale", "refund", "expense", "fee")))
                      .group_by(op.direction, op.currency).order_by(op.direction, op.currency)).all()
