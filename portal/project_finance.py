"""Private, operator-entered management figures for a single project."""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    String,
    UniqueConstraint,
    func,
    select,
)
from sqlalchemy.orm import Mapped, mapped_column

from portal.client_projects import operator_project, project_key
from portal.db import Base, session_factory
from portal.models import Customer, utcnow, uuid
from portal.project_budget import ProjectDirectBudget, ProjectLaborRate, budget_context
from portal.routes import form_page
from portal.security import secure_request, verify_csrf
from portal.support_admin import operator_ids, require_operator

router = APIRouter(prefix="/support/projects", tags=["Private project management accounting"])
CURRENCIES = ("UAH", "USD", "EUR")
KINDS = {"revenue": "Доход", "direct_cost": "Прямые расходы", "labor": "Расходы на работу"}
CLOSED = frozenset(("accepted", "cancelled"))
_MAX_MINOR = 99_999_999_999
_MONEY = re.compile(r"[0-9]{1,9}(?:[.,][0-9]{1,2})?")
_KYIV = ZoneInfo("Europe/Kyiv")


class ProjectFinancePlan(Base):
    __tablename__ = "portal_project_finance_plans"
    __table_args__ = (
        CheckConstraint("currency IN ('UAH','USD','EUR')", name="ck_project_finance_currency"),
        CheckConstraint("revenue_minor >= 0 AND cost_minor >= 0", name="ck_project_finance_plan_nonnegative"),
    )

    project_id: Mapped[str] = mapped_column(ForeignKey("portal_client_projects.id"), primary_key=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    revenue_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cost_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    updated_by_id: Mapped[str] = mapped_column(ForeignKey("portal_customers.id"), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow, nullable=False)


class ProjectFinanceEntry(Base):
    __tablename__ = "portal_project_finance_entries"
    __table_args__ = (
        UniqueConstraint("project_id", "request_id", name="uq_project_finance_request"),
        UniqueConstraint("reversal_of_id", name="uq_project_finance_single_reversal"),
        CheckConstraint("kind IN ('revenue','direct_cost','labor')", name="ck_project_finance_kind"),
        CheckConstraint(
            "(amount_minor > 0 AND reversal_of_id IS NULL) OR (amount_minor < 0 AND reversal_of_id IS NOT NULL)",
            name="ck_project_finance_entry_sign",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("portal_project_finance_plans.project_id"), index=True)
    request_id: Mapped[str] = mapped_column(String(36), nullable=False)
    actor_id: Mapped[str] = mapped_column(ForeignKey("portal_customers.id"), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    occurred_on: Mapped[date] = mapped_column(Date(), nullable=False)
    note: Mapped[str] = mapped_column(String(240), nullable=False)
    reversal_of_id: Mapped[str | None] = mapped_column(ForeignKey("portal_project_finance_entries.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow, nullable=False)


def parse_minor(raw: str, *, allow_zero: bool = False) -> int:
    """Two decimal places, no floating point or implicit rounding."""
    value = raw.strip()
    if not _MONEY.fullmatch(value):
        raise ValueError("Укажите сумму с точностью до двух знаков после запятой")
    minor = int(Decimal(value.replace(",", ".")) * 100)
    if minor > _MAX_MINOR or (minor == 0 and not allow_zero):
        raise ValueError("Сумма должна быть больше нуля")
    return minor


def display_minor(value: int) -> str:
    return format(Decimal(value).scaleb(-2), ",.2f").replace(",", "\u202f").replace(".", ",")


def _today() -> date:
    return datetime.now(_KYIV).date()


def _entry_date(raw: str) -> date:
    try:
        value = date.fromisoformat(raw)
    except ValueError:
        raise HTTPException(422, "Укажите дату операции") from None
    if value.isoformat() != raw or not date(2000, 1, 1) <= value <= _today():
        raise HTTPException(422, "Дата операции должна быть между 01.01.2000 и сегодняшним днём")
    return value


def _note(note: str) -> str:
    clean = note.strip()
    if not 3 <= len(clean) <= 240 or any(ord(c) < 32 for c in clean):
        raise HTTPException(422, "Укажите назначение операции (3–240 символов без переносов)")
    return clean


def _amount(raw: str, *, allow_zero: bool = False) -> int:
    try:
        return parse_minor(raw, allow_zero=allow_zero)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def project_finance_summary(db, project_id: str) -> dict[str, int]:
    """All recorded actuals, including corrections; never mixes projects/currencies."""
    groups = dict(db.execute(
        select(ProjectFinanceEntry.kind, func.sum(ProjectFinanceEntry.amount_minor))
        .where(ProjectFinanceEntry.project_id == project_id)
        .group_by(ProjectFinanceEntry.kind)
    ).all())
    revenue = int(groups.get("revenue", 0))
    direct_cost = int(groups.get("direct_cost", 0))
    labor = int(groups.get("labor", 0))
    return {
        "revenue": revenue, "direct_cost": direct_cost, "labor": labor,
        "cost": direct_cost + labor, "margin": revenue - direct_cost - labor,
    }


def _redirect(project_id: str) -> RedirectResponse:
    return RedirectResponse(f"/support/projects/{project_id}/finance", status_code=303)


def _lock_project(db, raw: str):
    project = operator_project(db, raw)
    db.refresh(project, with_for_update=True)
    return project


def _require_plan(db, project_id: str) -> ProjectFinancePlan:
    plan = db.get(ProjectFinancePlan, project_id)
    if plan is None:
        raise HTTPException(409, "Сначала сохраните валюту и план проекта")
    return plan


@router.get("/{id}/finance", response_class=HTMLResponse)
def project_accounting(request: Request, id: str, page: int = 1):
    secure_request(request)
    if not 1 <= page <= 100000:
        raise HTTPException(422, "Недопустимый номер страницы")
    with session_factory()() as db:
        actor = require_operator(request, db)
        project = operator_project(db, id)
        plan = db.get(ProjectFinancePlan, project.id)
        actual = project_finance_summary(db, project.id) if plan else None
        rows = db.scalars(
            select(ProjectFinanceEntry)
            .where(ProjectFinanceEntry.project_id == project.id)
            .order_by(ProjectFinanceEntry.occurred_on.desc(), ProjectFinanceEntry.created_at.desc(),
                      ProjectFinanceEntry.id.desc())
            .offset((page - 1) * 50)
            .limit(51)
        ).all() if plan else []
        row_ids = [row.id for row in rows[:50] if row.reversal_of_id is None]
        reversed_ids = set(db.scalars(
            select(ProjectFinanceEntry.reversal_of_id)
            .where(ProjectFinanceEntry.project_id == project.id, ProjectFinanceEntry.reversal_of_id.in_(row_ids))
        )) if row_ids else set()
        actor_ids = {row.actor_id for row in rows[:50]}
        actor_names = dict(db.execute(select(Customer.id, Customer.display_name)
                                      .where(Customer.id.in_(actor_ids))).all()) if actor_ids else {}
        budget = budget_context(db, project.id, plan.cost_minor, plan.revenue_minor) if plan else None
        rate_people = db.scalars(select(Customer).where(
            Customer.id.in_(operator_ids()), Customer.is_active.is_(True),
        ).order_by(Customer.display_name, Customer.id)).all() if budget else []
        response = form_page(
            request, "project_finance_operator.html", user=actor, project=project,
            plan=plan, actual=actual, records=rows[:50], reversed_ids=reversed_ids, actor_names=actor_names,
            kinds=KINDS, currencies=CURRENCIES, editable=project.status not in CLOSED,
            display_minor=display_minor, date_today=_today().isoformat(), request_id=uuid(),
            page=page, has_next=len(rows) > 50, budget=budget, rate_people=rate_people,
        )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex"
    return response


@router.post("/{id}/finance/plan")
def save_project_plan(
    request: Request, id: str, csrf_token: str = Form(""), currency: str = Form(""),
    revenue: str = Form(""), cost: str = Form(""),
):
    secure_request(request)
    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        actor = require_operator(request, db)
        project = _lock_project(db, id)
        if project.status in CLOSED:
            raise HTTPException(409, "План закрытого проекта нельзя изменять")
        if currency not in CURRENCIES:
            raise HTTPException(422, "Выберите UAH, USD или EUR")
        revenue_minor = _amount(revenue, allow_zero=True)
        cost_minor = _amount(cost, allow_zero=True)
        plan = db.get(ProjectFinancePlan, project.id)
        if plan is not None and plan.currency != currency:
            raise HTTPException(409, "Валюта зафиксирована первым сохранением плана")
        if plan is None:
            plan = ProjectFinancePlan(project_id=project.id, currency=currency)
            db.add(plan)
        plan.revenue_minor = revenue_minor
        plan.cost_minor = cost_minor
        plan.updated_by_id = actor.id
        plan.updated_at = utcnow()
        db.commit()
        return _redirect(project.id)


@router.post("/{id}/finance/budget/direct")
def update_direct_budget(request: Request, id: str, csrf_token: str = Form(""), amount: str = Form("")):
    secure_request(request)
    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        actor = require_operator(request, db)
        project = _lock_project(db, id)
        _require_plan(db, project.id)
        if project.status in CLOSED:
            raise HTTPException(409, "Проект закрыт")
        value = _amount(amount, allow_zero=True)
        item = db.get(ProjectDirectBudget, project.id)
        if item is None:
            item = ProjectDirectBudget(project_id=project.id)
            db.add(item)
        item.direct_minor = value
        item.updated_by_id = actor.id
        item.updated_at = utcnow()
        db.commit()
        return RedirectResponse(f"/support/projects/{project.id}/finance#labor-budget", status_code=303)


@router.post("/{id}/finance/budget/rate")
def update_budget_rate(
    request: Request, id: str, csrf_token: str = Form(""),
    person_id: str = Form("", max_length=36), amount: str = Form(""),
):
    secure_request(request)
    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        actor = require_operator(request, db)
        project = _lock_project(db, id)
        _require_plan(db, project.id)
        if project.status in CLOSED:
            raise HTTPException(409, "Проект закрыт")
        person = project_key(person_id)
        member = db.get(Customer, person)
        if person.lower() not in operator_ids() or member is None or not member.is_active:
            raise HTTPException(422, "Выберите действующего оператора")
        value = _amount(amount, allow_zero=True)
        item = db.get(ProjectLaborRate, (project.id, person))
        if item is None:
            item = ProjectLaborRate(project_id=project.id, actor_id=person)
            db.add(item)
        item.hourly_minor = value
        item.updated_by_id = actor.id
        item.updated_at = utcnow()
        db.commit()
        return RedirectResponse(f"/support/projects/{project.id}/finance#labor-budget", status_code=303)


@router.post("/{id}/finance/entries")
def add_project_entry(
    request: Request, id: str, csrf_token: str = Form(""), request_id: str = Form(""),
    kind: str = Form(""), amount: str = Form(""), occurred_on: str = Form(""), note: str = Form(""),
):
    secure_request(request)
    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        actor = require_operator(request, db)
        project = _lock_project(db, id)
        _require_plan(db, project.id)
        if kind not in KINDS:
            raise HTTPException(422, "Выберите вид операции")
        key = project_key(request_id)
        values = {"actor_id": actor.id, "kind": kind, "amount_minor": _amount(amount),
                  "occurred_on": _entry_date(occurred_on), "note": _note(note)}
        previous = db.scalar(select(ProjectFinanceEntry).where(
            ProjectFinanceEntry.project_id == project.id, ProjectFinanceEntry.request_id == key,
        ))
        if previous is not None:
            if previous.reversal_of_id is not None or any(getattr(previous, k) != v for k, v in values.items()):
                raise HTTPException(409, "Запрос уже использован для другой операции. Обновите страницу.")
            return _redirect(project.id)
        db.add(ProjectFinanceEntry(project_id=project.id, request_id=key, **values))
        db.commit()
        return _redirect(project.id)


@router.post("/{id}/finance/entries/{entry_id}/reverse")
def reverse_project_entry(
    request: Request, id: str, entry_id: str, csrf_token: str = Form(""), reason: str = Form(""),
):
    secure_request(request)
    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        actor = require_operator(request, db)
        project = _lock_project(db, id)
        _require_plan(db, project.id)
        original = db.get(ProjectFinanceEntry, project_key(entry_id))
        if original is None or original.project_id != project.id:
            raise HTTPException(404, "Операция не найдена")
        if original.reversal_of_id is not None:
            raise HTTPException(409, "Нельзя отменить корректирующую запись")
        if db.scalar(select(ProjectFinanceEntry.id).where(ProjectFinanceEntry.reversal_of_id == original.id)):
            return _redirect(project.id)
        # An input correction offsets the original amount on the same accounting day.
        db.add(ProjectFinanceEntry(
            project_id=project.id, request_id=uuid(), actor_id=actor.id, kind=original.kind,
            amount_minor=-original.amount_minor, occurred_on=original.occurred_on,
            note=_note(reason), reversal_of_id=original.id,
        ))
        db.commit()
        return _redirect(project.id)
