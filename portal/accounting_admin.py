"""Owner-only, reconciled ledger and source reports for OmniFactory."""
from __future__ import annotations

import csv
import io
import re
from datetime import date
from hashlib import sha256
from urllib.parse import urlencode

from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from sqlalchemy import exists, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased

from portal.accounting_register import (
    CURRENCIES,
    KINDS,
    TAX_KINDS,
    TAX_STATES,
    AccountingBook,
    AccountingMonthClose,
    AccountingOperation,
    AccountingTaxDecision,
    aggregate,
    directions,
    entries_for,
    local_today,
    money,
    month_end,
    operation_rows,
    tax_paid_for,
)
from portal.accounting_sources import source_context, verified_payment
from portal.bot_finance import (
    finance_operator_ids,
    period_from_form,
    read_reports,
    source_configuration,
)
from portal.bot_finance_view import presentation
from portal.db import session_factory
from portal.finance_center import excel_safe
from portal.marketing_campaigns import campaign_directions
from portal.models import Invoice, PaymentRecord, uuid
from portal.project_finance import parse_minor
from portal.routes import form_page
from portal.security import verify_csrf
from portal.support_admin import require_operator

PATH = "/admin/analytics"
router = APIRouter(prefix=PATH, tags=["Management and tax register"])
_SOURCE_NAMES = {"manual": "Ручная запись", "portal_payment": "Оплата из портала", "correction": "Сторно"}
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_MONTH = re.compile(r"\d{4}-\d{2}")
_UUID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")


def access(request, db):
    user = require_operator(request, db)
    if user.id.lower() not in finance_operator_ids():
        raise HTTPException(403, "Требуется доступ к финансам")
    return user


def key(value):
    if not _UUID.fullmatch(value):
        raise HTTPException(422, "Некорректный идентификатор")
    return value


def text_field(raw, limit, minimum=1):
    value = raw.strip()
    if not minimum <= len(value) <= limit or any(ord(char) < 32 for char in value):
        raise HTTPException(422, f"Проверьте длину поля: {minimum}–{limit} символов")
    return value


def as_date(raw, *, month=False, allow_future=False):
    pattern = _MONTH if month else _DATE
    if not pattern.fullmatch(raw):
        raise HTTPException(422, "Проверьте дату или месяц")
    try:
        value = date.fromisoformat(raw + "-01" if month else raw)
    except ValueError:
        raise HTTPException(422, "Некорректная дата") from None
    if not date(2000, 1, 1) <= value <= date(2100, 12, 31) or (not allow_future and value > local_today()):
        raise HTTPException(422, "Дата вне допустимого диапазона")
    return value


def need_book(db, book_id, *, lock=False):
    row = db.get(AccountingBook, key(book_id), with_for_update=lock)
    if row is None:
        raise HTTPException(404, "Книга не найдена")
    return row


def ensure_open(db, book, day):
    if db.get(AccountingMonthClose, (book.id, day.replace(day=1))):
        raise HTTPException(409, "Этот месяц закрыт. Данные не изменены.")


def finish(db, error):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, error) from None


def back(book, day, tab="register"):
    query = urlencode({"book": book, "month": day.isoformat()[:7], "tab": tab})
    return RedirectResponse(PATH + "?" + query, status_code=303)


def minor(raw, currency):
    if currency not in CURRENCIES:
        raise HTTPException(422, "Недопустимая валюта")
    if currency == "XTR":
        value = raw.strip()
        if not re.fullmatch(r"[1-9][0-9]{0,8}", value):
            raise HTTPException(422, "Stars указываются целым числом")
        return int(value)
    try:
        return parse_minor(raw)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("", response_class=HTMLResponse)
