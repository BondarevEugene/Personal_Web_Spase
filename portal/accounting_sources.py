"""Read-only operational figures alongside the separate accounting book."""
from datetime import UTC, datetime, time

from sqlalchemy import case, func, select

from portal.accounting_register import KYIV, AccountingOperation
from portal.models import (
    ClientProject,
    ClientProjectTask,
    ClientProjectTimeEntry,
    Invoice,
    PaymentRecord,
)
from portal.project_budget import ProjectTimeValuation
from portal.project_finance import ProjectFinanceEntry, ProjectFinancePlan


def utc_boundary(day):
    return datetime.combine(day, time.min, KYIV).astimezone(UTC).replace(tzinfo=None)


def verified_payment():
    return (PaymentRecord.status == "confirmed", PaymentRecord.verified_at.is_not(None),
            PaymentRecord.amount_minor > 0)


def source_context(db, start, end, page):
    past, future = utc_boundary(start), utc_boundary(end)
    invoice_by_currency = db.execute(
        select(Invoice.currency, func.count(), func.sum(Invoice.amount_minor),
               func.sum(case((Invoice.status == "pending", Invoice.amount_minor), else_=0)))
        .where(Invoice.created_at >= past, Invoice.created_at < future,
               Invoice.status.in_(("pending", "paid", "expired", "refunded")))
        .group_by(Invoice.currency).order_by(Invoice.currency),
    ).all()
    confirmed = db.execute(
        select(PaymentRecord.currency, func.count(), func.sum(PaymentRecord.amount_minor))
        .where(*verified_payment(), PaymentRecord.verified_at >= past, PaymentRecord.verified_at < future)
        .group_by(PaymentRecord.currency).order_by(PaymentRecord.currency),
    ).all()
    ops = AccountingOperation
    pending = db.execute(
        select(PaymentRecord.id, PaymentRecord.invoice_id, PaymentRecord.provider, PaymentRecord.currency,
               PaymentRecord.amount_minor, PaymentRecord.verified_at)
        .outerjoin(ops, (ops.source == "portal_payment") & (ops.source_ref == PaymentRecord.id))
        .where(*verified_payment(), PaymentRecord.verified_at >= past, PaymentRecord.verified_at < future,
               ops.id.is_(None))
        .order_by(PaymentRecord.verified_at.desc(), PaymentRecord.id)
        .offset((page - 1) * 25).limit(26),
    ).all()
    ledger = (
        select(
            ProjectFinanceEntry.project_id,
            func.sum(case((ProjectFinanceEntry.kind == "revenue", ProjectFinanceEntry.amount_minor), else_=0))
            .label("income"),
            func.sum(case((ProjectFinanceEntry.kind != "revenue", ProjectFinanceEntry.amount_minor), else_=0))
            .label("cost"),
        )
        .where(ProjectFinanceEntry.occurred_on >= start, ProjectFinanceEntry.occurred_on < end)
        .group_by(ProjectFinanceEntry.project_id).subquery()
    )
    hours = (
        select(ClientProjectTask.project_id, func.sum(ClientProjectTimeEntry.minutes).label("minutes"),
               func.sum(ProjectTimeValuation.minutes).label("valued"),
               func.sum(ProjectTimeValuation.amount_minor).label("value"))
        .select_from(ClientProjectTimeEntry)
        .join(ClientProjectTask, ClientProjectTask.id == ClientProjectTimeEntry.task_id)
        .outerjoin(ProjectTimeValuation, ProjectTimeValuation.entry_id == ClientProjectTimeEntry.id)
        .where(ClientProjectTimeEntry.created_at >= past, ClientProjectTimeEntry.created_at < future)
        .group_by(ClientProjectTask.project_id).subquery()
    )
    projects = db.execute(
        select(ClientProject.id, ClientProject.title, ProjectFinancePlan.currency, ProjectFinancePlan.revenue_minor,
               ProjectFinancePlan.cost_minor, ledger.c.income, ledger.c.cost, hours.c.minutes,
               hours.c.valued, hours.c.value)
        .outerjoin(ProjectFinancePlan, ProjectFinancePlan.project_id == ClientProject.id)
        .outerjoin(ledger, ledger.c.project_id == ClientProject.id)
        .outerjoin(hours, hours.c.project_id == ClientProject.id)
        .where((ProjectFinancePlan.project_id.is_not(None)) | (hours.c.project_id.is_not(None)))
        .order_by(ClientProject.updated_at.desc(), ClientProject.id)
        .offset((page - 1) * 25).limit(26),
    ).all()
    return {"invoices": invoice_by_currency, "confirmed": confirmed, "pending": pending[:25], "projects": projects[:25],
                "source_more": len(projects) > 25 or len(pending) > 25}
