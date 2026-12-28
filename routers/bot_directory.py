"""Operator bot registry, owner pricing, scoped API; no Railway connector calls."""

import json
from functools import lru_cache
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Path, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.openapi.utils import get_openapi
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.requests import ClientDisconnect

from core.templates import render
from portal import bot_directory as directory
from portal import (
    bot_passport,
    fleet_direct,
    management_report,
    numerologics_monitor,
    numerologics_pricing,
)
from portal.bot_api_examples import annotate_examples
from portal.bot_finance import finance_operator_ids
from portal.db import lead_intake_configured, session_factory
from portal.security import (
    SESSION_COOKIE,
    issue_csrf,
    new_csrf_token,
    secure_request,
    verify_csrf,
)
from portal.support_admin import require_operator

pages = APIRouter(include_in_schema=False)
ERRORS = {
    401: ("Нет действующей сессии", "Sign in to OmniFactory"),
    403: ("Аккаунт не входит в список операторов", "Operator access required"),
    404: ("ID отсутствует в реестре собственных ботов", "Бот не подключён к этому реестру"),
}


def documented_error(status):
    title, detail = ERRORS[status]
    return {"description": title, "content": {"application/json": {
        "schema": {"type": "object", "required": ["detail"], "properties": {"detail": {"type": "string"}}},
        "example": {"detail": detail},
    }}}


BotKey = Annotated[str, Path(description="Ключ из GET /api/v1/bots. Не Telegram ID и не @username.",
                            examples=["food_porn"])]
Days = Annotated[directory.DayWindow, Query(
    description="Длина текущего окна в днях: 7, 30 или 90. Предыдущее окно той же длины. По умолчанию 30.",
    examples=["30"],
)]
Level = Annotated[directory.LogLevel, Query(
    description="Предлагаемый уровень: INFO — обычные события; WARNING — предупреждения и ошибки; ERROR — ошибки.",
    examples=["WARNING"],
)]
NOT_FOUND = {404: documented_error(404)}
api = APIRouter(prefix="/api/v1/bots", tags=["Боты"], responses={401: documented_error(401), 403: documented_error(403)})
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
    if bot.id == directory.NUMEROLOGICS.id:
        live = numerologics_monitor.snapshot()
        return bot.model_copy(update={"telegram_id": live.telegram_id}), directory.BotHealth(
            state=live.state, last_signal_utc=live.last_seen or None,
            selected_graph_version=None, receipt_state="unreported",
        )
    return directory.health(bot, bot_passport.owned_identity(db, food=True))


@api.get("", response_model=directory.RegistryResponse, summary="Список собственных ботов",
         description="Выдаёт все записи пилотного реестра. Параметры и пагинация не нужны.")
def list_bots(request: Request, response: Response):
    with session_factory()() as db:
        authorized(db, request)
        bots = [identity(db, bot)[0] for bot in directory.REGISTRY.values()]
    response.headers.update(PRIVATE)
    return directory.RegistryResponse(bots=bots)


@api.get("/{bot_id}", response_model=directory.RegisteredBot, summary="Регистрационная карточка бота",
         responses=NOT_FOUND, description="Возвращает регистрацию и привязку Railway без секретов и личных данных.")
def bot_registration(request: Request, response: Response, bot_id: BotKey):
    with session_factory()() as db:
        authorized(db, request)
        bot, _ = identity(db, lookup(bot_id))
    response.headers.update(PRIVATE)
    return bot


@api.get("/{bot_id}/health", response_model=directory.BotHealth, summary="Сигнал и подтверждённая версия",
         responses=NOT_FOUND, description=(
             "Показывает последний аутентифицированный сигнал и подтверждение версии сценария. "
             "Это не отправка пробного сообщения и не проверка выполнения клиентского заказа."
         ))
def bot_health(request: Request, response: Response, bot_id: BotKey):
    with session_factory()() as db:
        authorized(db, request)
        _, state = identity(db, lookup(bot_id))
    response.headers.update(PRIVATE)
    return state


