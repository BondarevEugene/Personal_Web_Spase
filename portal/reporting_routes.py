"""Report catalog, role-scoped read models and private on-demand exports."""
from __future__ import annotations

from datetime import timedelta
from typing import Literal
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import select

from portal.accounting_register import AccountingBook
from portal.bot_finance import finance_operator_ids
from portal.db import session_factory
from portal.nexus import is_nexus_owner
from portal.reporting_decisions import (
    LEVELS,
    brief,
    campaign_finance_table,
    current_receivables,
    decision_table,
    project_budgets,
    schedule_table,
    settlement_table,
)
from portal.reporting_exports import csv_bytes, display, pdf_bytes, xlsx_bytes
from portal.reporting_finance import accounting_tables, financial_tables
from portal.reporting_operations import management_tables, technical_tables
from portal.reporting_schema import KYIV, SECTIONS, Table, parse_period
from portal.reporting_sources import (
    product_receipt_tables,
    source_tables,
    web_snapshot_tables,
)
from portal.routes import form_page
from portal.support_admin import require_operator, require_operator_page

PATH = "/admin/reports"
router = APIRouter(tags=["OmniFactory reports"], include_in_schema=False)
ReportType = Literal["summary", "finance", "accounting", "management", "technical"]
HEADERS = {"Cache-Control": "private, no-store", "X-Robots-Tag": "noindex", "Vary": "Cookie",
           "X-Content-Type-Options": "nosniff"}
FINANCIAL = {"finance", "accounting"}


def scope(request, db, kind, book_id, *, page):
    operator = require_operator_page(request, db) if page else require_operator(request, db)
    finance = operator.id.lower() in finance_operator_ids()
    if not finance and (kind in FINANCIAL or book_id):
        raise HTTPException(403, "Требуется финансовая роль")
    book = None
    if book_id:
        book = db.get(AccountingBook, book_id)
        if book is None:
            raise HTTPException(404, "Книга не найдена")
    return operator, finance, book


def assemble(request, kind, first, last, book_id, *, page):
    with session_factory()() as db:
        operator, finance, book = scope(request, db, kind, book_id, page=page)
        try:
            period = parse_period(first, last)
        except (ValueError, OverflowError):
            raise HTTPException(422, "Выберите обе даты, не более 366 дней, до сегодняшней даты") from None
        if book_id and kind not in {"summary", *FINANCIAL}:
            raise HTTPException(422, "Книга относится только к финансовым и бухгалтерским отчётам")
        books = db.scalars(select(AccountingBook).order_by(AccountingBook.name)).all() if finance else []
        selected = {kind} if kind != "summary" else {"management", "technical", *(FINANCIAL if finance else ())}
        tables = []
        if "management" in selected:
            tables += management_tables(db, period)
            tables.append(schedule_table(db, period))
        if "technical" in selected:
            tables += technical_tables(db, period, include_cloud=is_nexus_owner(operator))
            tables += web_snapshot_tables(db, period)
        if "finance" in selected:
            tables += financial_tables(db, period, book_id or None)
            tables.append(project_budgets(db, period))
        if "accounting" in selected:
            tables += accounting_tables(db, period, book_id or None)
            tables.append(current_receivables(db, period))
            tables.append(settlement_table(db, period, book_id or None))
        operator_id = operator.id
    if "finance" in selected:
        tables += source_tables(period)
        tables += product_receipt_tables(period)
    # Revalidate the account and privileges if any source was loaded.
    if "finance" in selected:
        with session_factory()() as db:
            operator, checked_finance, _ = scope(request, db, kind, book_id, page=page)
            if operator.id != operator_id or not checked_finance:
                raise HTTPException(403, "Доступ к отчёту изменился")
            campaign_table = campaign_finance_table(db, tables, period)
            if campaign_table is not None:
                tables.append(campaign_table)
    if kind == "summary":
        rows = []
        for section in ("management", "technical", "finance", "accounting"):
            matching = [table for table in tables if table.section == section]
            if section in FINANCIAL and not finance:
                rows.append((SECTIONS[section], None, "Требуется финансовая роль"))
            else:
                rows.append((SECTIONS[section], len(matching), "Источники и ограничения указаны в таблицах"))
        executive = next((t for t in tables if t.title == "Динамика операционной деятельности"), None)
        if executive:
            tables.insert(0, Table("summary", "Ключевые показатели руководителя", executive.source,
                                   executive.basis, executive.columns, executive.rows))
        tables.insert(0, Table("summary", "Карта отчёта", "OmniFactory Report Center",
                               "Сводный отчёт не складывает несовместимые валюты, источники и периоды.",
                               ("Раздел", "Таблиц", "Доступ и покрытие"), tuple(rows)))
    tables.sort(key=lambda table: ("summary", "management", "technical", "finance", "accounting").index(table.section))
    cards = brief(tables, period, finance=finance and kind in {"summary", *FINANCIAL},
                  book_filtered=bool(book_id))
    if kind != "summary":
        cards = [c for c in cards if c.area == kind]
    return operator, finance, books, book, period, tables, cards


