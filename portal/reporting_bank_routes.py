"""Finance-only statement workbench. All imported data is request-local."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from portal.accounting_register import AccountingBook
from portal.bot_finance import finance_operator_ids
from portal.db import session_factory
from portal.reporting_bank import (
    CURRENCIES,
    HEADER,
    MAX_BYTES,
    STATES,
    compare,
    ledger,
    result_tables,
    signed_minor,
    statement,
)
from portal.reporting_exports import csv_bytes, display, xlsx_bytes
from portal.reporting_schema import parse_period
from portal.routes import form_page
from portal.security import verify_csrf
from portal.support_admin import require_operator, require_operator_page

PATH = "/admin/reports/bank-reconciliation"
router = APIRouter(include_in_schema=False)
HEADERS = {"Cache-Control": "private, no-store", "X-Robots-Tag": "noindex", "Vary": "Cookie",
           "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}


def access(request, db, *, page=False):
    user = require_operator_page(request, db) if page else require_operator(request, db)
    if user.id.lower() not in finance_operator_ids():
        raise HTTPException(403, "Требуется финансовая роль", headers=HEADERS)
    return user


def authorize(request):
    with session_factory()() as db:
        return access(request, db).id


def render(request, operator, books, params, **context):
    page = form_page(request, "report_bank.html", user=operator, finance_enabled=True,
                     books=books, params=params, currencies=CURRENCIES, display=display,
                     path=PATH, states=STATES, **context)
    page.headers.update(HEADERS)
    return page


@router.get(PATH, response_class=HTMLResponse)
def page(request: Request):
    with session_factory()() as db:
        operator = access(request, db, page=True)
        books = db.scalars(select(AccountingBook).order_by(AccountingBook.name)).all()
    period = parse_period("", "")
    return render(request, operator, books, {
        "first": period.first.isoformat(), "last": period.last.isoformat(), "currency": "UAH",
        "book": books[0].id if books else "", "opening": "", "closing": "",
    }, today=period.last.isoformat(), tables=[], error=None)


@router.get(PATH + "/template.csv")
def template(request: Request):
    authorize(request)
    return Response((";".join(HEADER) + "\r\n").encode("utf-8-sig"), media_type="text/csv; charset=utf-8",
                    headers={**HEADERS, "Content-Disposition": 'attachment; filename="statement-template.csv"'})


def evaluation(request, user_id, params, raw, export):
    with session_factory()() as db:
        operator = access(request, db)
        if operator.id != user_id:
            raise HTTPException(403, "Доступ изменился", headers=HEADERS)
        books = db.scalars(select(AccountingBook).order_by(AccountingBook.name)).all()
        book = next((b for b in books if b.id == params["book"]), None)
        today = parse_period("", "").last.isoformat()
        try:
            if not book:
                raise ValueError("Выберите учётную книгу.")
            if not params["first"] or not params["last"]:
                raise ValueError("Укажите обе даты выписки.")
            period = parse_period(params["first"], params["last"])
            currency = params["currency"]
            opening, closing = signed_minor(params["opening"]), signed_minor(params["closing"])
            lines = statement(raw, period, currency)
            if export not in {"preview", "xlsx", "csv"}:
                raise ValueError("Неизвестный формат.")
            findings, unmatched = compare(lines, ledger(db, book.id, currency, period))
            tables, delta, counts, daily = result_tables(period, currency, book.name, opening, closing,
                                                         findings, unmatched)
        except (ValueError, OverflowError) as exc:
            response = render(request, operator, books, params, today=today, tables=[], error=str(exc))
            response.status_code = 422
            return response
    if export != "preview":
        data = xlsx_bytes(period, tables) if export == "xlsx" else csv_bytes(period, tables)
        media = ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                 if export == "xlsx" else "text/csv; charset=utf-8")
        return Response(data, media_type=media, headers={
            **HEADERS, "Content-Disposition": f'attachment; filename="OmniFactory-statement-{period.first}.{export}"',
        })
    # A compact, signed-scale daily balance chart. No interpolation beyond the provided period.
    values = [r[3] for r in daily]
    low, high = min([0, *values]), max([0, *values])
    scale = high - low or 1
    baseline = round(90 - 80 * (0 - low) / scale, 3)
    if len(values) == 1:
        values = values * 2
    points = " ".join(f"{round(3 + 94 * i / max(1, len(values) - 1), 3)},{round(90 - 80 * (v-low)/scale, 3)}"
                      for i, v in enumerate(values))
    return render(request, operator, books, params, today=today, tables=tables, error=None,
                  delta=delta, counts=counts, points=points, baseline=baseline, final=values[-1],
                  low=low, high=high, period=period, book_name=book.name)


@router.post(PATH, response_class=HTMLResponse)
async def calculate(request: Request):
    # Before reading any body, authenticate using cookie and finance allowlist.
    user_id = await run_in_threadpool(authorize, request)
    raw_body = bytearray()
    async for chunk in request.stream():
        if len(raw_body) + len(chunk) > MAX_BYTES + 16 * 1024:
            raise HTTPException(413, "Файл слишком большой", headers=HEADERS)
        raw_body.extend(chunk)

    async def receive():
        return {"type": "http.request", "body": bytes(raw_body), "more_body": False}

    bounded = Request(request.scope, receive)
    keys = ("book", "currency", "first", "last", "opening", "closing")
    async with bounded.form(max_files=1, max_fields=8, max_part_size=4096) as form:
        csrf = form.get("csrf_token", "")
        verify_csrf(request, csrf if isinstance(csrf, str) else "")
        if any(len(form.getlist(k)) != 1 for k in (*keys, "statement", "csrf_token", "format")):
            raise HTTPException(422, "Проверьте поля формы", headers=HEADERS)
        params = {k: form.get(k) for k in keys}
        export = form.get("format")
        file = form.get("statement")
        if (not all(isinstance(v, str) and len(v) <= 64 for v in params.values())
                or not isinstance(export, str) or export not in {"preview", "xlsx", "csv"}
                or not isinstance(file, UploadFile)):
            raise HTTPException(422, "Проверьте поля формы", headers=HEADERS)
        raw = await file.read(MAX_BYTES + 1)
    return await run_in_threadpool(evaluation, request, user_id, params, raw, export)
