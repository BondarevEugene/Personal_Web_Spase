"""Finance role dashboard; read operations only, explicitly requested."""
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from portal.db import session_factory
from portal.nexus import is_nexus_owner
from portal.rbac import global_director
from portal.reporting_bank_routes import HEADERS, access
from portal.reporting_stars import (
    RATE_USD,
    decimal,
    estimate,
    read,
    whitebit_configured,
)
from portal.routes import form_page

PATH = "/admin/reports/stars"
router = APIRouter(include_in_schema=False)


@router.get(PATH, response_class=HTMLResponse)
def page(request: Request, refresh: str = "", usd_uah: str = ""):
    with session_factory()() as db:
        user = access(request, db, page=True)
        if not (is_nexus_owner(user) or global_director(getattr(request.state, "omni_delegated_grants", ()))):
            raise HTTPException(403, "Доступно владельцу платформы", headers=HEADERS)
        user_id = user.id
    if refresh not in ("", "1"):
        raise HTTPException(422, "Неверный режим")
    rate = None
    if usd_uah:
        try:
            rate = decimal(usd_uah)
            if not 1 <= rate <= 1000 or len(usd_uah) > 16:
                raise ValueError
        except ValueError:
            raise HTTPException(422, "Проверьте курс USD/UAH") from None
    bots, exchange, error = [], {"state": "not_requested"}, None
    if refresh:
        try:
            bots, exchange = read(True)
        except ValueError:
            error = "Некорректная конфигурация источников"
    with session_factory()() as db:
        user = access(request, db, page=True)
        if user.id != user_id or not (is_nexus_owner(user) or global_director(getattr(request.state, "omni_delegated_grants", ()))):
            raise HTTPException(403, "Доступ изменился", headers=HEADERS)
    for bot in bots:
        if bot["state"] == "ok":
            bot["estimated_uah"] = estimate(bot["balance"], rate) if rate is not None else None
    response = form_page(request, "report_stars.html", user=user, finance_enabled=True,
                         path=PATH, bots=bots, exchange=exchange, rate=rate,
                         rate_usd=RATE_USD, error=error, refreshed=bool(refresh), whitebit_configured=whitebit_configured())
    response.headers.update(HEADERS)
    return response