@router.get(PATH, response_class=HTMLResponse)
def report_page(request: Request, kind: ReportType = "summary",
                first: str = Query("", max_length=10), last: str = Query("", max_length=10),
                book: str = Query("", max_length=36)):
    operator, finance, books, selected_book, period, tables, cards = assemble(request, kind, first, last, book, page=True)
    today = period.now.astimezone(KYIV).date()
    quarter = today.replace(month=((today.month - 1) // 3) * 3 + 1, day=1)
    previous_end = today.replace(day=1) - timedelta(days=1)
    presets = [("7 дней", today - timedelta(days=6), today), ("Месяц", today.replace(day=1), today),
               ("Прошлый месяц", previous_end.replace(day=1), previous_end), ("Квартал", quarter, today),
               ("Год", today.replace(month=1, day=1), today)]
    query = urlencode({"kind": kind, "first": period.first.isoformat(), "last": period.last.isoformat(),
                       **({"book": book} if book else {})})
    groups = [(section, [table for table in tables if table.section == section])
              for section in ("summary", "management", "technical", "finance", "accounting")
              if any(table.section == section for table in tables)]
    executive = next((t.rows for t in tables if t.title == "Ключевые показатели руководителя"), ())
    # Actual ledger components on a shared scale within each book/currency.
    cash_charts = []
    for table in tables:
        if table.title != "Результат по книгам и валютам":
            continue
        for name, unit, sales, refunds, costs, fees, result, tax, payout, transfer, count in table.rows:
            if not count:
                continue
            data = (("Продажи", sales, "income"), ("Возвраты", refunds, "cost"),
                    ("Расходы", costs, "cost"), ("Комиссии", fees, "cost"),
                    ("Результат", result, "income" if result >= 0 else "cost"))
            scale = max(abs(value) for _, value, _ in data) or 1
            cash_charts.append((name, unit, [(label, value, round(abs(value) * 100 / scale, 2), color)
                                           for label, value, color in data]))
    product_charts, cohort_chart = [], []
    for table in tables:
        if table.title == "Экономика продуктов Mini CRM":
            for name, month, paid, tracked, revenue, ai, allocated, full_cost, unit_cost, result, margin in table.rows:
                if not (paid or tracked or full_cost):
                    continue
                entries = (("Выручка", revenue, "income"), ("Прямой AI", ai, "cost"),
                           ("Распределено", allocated, "cost"), ("Учтённые затраты", full_cost, "cost"),
                           ("Результат", result, "income" if result >= 0 else "cost"))
                scale = max(abs(value) for _, value, _ in entries) or 1
                product_charts.append((name, month, paid, tracked, unit_cost,
                                       [(label, value, round(abs(value) * 100 / scale, 2), color)
                                        for label, value, color in entries]))
        if table.title == "Когорта заявок CRM: текущие этапы":
            total = sum(row[1] for row in table.rows)
            if total:
                cohort_chart = [(label, value, round(value * 100 / total, 2),
                                 "income" if label == "Выиграна" else "cost" if label == "Без сделки" else "neutral")
                                for label, value, _, _ in table.rows]
    decisions = [(key, LEVELS[key], [c for c in cards if c.level == key]) for key in LEVELS]
    response = form_page(request, "report_center.html", user=operator, finance_enabled=finance,
                         owner_observability=is_nexus_owner(operator), kind=kind, title=SECTIONS[kind], sections=SECTIONS, tables=tables, groups=groups, executive=executive, books=books,
                         selected_book=selected_book, period=period, presets=presets, today=today,
                         query=query, report_path=PATH, display=display,
                         decisions=decisions, card_count=len(cards), cash_charts=cash_charts,
                         product_charts=product_charts, cohort_chart=cohort_chart)
    response.headers.update(HEADERS)
    return response


@router.get(PATH + "/export/{format}")
def report_export(request: Request, format: Literal["csv", "xlsx", "pdf"], kind: ReportType = "summary",
                  first: str = Query("", max_length=10), last: str = Query("", max_length=10),
                  book: str = Query("", max_length=36)):
    _, _, _, _, period, tables, cards = assemble(request, kind, first, last, book, page=False)
    tables.insert(0, decision_table(cards, kind))
    if format == "csv":
        media_type = "text/csv; charset=utf-8"
        content = csv_bytes(period, tables)
    elif format == "xlsx":
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        content = xlsx_bytes(period, tables)
    else:
        if sum(len(table.rows) for table in tables) > 3500:
            raise HTTPException(422, "Слишком большой PDF. Уточните период или выгрузите Excel/CSV.")
        media_type = "application/pdf"
        content = pdf_bytes(period, tables, SECTIONS[kind] + " · OmniFactory")
    file_name = f"OmniFactory-{kind}-{period.first.isoformat()}-{period.last.isoformat()}.{format}"
    return Response(content, media_type=media_type,
                    headers={**HEADERS, "Content-Disposition": f'attachment; filename="{file_name}"'})