@api.get("/{bot_id}/stats", response_model=directory.BotStats, summary="Агрегированная статистика Mini CRM",
         responses=NOT_FOUND, description=(
             "Два непересекающихся окна одинаковой длины (UTC). Оплаты — количества, не оборот. "
             "Неизвестный источник возвращает 200 с state и null; реальный ноль приходит в свежем снимке. "
             "Незаконченные меню и сигналы — текущий снимок, а не сравнение окон."
         ))
def bot_stats(request: Request, response: Response, bot_id: BotKey, days: Days = "30"):
    with session_factory()() as db:
        authorized(db, request)
        bot = lookup(bot_id)
    response.headers.update(PRIVATE)
    return stats_for(bot, int(days))


def stats_for(bot, window):
    """Shared verified metrics adapter for both versioned read APIs."""
    if bot.id != directory.FOOD.id:
        return directory.BotStats(state="unconfigured", days=window)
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


@api.get("/{bot_id}/railway-preview", response_model=directory.RailwayPreview, summary="План изменения LOG_LEVEL",
         responses=NOT_FOUND, description=(
             "Показывает фиксированную привязку сервиса и предлагаемое значение. "
             "Не читает Railway, не изменяет переменные и не запускает деплой."
         ))
def railway_preview(request: Request, response: Response, bot_id: BotKey, level: Level):
    with session_factory()() as db:
        authorized(db, request)
        bot = lookup(bot_id)
        if bot.id != directory.FOOD.id:
            raise HTTPException(404, "Предпросмотр выката не настроен для этого бота", headers=PRIVATE)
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

    return annotate_examples(schema)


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
        food_identity = bot_passport.owned_identity(db, food=True)
        bot, state = directory.health(directory.FOOD, food_identity)
        tariff, revision = numerologics_pricing.current(db)
        can_edit_tariff = numerologics_pricing.can_edit(operator.id)
    token = new_csrf_token() if can_edit_tariff else None
    preview = directory.RailwayPreview(target=bot.railway, proposed=level) if level else None
    response = render(
        request, "admin_bot_registry.html", bot=bot, health=state, preview=preview,
        log_levels=directory.LOG_LEVELS, railway_url=bot_passport.FOOD_RAILWAY,
        finance_enabled=operator.id.lower() in finance_operator_ids(),
        numerologics=directory.NUMEROLOGICS, tariff=tariff, revision=revision,
        food_monitor=food_identity["observation"], numerologics_monitor=numerologics_monitor.snapshot(),
        max_stars=numerologics_pricing.MAX_STARS, token_configured=numerologics_pricing.token_configured(),
        can_edit_tariff=can_edit_tariff, csrf_token=token,
    )
    if token:
        issue_csrf(response, request, token)
    response.headers.update(PRIVATE)
    return response


@pages.post("/admin/fleet/registry/numerologicsbot/pdf-pricing")
def update_numerologics_pricing(
    request: Request, csrf_token: Annotated[str, Form()] = "",
    mode: Annotated[str, Form()] = "", amount: Annotated[str, Form()] = "",
    revision: Annotated[str, Form()] = "",
):
    with session_factory()() as db:
        actor = authorized(db, request)
        if not numerologics_pricing.can_edit(actor.id):
            raise HTTPException(403, "Только владелец может менять тариф", headers=PRIVATE)
        try:
            verify_csrf(request, csrf_token)
        except HTTPException as exc:
            raise HTTPException(exc.status_code, exc.detail, headers=PRIVATE) from None
        if (
            mode not in {"free", "paid"}
            or not amount.isascii() or not amount.isdecimal() or len(amount) > 5
            or not 1 <= int(amount) <= numerologics_pricing.MAX_STARS
            or not revision.isascii() or not revision.isdecimal() or len(revision) > 10
        ):
            raise HTTPException(422, "Проверьте режим и целое число Stars", headers=PRIVATE)
        settings = numerologics_pricing.PricingConfig(enabled=mode == "paid", amount=int(amount))
        try:
            numerologics_pricing.save(db, expected_revision=int(revision), settings=settings, actor_id=actor.id)
        except numerologics_pricing.StalePricing:
            raise HTTPException(409, "Тариф уже изменился. Обновите страницу и повторите.", headers=PRIVATE) from None
    return RedirectResponse("/admin/fleet/registry#numerologics-tariff", status_code=303, headers=PRIVATE)


