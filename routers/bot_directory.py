"""Operator-only Bot Registry and scoped OpenAPI. Read only, no Railway connector calls."""

from functools import lru_cache

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.openapi.utils import get_openapi
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from core.templates import render
from portal import bot_directory as directory
from portal import bot_passport, fleet_direct, management_report
from portal.bot_finance import finance_operator_ids
from portal.db import session_factory
from portal.security import SESSION_COOKIE
from portal.support_admin import require_operator

pages = APIRouter(include_in_schema=False)
api = APIRouter(prefix="/api/v1/bots", tags=["Боты"])
PRIVATE = {
    "Cache-Control": "private, no-store",
    "Vary": "Cookie",
    "X-Robots-Tag": "noindex, nofollow",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}
CSP = (
    "default-src 'none'; script-src 'self' https://cdn.jsdelivr.net; "
    "style-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'; img-src 'self' data:; "
    "connect-src 'self'; font-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


def authorized(db, request):
    try:
        return require_operator(request, db)
    except HTTPException as exc:
        raise HTTPException(exc.status_code, exc.detail, headers=PRIVATE) from None


def lookup(bot_id):
    if bot_id not in directory.REGISTRY:
        raise HTTPException(404, "Бот не подключён к этому реестру", headers=PRIVATE)
    return directory.REGISTRY[bot_id]


def identity(db, bot):
    return directory.health(bot, bot_passport.owned_identity(db, food=True))


@api.get("", response_model=directory.RegistryResponse, summary="Список собственных ботов")
def list_bots(request: Request, response: Response):
    with session_factory()() as db:
        authorized(db, request)
        bots = [identity(db, bot)[0] for bot in directory.REGISTRY.values()]
    response.headers.update(PRIVATE)
    return directory.RegistryResponse(bots=bots)


@api.get("/{bot_id}", response_model=directory.RegisteredBot, summary="Регистрационная карточка бота")
def bot_registration(request: Request, response: Response, bot_id: str):
    with session_factory()() as db:
        authorized(db, request)
        bot, _ = identity(db, lookup(bot_id))
    response.headers.update(PRIVATE)
    return bot


@api.get("/{bot_id}/health", response_model=directory.BotHealth, summary="Сигнал и подтверждённая версия")
def bot_health(request: Request, response: Response, bot_id: str):
    with session_factory()() as db:
        authorized(db, request)
        _, state = identity(db, lookup(bot_id))
    response.headers.update(PRIVATE)
    return state


@api.get("/{bot_id}/stats", response_model=directory.BotStats, summary="Агрегированная статистика Mini CRM")
def bot_stats(request: Request, response: Response, bot_id: str, days: directory.DayWindow = "30"):
    with session_factory()() as db:
        authorized(db, request)
        lookup(bot_id)
    response.headers.update(PRIVATE)
    window = int(days)
    secret = fleet_direct.configured_secret()
    if not secret:
        return directory.BotStats(state="unconfigured", days=window)
    data = management_report.fetch_operations(secret, window)
    if data is None:
        return directory.BotStats(state="unavailable", days=window)

    def metrics(period):
        return directory.ProductMetrics(**{
            key: directory.ProductCounts(**row, conversion_pct=management_report.conversion(row))
            for key, row in data[period].items()
        })

    return directory.BotStats(
        state="fresh", days=window, generated_at=data["seen"], current=metrics("current"),
        previous=metrics("previous"), unfinished_menus=data["backlog"], incidents=data["incidents"],
    )


@api.get("/{bot_id}/railway-preview", response_model=directory.RailwayPreview, summary="План изменения LOG_LEVEL")
def railway_preview(request: Request, response: Response, bot_id: str, level: directory.LogLevel):
    with session_factory()() as db:
        authorized(db, request)
        bot = lookup(bot_id)
    response.headers.update(PRIVATE)
    return directory.RailwayPreview(target=bot.railway, proposed=level)


@lru_cache(maxsize=1)
def api_schema():
    schema = get_openapi(
        title="OmniFactory · API ботов",
        version="1.0.0",
        routes=api.routes,
        description=(
            "Чтение реестра, сигнала и агрегированной статистики. "
            "Для «Попробовать» войдите в OmniFactory как оператор в этом браузере. "
            "Токены ботов и финансовые суммы не передаются. Предпросмотр не меняет Railway."
        ),
    )
    schema["components"]["securitySchemes"] = {
        "OperatorSession": {"type": "apiKey", "in": "cookie", "name": SESSION_COOKIE}
    }
    schema["security"] = [{"OperatorSession": []}]
    return schema


@pages.get("/admin/bots/api/openapi.json")
def bot_api_schema(request: Request):
    with session_factory()() as db:
        authorized(db, request)
    return JSONResponse(api_schema(), headers=PRIVATE)


@pages.get("/admin/bots/api", response_class=HTMLResponse)
def bot_api_docs(request: Request):
    with session_factory()() as db:
        try:
            operator = authorized(db, request)
        except HTTPException as exc:
            if exc.status_code == 401:
                return RedirectResponse("/account/login?next=/admin/bots/api", status_code=303, headers=PRIVATE)
            raise
    response = render(
        request, "admin_bot_api.html", finance_enabled=operator.id.lower() in finance_operator_ids(),
    )
    response.headers.update({**PRIVATE, "Content-Security-Policy": CSP})
    return response


@pages.get("/admin/fleet/registry", response_class=HTMLResponse)
def bot_registry_page(request: Request, level: directory.LogLevel | None = None):
    with session_factory()() as db:
        try:
            operator = authorized(db, request)
        except HTTPException as exc:
            if exc.status_code == 401:
                return RedirectResponse("/account/login?next=/admin/fleet/registry", status_code=303, headers=PRIVATE)
            raise
        bot, state = identity(db, directory.FOOD)
    preview = directory.RailwayPreview(target=bot.railway, proposed=level) if level else None
    response = render(
        request, "admin_bot_registry.html", bot=bot, health=state, preview=preview,
        log_levels=directory.LOG_LEVELS, railway_url=bot_passport.FOOD_RAILWAY,
        finance_enabled=operator.id.lower() in finance_operator_ids(),
    )
    response.headers.update(PRIVATE)
    return response