def index(request: Request, month: str = "", book: str = "",
          tab: str = "register", page: int = Query(1, ge=1, le=10000),
          bot: str = Query("", max_length=64)):
    if tab not in {"register", "sources", "bots"}:
        raise HTTPException(422)
    today = local_today()
    start = as_date(month, month=True, allow_future=True) if month else today.replace(day=1)
    end = month_end(start)
    with session_factory()() as db:
        operator = access(request, db)
        books = db.scalars(select(AccountingBook).order_by(AccountingBook.name)).all()
        current = need_book(db, book) if book else (books[0] if books else None)
        data = {"rows": [], "totals": {}, "choices": [], "closed": False, "reversed_ids": set(),
                "has_next": False, "allocated_tax": [], "direction_rows": [], "marketing_directions": []}
        if tab == "register" and current:
            rows = db.execute(operation_rows(current.id, start, end).offset((page - 1) * 50).limit(51)).all()
            identifiers = [row[0].id for row in rows[:50]]
            op = AccountingOperation
            data.update(rows=rows[:50], totals=aggregate(db, current.id, start, end),
                        marketing_directions=campaign_directions(db),
                        allocated_tax=tax_paid_for(db, current.id, start),
                        direction_rows=directions(db, current.id, start, end),
                        choices=db.scalars(select(op).where(op.book_id == current.id, op.kind == "sale",
                                                          op.reverses_id.is_(None))
                                           .order_by(op.occurred_on.desc(), op.id).limit(60)).all(),
                        reversed_ids=set(db.scalars(select(op.reverses_id).where(op.reverses_id.in_(identifiers)))),
                        closed=db.get(AccountingMonthClose, (current.id, start)) is not None,
                        has_next=len(rows) > 50)
        if tab == "sources":
            data.update(source_context(db, start, end, page))
    bot_options, result, error = (), None, False
    if tab == "bots":
        try:
            bot_options = source_configuration()
        except ValueError:
            error = True
        if bot:
            source = next((item for item in bot_options if item.bot_key == bot), None)
            if not source and not error:
                raise HTTPException(404, "Бот не подключён")
            if source:
                result = read_reports((source,), period_from_form(f"month-{start.month}", start.year))[0]
    return form_page(request, "accounting_admin.html", operator=operator, finance_enabled=True,
                     books=books, book=current, start=start, month=start.isoformat()[:7], tab=tab,
                     page=page, today=today, currencies=CURRENCIES, kinds=KINDS, tax_states=TAX_STATES,
                     tax_kinds=TAX_KINDS, money=money, nonce=uuid, bot_options=bot_options, bot=bot,
                     bot_result=result, bot_view=presentation(result.report) if result and result.report else None,
                     bot_error=error, source_names=_SOURCE_NAMES, **data)


@router.post("/books")
def add_book(request: Request, csrf_token: str = Form(""), name: str = Form("")):
    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        user = access(request, db)
        book = AccountingBook(name=text_field(name, 160, 3), creator_id=user.id)
        db.add(book)
        finish(db, "Книга с таким названием уже существует")
    return back(book.id, local_today())


