"""Owner-only, on-demand technical workbench; read-only provider queries."""
from datetime import timedelta
from decimal import Decimal

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, Response

from api.railway_resources import authorized_connection
from automation.railway_inspection import RailwayInspectError
from portal.bot_finance import finance_operator_ids
from portal.db import session_factory
from portal.nexus import is_nexus_owner
from portal.reporting_exports import csv_bytes, display, xlsx_bytes
from portal.reporting_railway import TARGETS, fetch, report
from portal.reporting_schema import parse_period
from portal.routes import form_page
from portal.security import verify_csrf
from portal.support_admin import require_operator, require_operator_page

PATH = "/admin/reports/railway"
router = APIRouter(include_in_schema=False)
HEADERS = {"Cache-Control": "private, no-store", "X-Robots-Tag": "noindex", "Vary": "Cookie",
           "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff"}


def access(request, db, page=False):
    user = require_operator_page(request, db) if page else require_operator(request, db)
    if not is_nexus_owner(user):
        raise HTTPException(403, "Доступно только владельцу платформы", headers=HEADERS)
    return user


def metric_display(value):
    if isinstance(value, Decimal) and value.as_tuple().exponent == -4:
        return f"{value:.4f}".replace(".", ",")
    return display(value)


def render(request, operator, key="omni", days=1, **context):
    response = form_page(request, "report_railway.html", user=operator,
                         finance_enabled=operator.id.lower() in finance_operator_ids(),
                         path=PATH, targets=TARGETS, key=key, days=days, display=metric_display, **context)
    response.headers.update(HEADERS)
    return response


@router.get(PATH, response_class=HTMLResponse)
def index(request: Request):
    with session_factory()() as db:
        owner = access(request, db, True)
    return render(request, owner, tables=[], error=None)


@router.post(PATH, response_class=HTMLResponse)
def evaluate(request: Request, csrf_token: str = Form(""), service: str = Form(""),
             days: int = Form(1), format: str = Form("preview")):
    verify_csrf(request, csrf_token)
    if service not in TARGETS or days not in (1, 3, 7) or format not in ("preview", "xlsx", "csv"):
        raise HTTPException(422, "Выберите сервис, период и формат", headers=HEADERS)
    period = parse_period("", "")
    period = parse_period((period.last - timedelta(days=days-1)).isoformat(), period.last.isoformat(), period.now)
    with session_factory()() as db:
        owner = access(request, db)
        uid = owner.id
        try:
            token = authorized_connection(db, uid)
        except HTTPException:
            return render(request, owner, service, days, tables=[],
                          error="Подключите или обновите Railway OAuth в Bot Lab. Показатели не запрашивались.")
    try:
        data, deployments, state = fetch(token, service, period)
    except RailwayInspectError:
        with session_factory()() as db:
            owner = access(request, db)
            if owner.id != uid:
                raise HTTPException(403, "Доступ изменился", headers=HEADERS)
        return render(request, owner, service, days, tables=[],
                      error="Railway не подтвердил доступ к сервису. Проверьте OAuth и права проекта.")
    with session_factory()() as db:
        owner = access(request, db)
        if owner.id != uid or authorized_connection(db, uid) != token:
            raise HTTPException(403, "Доступ изменился", headers=HEADERS)
    tables = report(period, service, data, deployments, state)
    if format == "xlsx" or format == "csv":
        content = xlsx_bytes(period, tables) if format == "xlsx" else csv_bytes(period, tables)
        media = ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" if format == "xlsx"
                 else "text/csv; charset=utf-8")
        return Response(content, media_type=media, headers={
            **HEADERS, "Content-Disposition": f'attachment; filename="OmniFactory-Railway-{service}.{format}"',
        })
    trend = data["trend"]
    scale = trend.peak or 1
    bars = [(t, None if v is None else round(v*100/scale, 2), display(v)) for t, v in zip(trend.times, trend.values, strict=True)]
    return render(request, owner, service, days, tables=tables, error=None, period=period, bars=bars,
                  dashboard="https://railway.com/project/" + TARGETS[service][1] + "/service/" + TARGETS[service][3]
                            + "?environmentId=" + TARGETS[service][2])
