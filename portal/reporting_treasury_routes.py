"""Treasury plan writes are separate from the accounting ledger and from banks."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from urllib.parse import urlencode

from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from portal.accounting_admin import as_date, finish, key, need_book, text_field
from portal.accounting_register import AccountingBook, local_today
from portal.db import lead_intake_configured, session_factory
from portal.models import utcnow, uuid
from portal.reporting_bank import signed_minor
from portal.reporting_bank_routes import HEADERS, access
from portal.reporting_exports import csv_bytes, display, xlsx_bytes
from portal.reporting_treasury import (
    CATEGORIES,
    CURRENCIES,
    CashAccount,
    CashPlan,
    CashSnapshot,
    chart,
    forecast,
    money,
    report_tables,
)
from portal.routes import form_page
from portal.security import verify_csrf

PATH = "/admin/reports/treasury"
router = APIRouter(include_in_schema=False)


@dataclass(frozen=True)
class Window:
    first: date
    last: date
    now: datetime

    @property
    def label(self):
        return f"Прогноз {self.first:%d.%m.%Y} – {self.last:%d.%m.%Y} · Киев"


def cash_value(raw, positive=False):
    try:
        result = signed_minor(raw)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    if positive and result <= 0:
        raise HTTPException(422, "Сумма должна быть положительной")
    return result


def get_account(db, aid, lock=False):
    result = db.get(CashAccount, key(aid), with_for_update=lock)
    if not result:
        raise HTTPException(404, "Счёт не найден")
    return result


def write_access(request, db, csrf):
    user = access(request, db)
    verify_csrf(request, csrf)
    if not lead_intake_configured():
        raise HTTPException(503, "Хранилище не настроено для надёжного сохранения")
    return user


def back(aid):
    return RedirectResponse(
        PATH + "?" + urlencode({"account": aid}), status_code=303, headers=HEADERS
    )


def latest(db, aid):
    return db.scalar(
        select(CashSnapshot)
        .where(CashSnapshot.account_id == aid)
        .order_by(
            CashSnapshot.day.desc(),
            CashSnapshot.created_at.desc(),
            CashSnapshot.id.desc(),
        )
        .limit(1)
    )


@router.get(PATH, response_class=HTMLResponse)
def page(
    request: Request,
    account: str = Query("", max_length=36),
    horizon: int = 30,
    export: str = Query("", max_length=8),
):
    if horizon not in (30, 60, 90) or export not in ("", "csv", "xlsx"):
        raise HTTPException(422, "Неверный горизонт или формат")
    today = local_today()
    with session_factory()() as db:
        user = access(request, db, page=not export)
        books = db.scalars(select(AccountingBook).order_by(AccountingBook.name)).all()
        accounts = db.scalars(
            select(CashAccount).order_by(CashAccount.label, CashAccount.currency)
        ).all()
        selected = (
            get_account(db, account) if account else (accounts[0] if accounts else None)
        )
        result = None
        plans = []
        snapshots = []
        if selected:
            plans = db.scalars(
                select(CashPlan)
                .where(CashPlan.account_id == selected.id)
                .order_by(CashPlan.due, CashPlan.id)
                .limit(1501)
            ).all()
            if len(plans) > 1500:
                raise HTTPException(
                    409, "Превышен предел отчёта; требуется архивирование"
                )
            snapshots = db.scalars(
                select(CashSnapshot)
                .where(CashSnapshot.account_id == selected.id)
                .order_by(
                    CashSnapshot.day.desc(),
                    CashSnapshot.created_at.desc(),
                    CashSnapshot.id.desc(),
                )
                .limit(20)
            ).all()
            result = forecast(
                snapshots[0] if snapshots else None, plans, today, horizon
            )
        if export:
            if not selected:
                raise HTTPException(422, "Сначала выберите счёт")
            window = Window(
                today, today + timedelta(days=horizon - 1), datetime.now(UTC)
            )
            tables = report_tables(selected, result, plans)
            data = (
                xlsx_bytes(window, tables)
                if export == "xlsx"
                else csv_bytes(window, tables)
            )
            media = (
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                if export == "xlsx"
                else "text/csv; charset=utf-8"
            )
            return Response(
                data,
                media_type=media,
                headers={
                    **HEADERS,
                    "Content-Disposition": f'attachment; filename="OmniFactory-cash-{today}.{export}"',
                },
            )
        # A portfolio of separate balances: never total different books/currencies.
        overview = []
        for item in accounts[:50]:
            if selected and item.id == selected.id:
                other = result
            else:
                other_plans = db.scalars(
                    select(CashPlan).where(CashPlan.account_id == item.id).limit(1501)
                ).all()
                other = (
                    forecast(latest(db, item.id), other_plans, today, horizon)
                    if len(other_plans) <= 1500
                    else None
                )
            overview.append((item, other))
        response = form_page(
            request,
            "report_treasury.html",
            user=user,
            finance_enabled=True,
            path=PATH,
            books=books,
            accounts=accounts,
            overview=overview,
            selected=selected,
            result=result,
            snapshots=snapshots,
            plans=plans,
            categories=CATEGORIES,
            currencies=CURRENCIES,
            today=today,
            yesterday=today - timedelta(days=1),
            horizon=horizon,
            graph=chart(result) if result else None,
            due_week=sum(d.outgoing for d in result.days[:7]) if result else 0,
            incoming_week=sum(d.incoming for d in result.days[:7]) if result else 0,
            money=money,
            display=display,
            nonce=uuid,
            book_names={b.id: b.name for b in books},
        )
        response.headers.update(HEADERS)
        return response


@router.post(PATH + "/accounts")
def create_account(
    request: Request,
    book: str = Form(""),
    label: str = Form(""),
    currency: str = Form(""),
    csrf_token: str = Form(""),
):
    with session_factory()() as db:
        user = write_access(request, db, csrf_token)
        need_book(db, book, lock=True)
        if currency not in CURRENCIES:
            raise HTTPException(422, "Выберите банковскую валюту")
        value = text_field(label, 80, minimum=3)
        row = CashAccount(
            book_id=book, actor_id=user.id, label=value, currency=currency
        )
        db.add(row)
        finish(db, "Такой счёт уже существует")
        return back(row.id)


@router.post(PATH + "/{aid}/snapshot")
def record_snapshot(
    request: Request,
    aid: str,
    day: str = Form(""),
    amount: str = Form(""),
    proof: str = Form(""),
    confirmed: str = Form(""),
    request_id: str = Form(""),
    csrf_token: str = Form(""),
):
    with session_factory()() as db:
        user = write_access(request, db, csrf_token)
        account = get_account(db, aid, lock=True)
        value = as_date(day)
        old = latest(db, aid)
        if db.get(CashSnapshot, key(request_id)):
            raise HTTPException(409, "Этот снимок уже сохранён")
        if confirmed != "yes" or value >= local_today():
            raise HTTPException(422, "Подтвердите остаток на конец завершённого дня")
        if old and value < old.day:
            raise HTTPException(409, "Нельзя заменить более свежий остаток старым")
        db.add(
            CashSnapshot(
                id=key(request_id),
                account_id=account.id,
                actor_id=user.id,
                day=value,
                amount_minor=cash_value(amount),
                proof=text_field(proof, 120),
            )
        )
        finish(db, "Этот снимок уже сохранён")
    return back(aid)


@router.post(PATH + "/{aid}/plans")
def add_plan(
    request: Request,
    aid: str,
    due: str = Form(""),
    amount: str = Form(""),
    direction: str = Form(""),
    category: str = Form(""),
    label: str = Form(""),
    reference: str = Form(""),
    request_id: str = Form(""),
    csrf_token: str = Form(""),
):
    with session_factory()() as db:
        user = write_access(request, db, csrf_token)
        account = get_account(db, aid, lock=True)
        count = db.scalar(
            select(func.count()).select_from(CashPlan).where(CashPlan.account_id == aid)
        )
        if count >= 1500:
            raise HTTPException(
                409, "Достигнут предел 1500 записей по счёту; требуется архивирование"
            )
        if direction not in ("in", "out") or category not in CATEGORIES:
            raise HTTPException(422, "Выберите направление и категорию")
        db.add(
            CashPlan(
                id=key(request_id),
                account_id=account.id,
                actor_id=user.id,
                due=as_date(due, allow_future=True),
                amount_minor=cash_value(amount, True),
                direction=direction,
                category=category,
                label=text_field(label, 120),
                reference=text_field(reference, 120).casefold(),
                state="open",
            )
        )
        finish(db, "Этот план или номер документа уже существует")
    return back(aid)


@router.post(PATH + "/{aid}/plans/{pid}/resolve")
def resolve(
    request: Request,
    aid: str,
    pid: str,
    action: str = Form(""),
    day: str = Form(""),
    amount: str = Form(""),
    reference: str = Form(""),
    note: str = Form(""),
    confirmed: str = Form(""),
    csrf_token: str = Form(""),
):
    with session_factory()() as db:
        user = write_access(request, db, csrf_token)
        get_account(db, aid, lock=True)
        plan = db.get(CashPlan, key(pid))
        if not plan or plan.account_id != aid:
            raise HTTPException(404, "План не найден")
        if confirmed != "yes" or action not in ("settled", "cancelled"):
            raise HTTPException(422, "Подтвердите действие")
        values = {
            "state": action,
            "resolved_by": user.id,
            "resolved_at": utcnow(),
            "resolution_note": text_field(note, 120, minimum=1),
        }
        if action == "settled":
            values.update(
                actual_day=as_date(day),
                actual_minor=cash_value(amount, True),
                actual_ref=text_field(reference, 120).casefold(),
            )
        try:
            changed = db.execute(
                update(CashPlan)
                .where(
                    CashPlan.id == pid,
                    CashPlan.account_id == aid,
                    CashPlan.state == "open",
                )
                .values(**values)
            )
        except IntegrityError:
            db.rollback()
            raise HTTPException(
                409, "Документ фактической операции уже использован"
            ) from None
        if changed.rowcount != 1:
            raise HTTPException(409, "План уже закрыт")
        finish(db, "Документ фактической операции уже использован")
    return back(aid)