@router.post("/{book_id}/entries")
def add_entry(
    request: Request, book_id: str, csrf_token: str = Form(""), request_id: str = Form(""),
    occurred: str = Form(""), kind: str = Form(""), currency: str = Form(""),
    amount: str = Form(""), direction: str = Form(""), document: str = Form(""), memo: str = Form(""),
    related: str = Form(""), reference: str = Form(""), tax_period: str = Form(""),
):
    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        user = access(request, db)
        book = need_book(db, book_id, lock=True)
        day = as_date(occurred)
        ensure_open(db, book, day)
        if kind not in KINDS or (currency == "XTR" and kind not in {"sale", "refund", "fee"}):
            raise HTTPException(422, "Недопустимый тип операции для этой валюты")
        op = AccountingOperation
        if related:
            original = db.get(op, key(related))
            if (not original or original.book_id != book.id or original.currency != currency
                    or original.kind != "sale" or original.reverses_id
                    or kind not in {"refund", "fee", "payout"}
                    or db.scalar(select(op.id).where(op.reverses_id == original.id))):
                raise HTTPException(422, "Выберите действующую продажу из этой книги и валюты")
        proof = text_field(document, 160)
        total = minor(amount, currency)
        attributed_month = as_date(tax_period, month=True) if tax_period else None
        if attributed_month and kind != "tax_paid":
            raise HTTPException(422, "Налоговый период указывается только для уплаты налога")
        ref = text_field(reference, 132, minimum=0).casefold()
        fingerprint = sha256(repr((day, kind, currency, total, proof.casefold())).encode()).hexdigest()
        db.add(op(book_id=book.id, actor_id=user.id, request_id=key(request_id), occurred_on=day,
                  kind=kind, currency=currency, amount_minor=total, tax_period=attributed_month,
                  direction=text_field(direction, 80), document=proof,
                  memo=text_field(memo, 240, minimum=0), source="manual",
                  source_ref=f"{book.id}:ref:{ref}" if ref else f"{book.id}:hash:{fingerprint}", related_id=related or None))
        finish(db, "Запись или её номер источника уже есть в книге")
    return back(book_id, day)


@router.post("/{book_id}/import-payment")
def import_payment(
    request: Request, book_id: str, csrf_token: str = Form(""), payment_id: str = Form(""),
    occurred: str = Form(""), document: str = Form(""), period: str = Form(""),
):
    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        user = access(request, db)
        book = need_book(db, book_id, lock=True)
        day = as_date(occurred)
        selected_period = as_date(period, month=True, allow_future=True) if period else day
        ensure_open(db, book, day)
        payment = db.scalar(select(PaymentRecord).join(
            Invoice, (Invoice.id == PaymentRecord.invoice_id) & (Invoice.org_id == PaymentRecord.org_id),
        ).where(PaymentRecord.id == key(payment_id), *verified_payment()))
        if not payment or payment.currency not in ("UAH", "USD", "EUR"):
            raise HTTPException(422, "Подтверждённая оплата не найдена или валюта не поддерживается")
        db.add(AccountingOperation(
            book_id=book.id, actor_id=user.id, request_id=uuid(), occurred_on=day, currency=payment.currency,
            amount_minor=payment.amount_minor, kind="sale", direction="Портал OmniFactory",
            document=text_field(document, 160), memo=f"Счёт №{payment.invoice_id[:8]}",
            source="portal_payment", source_ref=payment.id,
        ))
        finish(db, "Эта оплата уже внесена в реестр")
    return back(book_id, selected_period, "sources")


@router.post("/{book_id}/{operation_id}/tax")
def tax_review(
    request: Request, book_id: str, operation_id: str, csrf_token: str = Form(""),
    decision: str = Form(""), reason: str = Form(""),
):
    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        user = access(request, db)
        book = need_book(db, book_id, lock=True)
        op = AccountingOperation
        entry = db.get(op, key(operation_id))
        if not entry or entry.book_id != book.id:
            raise HTTPException(404)
        ensure_open(db, book, entry.occurred_on)
        if (decision not in {"include", "exclude"} or entry.kind not in TAX_KINDS or entry.currency == "XTR"
                or entry.reverses_id or db.scalar(select(op.id).where(op.reverses_id == entry.id))):
            raise HTTPException(422, "Операция не подходит для налоговой отметки")
        db.add(AccountingTaxDecision(operation_id=entry.id, actor_id=user.id, decision=decision,
                                    reason=text_field(reason, 240, 3)))
        finish(db, "Решение уже внесено. Для исправления оформите сторно и новую запись.")
    return back(book_id, entry.occurred_on)