@pages.get("/api/internal/bots/numerologicsbot/pdf-pricing", response_model=numerologics_pricing.PricingConfig)
def numerologics_pricing_config(request: Request, response: Response):
    try:
        secure_request(request)
    except HTTPException as exc:
        raise HTTPException(exc.status_code, exc.detail, headers=PRIVATE) from None
    headers = request.headers.getlist("authorization")
    if len(headers) != 1 or not numerologics_pricing.token_allowed(headers[0]):
        raise HTTPException(401, "Service authentication required", headers={
            **PRIVATE, "WWW-Authenticate": "Bearer", "Vary": "Authorization",
        })
    response.headers.update({**PRIVATE, "Vary": "Authorization"})
    with session_factory()() as db:
        config, _ = numerologics_pricing.current(db)
    return config


@pages.get("/admin/fleet/monitoring-snapshot")
def owned_monitoring_snapshot(request: Request):
    with session_factory()() as db:
        authorized(db, request)
        food = fleet_direct.observation(db)
    pulse = numerologics_monitor.snapshot()
    return JSONResponse({
        "food": {
            "status": food.status if food else "Прямой сигнал не настроен",
            "state": "fresh" if food and food.status == "Сигнал получен" else "unknown",
            "last_seen": food.heartbeat_utc if food else "",
        },
        "numerologics": {
            "status": pulse.status, "state": pulse.state, "last_seen": pulse.last_seen,
            "pdf_delivered": pulse.pdf_delivered, "pdf_failed": pulse.pdf_failed,
        },
    }, headers=PRIVATE)


def _unique_pairs(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Repeated heartbeat field")
    return result


@pages.post("/api/internal/bots/numerologicsbot/monitoring", status_code=204)
async def receive_numerologics_monitoring(request: Request):
    headers = {**PRIVATE, "Vary": "Authorization"}
    try:
        secure_request(request)
    except HTTPException as exc:
        raise HTTPException(exc.status_code, exc.detail, headers=headers) from None
    telegram_id = numerologics_monitor.authorized_id(request.headers.getlist("authorization"))
    if telegram_id is None:
        raise HTTPException(401, "Service authentication required", headers={
            **headers, "WWW-Authenticate": "Bearer",
        })
    if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "Heartbeat requires JSON", headers=headers)
    body = bytearray()
    try:
        async for chunk in request.stream():
            if len(body) + len(chunk) > numerologics_monitor.MAX_BODY:
                raise HTTPException(413, "Heartbeat too large", headers=headers)
            body.extend(chunk)
        pulse = numerologics_monitor.Pulse.model_validate(json.loads(body, object_pairs_hook=_unique_pairs))
    except (ValueError, RecursionError, ClientDisconnect):
        raise HTTPException(422, "Invalid heartbeat", headers=headers) from None
    if pulse.telegram_id != telegram_id:
        raise HTTPException(403, "Heartbeat bot identity mismatch", headers=headers)
    if not lead_intake_configured():
        raise HTTPException(503, "Heartbeat store unavailable", headers=headers)
    try:
        await run_in_threadpool(numerologics_monitor.store, pulse, numerologics_monitor.epoch())
    except SQLAlchemyError:
        raise HTTPException(503, "Heartbeat store unavailable", headers=headers) from None
    return Response(status_code=204, headers=headers)
