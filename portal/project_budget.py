"""Private project estimate and immutable booked labor valuations."""
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    func,
    select,
)
from sqlalchemy.orm import Mapped, mapped_column

from portal.db import Base
from portal.models import ClientProjectTask, ClientProjectTimeEntry, utcnow


class ProjectLaborRate(Base):
    __tablename__ = "portal_project_labor_rates"
    __table_args__ = (CheckConstraint("hourly_minor >= 0", name="ck_project_labor_rate"),)

    project_id: Mapped[str] = mapped_column(ForeignKey("portal_project_finance_plans.project_id"), primary_key=True)
    actor_id: Mapped[str] = mapped_column(ForeignKey("portal_customers.id"), primary_key=True)
    hourly_minor: Mapped[int] = mapped_column(BigInteger)
    updated_by_id: Mapped[str] = mapped_column(ForeignKey("portal_customers.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow)


class ProjectDirectBudget(Base):
    __tablename__ = "portal_project_direct_budgets"
    __table_args__ = (CheckConstraint("direct_minor >= 0", name="ck_project_direct_budget"),)

    project_id: Mapped[str] = mapped_column(ForeignKey("portal_project_finance_plans.project_id"), primary_key=True)
    direct_minor: Mapped[int] = mapped_column(BigInteger)
    updated_by_id: Mapped[str] = mapped_column(ForeignKey("portal_customers.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow)


class ProjectTimeValuation(Base):
    __tablename__ = "portal_project_time_valuations"
    __table_args__ = (CheckConstraint(
        "hourly_minor >= 0 AND amount_minor >= 0 AND minutes > 0", name="ck_project_time_valuation",
    ),)

    entry_id: Mapped[str] = mapped_column(ForeignKey("portal_client_project_time_entries.id"), primary_key=True)
    hourly_minor: Mapped[int] = mapped_column(BigInteger)
    amount_minor: Mapped[int] = mapped_column(BigInteger)
    minutes: Mapped[int] = mapped_column(Integer)


def labor_value(minutes: int, hourly_minor: int) -> int:
    """Per-valuation rounding to the nearest minor unit, half up, no floats."""
    return (minutes * hourly_minor + 30) // 60


def snapshot_logged_work(db, project_id: str, entry: ClientProjectTimeEntry) -> None:
    """No rate means unpriced, not zero; new snapshots never revalue past entries."""
    rate = db.get(ProjectLaborRate, (project_id, entry.actor_id))
    if rate is None:
        return
    db.flush()
    db.add(ProjectTimeValuation(
        entry_id=entry.id, hourly_minor=rate.hourly_minor, minutes=entry.minutes,
        amount_minor=labor_value(entry.minutes, rate.hourly_minor),
    ))


def budget_context(db, project_id: str, cost_limit: int, planned_revenue: int):
    rates = {r.actor_id: r.hourly_minor for r in db.scalars(
        select(ProjectLaborRate).where(ProjectLaborRate.project_id == project_id)
    )}
    direct = db.get(ProjectDirectBudget, project_id)
    tasks = db.scalars(select(ClientProjectTask).where(
        ClientProjectTask.project_id == project_id,
    ).order_by(ClientProjectTask.created_at, ClientProjectTask.id)).all()
    rows = []
    labor = 0
    incomplete = 0
    for task in tasks:
        rate = rates.get(task.assignee_id)
        issue = "Нет оценки часов" if not task.estimate_minutes else (
            "Нет исполнителя" if not task.assignee_id else "Нет ставки" if rate is None else ""
        )
        if issue:
            incomplete += 1
            rows.append((task, None, issue))
        else:
            amount = labor_value(task.estimate_minutes, rate)
            rows.append((task, amount, ""))
            labor += amount
    planned_cost = labor + direct.direct_minor if direct is not None and tasks and not incomplete else None

    actual = db.execute(select(
        func.coalesce(func.sum(ClientProjectTimeEntry.minutes), 0),
        func.coalesce(func.sum(ProjectTimeValuation.minutes), 0),
        func.coalesce(func.sum(ProjectTimeValuation.amount_minor), 0),
    ).select_from(ClientProjectTimeEntry)
        .join(ClientProjectTask, ClientProjectTask.id == ClientProjectTimeEntry.task_id)
        .outerjoin(ProjectTimeValuation, ProjectTimeValuation.entry_id == ClientProjectTimeEntry.id)
        .where(ClientProjectTask.project_id == project_id)).one()

    return {
        "rates": rates, "direct": direct.direct_minor if direct is not None else None,
        "rows": rows, "known_labor": labor, "missing": incomplete,
        "cost": planned_cost, "limit": cost_limit,
        "variance": planned_cost - cost_limit if planned_cost is not None else None,
        "margin": planned_revenue - planned_cost if planned_cost is not None else None,
        "time_minutes": actual[0], "valued_minutes": actual[1], "time_value": actual[2],
    }