@router.post("/{book_id}/{operation_id}/reverse")
def reverse_entry(
    request: Request, book_id: str, operation_id: str,
    csrf_token: str = Form(""), reason: str = Form(""),
):
    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        user = access(request, db)
        book = need_book(db, book_id, lock=True)
        op = AccountingOperation
        entry = db.get(op, key(operation_id))
        if not entry or entry.book_id != book.id or entry.reverses_id:
            raise HTTPException(404)
        ensure_open(db, book, entry.occurred_on)
        connected = aliased(op)
        correction = aliased(op)
        active = db.scalar(select(connected.id).where(
            connected.related_id == entry.id, connected.reverses_id.is_(None),
            ~exists(select(correction.id).where(correction.reverses_id == connected.id)),
        ).limit(1))
        if active:
            raise HTTPException(409, "Сначала исправьте связанные операции")
        db.add(op(book_id=book.id, actor_id=user.id, request_id=uuid(), occurred_on=entry.occurred_on,
                  kind=entry.kind, currency=entry.currency, amount_minor=-entry.amount_minor, tax_period=entry.tax_period,
                  direction=entry.direction, document=entry.document, memo=text_field(reason, 240, 3),
                  source="correction", reverses_id=entry.id))
        finish(db, "Сторно уже внесено")
    return back(book_id, entry.occurred_on)


@router.post("/{book_id}/close")
def close_month(request: Request, book_id: str, csrf_token: str = Form(""),
                period: str = Form(""), confirm: str = Form("")):
    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        user = access(request, db)
        book = need_book(db, book_id, lock=True)
        start = as_date(period, month=True)
        end = month_end(start)
        if confirm != "yes" or end > local_today():
            raise HTTPException(422, "Закрыть можно только прошедший месяц после подтверждения")
        ensure_open(db, book, start)
        op = AccountingOperation
        correction = aliased(op)
        pending = db.scalar(select(op.id).where(
            entries_for(book.id, start, end), op.kind.in_(TAX_KINDS), op.currency != "XTR",
            op.reverses_id.is_(None), ~exists(select(correction.id).where(correction.reverses_id == op.id)),
            ~exists(select(AccountingTaxDecision.operation_id).where(AccountingTaxDecision.operation_id == op.id)),
        ).limit(1))
        if pending:
            raise HTTPException(409, "Сначала завершите сверку доходов и возвратов")
        db.add(AccountingMonthClose(book_id=book.id, month=start, actor_id=user.id))
        finish(db, "Месяц уже закрыт")
    return back(book_id, start)


@router.get("/{book_id}/export.csv")
def export(request: Request, book_id: str, month: str):
    start = as_date(month, month=True, allow_future=True)
    end = month_end(start)
    with session_factory()() as db:
        access(request, db)
        book = need_book(db, book_id)
        name = book.name

    def lines():
        output = io.StringIO()
        writer = csv.writer(output, lineterminator="\r\n")

        def row(values):
            output.seek(0)
            output.truncate()
            writer.writerow([excel_safe(x) if isinstance(x, str) else x for x in values])
            return output.getvalue()

        yield "\ufeff"
        yield row(("book", "operation_id", "date", "payment_tax_period", "kind", "currency", "amount_minor_or_stars", "direction",
                   "document", "memo", "source", "source_ref", "related_id", "reverses_id", "tax_review",
                   "review_reason", "operator_id", "recorded_at_utc"))
        with session_factory()() as db:
            for entry, state, reason in db.execute(operation_rows(book_id, start, end)
                                                     .execution_options(yield_per=250)):
                yield row((name, entry.id, entry.occurred_on.isoformat(),
                           entry.tax_period.isoformat()[:7] if entry.tax_period else "", entry.kind, entry.currency,
                           entry.amount_minor, entry.direction, entry.document, entry.memo, entry.source,
                           entry.source_ref or "", entry.related_id or "", entry.reverses_id or "", state,
                           reason or "", entry.actor_id, entry.created_at.isoformat() + "Z"))

    return StreamingResponse(lines(), media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="omnifactory-register-{month}.csv"',
        "Cache-Control": "no-store", "X-Robots-Tag": "noindex", "Vary": "Cookie",
    })
