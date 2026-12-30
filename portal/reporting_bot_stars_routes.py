"""One bot at a time; never fetch the owner's private exchange account here."""
from datetime import UTC, datetime

import httpx
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.exc import IntegrityError

from portal.bot_directory import REGISTRY
from portal.bot_finance import source_configuration
from portal.db import lead_intake_configured, session_factory
from portal.nexus import is_nexus_owner
from portal.reporting_bank_routes import HEADERS, access
from portal.reporting_stars import read_bot
from portal.routes import form_page
from portal.security import verify_csrf
from portal.stars_settings import StarsScenario, defaults, number, params, quote

router = APIRouter(include_in_schema=False)
PATH = "/admin/fleet/{bot_key}/passport/stars"


def checked(request, db, bot_key):
    user = access(request, db, page=True)
    if not is_nexus_owner(user):
        raise HTTPException(403, "Только владелец платформы", headers=HEADERS)
    if bot_key not in REGISTRY:
        raise HTTPException(404, "Бот не найден", headers=HEADERS)
    return user


@router.get(PATH, response_class=HTMLResponse)
def page(request: Request, bot_key: str, refresh: str = "", amount: str = ""):
    with session_factory()() as db:
        user = checked(request, db, bot_key)
        user_id = user.id
        settings = db.get(StarsScenario, bot_key) or defaults()
    try:
        stars = number(amount, 0, 100000000, 6)
        if refresh not in ("", "1"):
            raise ValueError
    except (ValueError, TypeError):
        raise HTTPException(422, "Неверные параметры", headers=HEADERS) from None
    observed = {"state": "not_requested"}
    if refresh:
        try:
            source = next((s for s in source_configuration() if s.bot_key == bot_key), None)
            if source:
                with httpx.Client(timeout=httpx.Timeout(13, connect=3), follow_redirects=False,
                                  trust_env=False) as client:
                    observed = read_bot(client, source)
            else:
                observed = {"state": "not_configured"}
        except ValueError:
            observed = {"state": "unavailable"}
    with session_factory()() as db:
        user = checked(request, db, bot_key)
        if user.id != user_id:
            raise HTTPException(403, "Доступ изменился", headers=HEADERS)
    if stars is None and observed["state"] == "ok":
        stars = observed["balance"]
    scenario = quote(stars, settings) if stars is not None else None
    response = form_page(request, "report_bot_stars.html", user=user,
                         finance_enabled=True, bot=REGISTRY[bot_key], settings=settings,
                         path=PATH.format(bot_key=bot_key), observed=observed,
                         scenario=scenario, stars=stars)
    response.headers.update(HEADERS)
    return response


@router.post(PATH, response_class=RedirectResponse)
def save(request: Request, bot_key: str, csrf_token: str = Form(""),
         reward_usd: str = Form(""), usd_uah: str = Form(""), fee_pct: str = Form(""),
         fixed_uah: str = Form(""), target_stars: str = Form("")):
    with session_factory()() as db:
        user = checked(request, db, bot_key)
        verify_csrf(request, csrf_token)
        if not lead_intake_configured():
            raise HTTPException(503, "Хранилище не настроено", headers=HEADERS)
        try:
            values = params(reward_usd, usd_uah, fee_pct, fixed_uah, target_stars)
        except (TypeError, ValueError):
            raise HTTPException(422, "Проверьте числовые параметры", headers=HEADERS) from None
        row = db.get(StarsScenario, bot_key, with_for_update=True)
        if row is None:
            db.add(StarsScenario(bot_key=bot_key, **values, updated_at=datetime.now(UTC), updated_by=user.id))
        else:
            for key, value in values.items():
                setattr(row, key, value)
            row.updated_at, row.updated_by = datetime.now(UTC), user.id
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "Настройки изменены, обновите страницу", headers=HEADERS) from None
    return RedirectResponse(PATH.format(bot_key=bot_key), status_code=303, headers=HEADERS)
