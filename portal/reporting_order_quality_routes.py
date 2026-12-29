"""Private order quality workbench. No automatic retry or delivery."""
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, Response

from portal.db import session_factory
from portal.reporting_bank_routes import HEADERS, access
from portal.reporting_exports import csv_bytes, display, xlsx_bytes
from portal.reporting_order_quality import read, summarize
from portal.reporting_schema import parse_period
from portal.routes import form_page

PATH = "/admin/reports/order-quality"
router = APIRouter(include_in_schema=False)


@router.get(PATH, response_class=HTMLResponse)
def page(request: Request, first: str = "", last: str = "", run: str = "", format: str = "preview"):
    with session_factory()() as db:
        operator = access(request, db, page=not run)
    period = parse_period("", "")
    params = {"first": first or period.first.isoformat(), "last": last or period.last.isoformat()}
    tables, cards, funnel, error, generated = [], [], [], None, None
    if run:
        try:
            period = parse_period(first, last)
            if period.days > 90:
                raise ValueError("Выберите период до 90 дней.")
            if format not in {"preview", "xlsx", "csv"}:
                raise ValueError("Неподдерживаемый формат.")
            evidence = read(period)
            generated = evidence.generated_at.isoformat()
            tables, cards, funnel = summarize(evidence)
        except ValueError as exc:
            error = str(exc) if type(exc) is ValueError else "Не удалось проверить формат данных источника."
        with session_factory()() as db:
            if access(request, db).id != operator.id:
                raise HTTPException(403, "Доступ изменился", headers=HEADERS)
        if error is None and format in {"xlsx", "csv"}:
            data = xlsx_bytes(period, tables) if format == "xlsx" else csv_bytes(period, tables)
            media = ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                     if format == "xlsx" else "text/csv; charset=utf-8")
            return Response(data, media_type=media, headers={**HEADERS,
                            "Content-Disposition": f'attachment; filename="order-quality.{format}"'})
    response = form_page(request, "report_order_quality.html", user=operator, finance_enabled=True,
                         path=PATH, tables=tables, cards=cards, funnel=funnel, params=params, error=error,
                         generated=generated, display=display, today=parse_period("", "").last.isoformat())
    response.headers.update(HEADERS)
    if error:
        response.status_code = 422
    return response
