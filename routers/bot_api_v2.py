"""External read contract for first-party bot integrations; legacy v1 stays intact."""

import json
from datetime import UTC, datetime, timedelta
from enum import IntEnum
from functools import lru_cache
from typing import Annotated, Literal

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Path,
    Query,
    Request,
    Response,
    Security,
)
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field, create_model
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from automation.process_canvas import Canvas
from portal import bot_control_store as store
from portal import bot_directory as directory
from portal import (
    bot_passport,
    fleet_direct,
    numerologics_monitor,
    numerologics_pricing,
)
from portal import managed_bot_graphs as graphs
from portal.bot_api_contract_docs import describe_models, describe_transport
from portal.bot_api_examples import FRESH
from portal.bot_channel_routes import WIRE as CHANNEL_WIRE
from portal.bot_commerce_routes import WIRE as COMMERCE_WIRE
from portal.bot_control_contract import FIELDS as PRESENTATION_FIELDS
from portal.bot_control_routes import PRESENTATION_WIRE, control_delivery
from portal.db import session_factory
from portal.security import SESSION_COOKIE
from portal.technical_api import bearer, permit
from portal.telegram_service import studio_token
from portal.telegram_service_models import TelegramCase
from routers.bot_directory import authorized, identity, stats_for

BASE = "/api/v2/bots"
DOCS = "/admin/bots/api/v2/openapi.json"
PRIVATE = {"Cache-Control": "private, no-store", "Vary": "Authorization, Cookie", "X-Robots-Tag": "noindex"}
KEYS = ("food_porn", "numerologicsbot", "web_factory")
BotId = Annotated[str, Path(description="Стабильный ключ из списка ботов, не Telegram ID.",
                             min_length=1, max_length=64, examples=["food_porn"])]
# The registry is explicit: observed tenant bots are never implicitly granted access.
FACETS = {
    "food_porn": ("health", "order-metrics", "scenarios", "presentation", "channels", "commerce", "build"),
    "numerologicsbot": ("health", "pdf-metrics", "pdf-pricing"),
    "web_factory": ("health", "support-metrics", "scenarios"),
}
SCOPES = {
    "health": "bots:registry", "order-metrics": "bots:metrics", "pdf-metrics": "bots:metrics",
    "build": "bots:metrics", "support-metrics": "bots:metrics", "scenarios": "bots:configuration", "presentation": "bots:configuration",
    "channels": "bots:configuration", "commerce": "bots:commerce", "pdf-pricing": "bots:commerce",
}
TAGS = [
    {"name": "01 · Реестр", "description": "Найти собственный бот, его ключ и поддерживаемые ресурсы."},
    {"name": "02 · Мониторинг", "description": "Сигналы, агрегаты, состояние сборки. Без пробных сообщений."},
    {"name": "03 · Конфигурация", "description": "Только опубликованные версии; черновики и секреты исключены."},
    {"name": "04 · Коммерция", "description": "Выбранные правила, не платежные операции и не фактический оборот."},
]
ERRORS = {
    401: "Действующая сессия оператора или технический Bearer-ключ необходимы",
    403: "Недостаточно прав для ресурса",
    404: "Бот, ресурс или версия отсутствует",
    429: "Лимит технического ключа: 120 запросов в минуту",
    503: "HTTPS или источник данных недоступен",
}


class Error(BaseModel):
    detail: str


def errors():
    return {code: {"model": Error, "description": title,
                   "content": {"application/json": {"example": {"detail": detail}}}}
            for (code, title), detail in zip(ERRORS.items(), (
                "Technical key required", "Scope not granted", "Resource not supported",
                "Technical API rate limit", "Source unavailable",
            ), strict=True)}


class PrivateApiRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def bounded(request):
            try:
                response = await handler(request)
            except RequestValidationError as exc:
                response = await request_validation_exception_handler(request, exc)
            except SQLAlchemyError:
                raise HTTPException(503, "Source unavailable", headers=PRIVATE) from None
            response.headers.update(PRIVATE)
            return response
        return bounded


api = APIRouter(prefix=BASE, responses=errors(), route_class=PrivateApiRoute)
pages = APIRouter(include_in_schema=False, route_class=PrivateApiRoute)


def access(scope):
    """Header presence selects machine auth exclusively, even with a browser session."""
    check_key = permit(scope)

    def authorize(request: Request,
                  credential: Annotated[HTTPAuthorizationCredentials | None, Security(bearer)]):
        try:
            headers = request.headers.getlist("authorization")
            if headers:
                if len(headers) != 1 or credential is None or credential.scheme.lower() != "bearer":
                    raise HTTPException(401, "Technical key required", headers={"WWW-Authenticate": "Bearer"})
                check_key(request, credential)
            else:
                with session_factory()() as db:
                    authorized(db, request)
        except HTTPException as exc:
            raise HTTPException(exc.status_code, exc.detail, headers={**(exc.headers or {}), **PRIVATE, **({"Retry-After": "60"} if exc.status_code == 429 else {})}) from None
    return Depends(authorize)


def require_resource(bot_id, resource=None):
    if bot_id not in KEYS or (resource and resource not in FACETS[bot_id]):
        raise HTTPException(404, "Resource not supported", headers=PRIVATE)


def output(response, value):
    response.headers.update(PRIVATE)
    return value


class Resource(BaseModel):
    name: str = Field(description="Идентификатор возможности.")
    href: str = Field(description="Относительный GET-маршрут.")
    scope: str = Field(description="Необходимое разрешение технического аккаунта.")


class Bot(BaseModel):
    id: str
    title: str
    telegram_username: str
    delivery_mode: Literal["polling", "webhook"]
    resources: list[Resource]


class Registry(BaseModel):
    bots: list[Bot]
    total: int = Field(ge=0, description="Число зарегистрированных собственных ботов. Реестр не включает клиентов.")


def card(key):
    entry = directory.REGISTRY.get(key)
    return Bot(
        id=key, title=entry.title if entry else "Web_FactoryBot",
        telegram_username=entry.telegram_username if entry else graphs.SUPPORT_CONFIRMATION.username,
        delivery_mode="polling" if entry else "webhook",
        resources=[Resource(name=name, href=f"{BASE}/{key}/{name}", scope=SCOPES[name]) for name in FACETS[key]],
    )


def example(value, summary="Пример ответа"):
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    return {200: {"description": "Успешное чтение", "content": {
        "application/json": {"examples": {"sample": {"summary": summary, "value": value}}}}}}


@api.get("", response_model=Registry, dependencies=[access("bots:registry")], tags=[TAGS[0]["name"]],
         summary="Список собственных ботов", operation_id="listOwnedBots",
         description="Начальная точка интеграции. Используйте resources[].href и scope, а не угадывайте маршрут. "
                     "Фиксированные три собственных бота; без клиентских ботов и без пагинации.",
         responses=example(Registry(bots=[card(key) for key in KEYS], total=len(KEYS))))
def registry(response: Response):
    return output(response, Registry(bots=[card(key) for key in KEYS], total=len(KEYS)))


@api.get("/{bot_id}", response_model=Bot, dependencies=[access("bots:registry")], tags=[TAGS[0]["name"]],
         summary="Карточка и возможности бота", operation_id="getOwnedBot",
         description="Перечень реально подключенных ресурсов. Список не означает, что источник уже настроен.",
         responses=example(card("food_porn")))
def registration(response: Response, bot_id: BotId):
    require_resource(bot_id)
    return output(response, card(bot_id))


class Health(BaseModel):
    bot_id: str
    state: Literal["fresh", "stale", "awaiting_signal", "unconfigured", "unavailable", "degraded", "not_instrumented"]
    observed_at: datetime | None = Field(description="UTC, null если сигнал отсутствует.")
    telemetry_source: Literal["signed_heartbeat", "numerology_pulse", "none"]
    stale_after_seconds: int | None = Field(description="Порог устаревания, null если канал не инструментирован.")
    telegram_id: int | None


@api.get("/{bot_id}/health", response_model=Health, dependencies=[access("bots:registry")], tags=[TAGS[1]["name"]],
         summary="Состояние последнего сигнала", operation_id="getBotHealth",
         description="Для мониторинга: fresh означает свежий полученный сигнал, а не успешный заказ. "
                     "not_instrumented — Web_FactoryBot не имеет независимого heartbeat. Не трактуйте как отказ.",
         responses=example(Health(bot_id="food_porn", state="fresh", observed_at="2026-12-28T10:00:00Z",
                                  telemetry_source="signed_heartbeat", stale_after_seconds=300, telegram_id=123456789)))
def health(response: Response, bot_id: BotId):
    require_resource(bot_id, "health")
    if bot_id == "web_factory":
        result = Health(bot_id=bot_id, state="not_instrumented", observed_at=None, telemetry_source="none",
                        stale_after_seconds=None, telegram_id=None)
    else:
        with session_factory()() as db:
            bot, value = identity(db, directory.REGISTRY[bot_id])
        result = Health(bot_id=bot_id, state=value.state, telegram_id=bot.telegram_id,
                        observed_at=value.last_signal_utc.replace(" ", "T", 1).replace(" UTC", "Z")
                        if value.last_signal_utc else None,
                        telemetry_source="signed_heartbeat" if bot_id == "food_porn" else "numerology_pulse",
                        stale_after_seconds=int(fleet_direct.STALE_AFTER.total_seconds()) if bot_id == "food_porn"
                        else numerologics_monitor.STALE_AFTER_SECONDS)
    return output(response, result)


class Window(BaseModel):
    start: datetime = Field(description="Начало UTC включительно.")
    end: datetime = Field(description="Конец UTC исключительно.")


class OrderMetrics(directory.BotStats):
    bot_id: Literal["food_porn"] = "food_porn"
    current_window: Window | None = None
    previous_window: Window | None = None


def with_windows(data):
    result = OrderMetrics(**data.model_dump())
    if end := result.generated_at:
        step = timedelta(days=result.days)
        result.current_window = Window(start=end-step, end=end)
        result.previous_window = Window(start=end-step*2, end=end-step)
    return result


class DayWindow(IntEnum):
    week = 7
    month = 30
    quarter = 90


Days = Annotated[DayWindow, Query(description="Длина каждого из двух окон: 7, 30 или 90 дней.", examples=[30])]


@api.get("/{bot_id}/order-metrics", response_model=OrderMetrics, dependencies=[access("bots:metrics")],
         tags=[TAGS[1]["name"]], summary="Заказы меню и коллажей: сравнение периодов", operation_id="getOrderMetrics",
         description="Только Food_Porn. Используйте для дашборда конверсии и количества оплат. "
                     "paid_cash и paid_stars — количество транзакций, не денежные суммы. "
                     "При отсутствии источника state=unavailable/unconfigured и показатели null. Little Legend не входит.",
         responses=example(with_windows(FRESH), "Два непересекающихся окна; ноль — подтверждённое отсутствие событий"))
def order_metrics(response: Response, bot_id: BotId, days: Days = DayWindow.month):
    require_resource(bot_id, "order-metrics")
    return output(response, with_windows(stats_for(directory.FOOD, int(days))))


class SupportCounts(BaseModel):
    cases: int = Field(ge=0, description="Уникальные заявки от зарегистрированных и незарегистрированных клиентов.")
    tickets: int = Field(ge=0, description="Заявки, связанные с тикетом поддержки.")
    leads: int = Field(ge=0, description="Заявки, связанные с лидом.")
    answered: int = Field(ge=0, description="Из заявок когорты: первый ответ оператора уже зафиксирован.")


class SupportMetrics(BaseModel):
    state: Literal["known", "unconfigured"]
    days: DayWindow
    current_window: Window
    previous_window: Window
    current: SupportCounts | None
    previous: SupportCounts | None


@api.get("/{bot_id}/support-metrics", response_model=SupportMetrics, dependencies=[access("bots:metrics")],
         tags=[TAGS[1]["name"]], summary="Заявки Web_FactoryBot: сравнение периодов", operation_id="getSupportMetrics",
         description="Когорты заявок текущего настроенного бота по дате создания. answered измеряется на момент "
                     "запроса, не на конец исторического окна; это не SLA. Без ID заявки, контактов и переписки.",
         responses=example(SupportMetrics(state="known", days=7,
             current_window=Window(start="2026-12-21T10:00:00Z", end="2026-12-28T10:00:00Z"),
             previous_window=Window(start="2026-12-14T10:00:00Z", end="2026-12-21T10:00:00Z"),
             current=SupportCounts(cases=12, tickets=7, leads=5, answered=9),
             previous=SupportCounts(cases=9, tickets=5, leads=4, answered=6))))
def support_metrics(response: Response, bot_id: BotId, days: Days = DayWindow.month):
    require_resource(bot_id, "support-metrics")
    end = datetime.now(UTC)
    delta = timedelta(days=int(days))
    current = Window(start=end-delta, end=end)
    previous = Window(start=end-delta*2, end=end-delta)
    token = studio_token()
    if not token:
        return output(response, SupportMetrics(state="unconfigured", days=days, current_window=current,
                                               previous_window=previous, current=None, previous=None))
    target = token.split(":", 1)[0]
    with session_factory()() as db:
        def counts(window):
            total, tickets, leads, answered = db.execute(select(
                func.count(TelegramCase.id), func.count(TelegramCase.ticket_id),
                func.count(TelegramCase.lead_id), func.count(TelegramCase.first_reply_at),
            ).where(TelegramCase.bot_id == target, TelegramCase.created_at >= window.start.replace(tzinfo=None),
                    TelegramCase.created_at < window.end.replace(tzinfo=None))).one()
            return SupportCounts(cases=total, tickets=tickets, leads=leads, answered=answered)
        result = SupportMetrics(state="known", days=days, current_window=current, previous_window=previous,
                                current=counts(current), previous=counts(previous))
    return output(response, result)


class PdfMetrics(BaseModel):
    state: Literal["fresh", "stale", "awaiting_signal", "unconfigured", "unavailable", "degraded"]
    observed_at: datetime | None
    delivered: int | None = Field(ge=0, description="Выданные PDF с запуска текущего процесса; не за период.")
    failed: int | None = Field(ge=0, description="Сбои выдачи PDF с запуска текущего процесса.")
    counter_scope: Literal["current_process"] = "current_process"


@api.get("/{bot_id}/pdf-metrics", response_model=PdfMetrics, dependencies=[access("bots:metrics")],
         tags=[TAGS[1]["name"]], summary="Выдача PDF NumerologicsBot", operation_id="getPdfMetrics",
         description="Только NumerologicsBot. Счётчики сбрасываются при перезапуске; не храните их как продажи. "
                     "Устаревший снимок сохраняет последние значения, но не подтверждает текущую работоспособность.",
         responses=example(PdfMetrics(state="fresh", observed_at="2026-12-28T10:00:00Z", delivered=12, failed=1)))
def pdf_metrics(response: Response, bot_id: BotId):
    require_resource(bot_id, "pdf-metrics")
    pulse = numerologics_monitor.snapshot()
    return output(response, PdfMetrics(state=pulse.state,
        observed_at=pulse.last_seen.replace(" ", "T", 1).replace(" UTC", "Z") if pulse.last_seen else None,
        delivered=pulse.pdf_delivered, failed=pulse.pdf_failed))


class Build(BaseModel):
    state: Literal["known", "unconfigured", "unavailable"]
    observed_at: datetime | None = None
    git_sha: str | None = None
    deployment_id: str | None = None
    menus_created_7d: int | None = None
    menus_ready_7d: int | None = None


@api.get("/{bot_id}/build", response_model=Build, dependencies=[access("bots:metrics")], tags=[TAGS[1]["name"]],
         summary="Наблюдаемая сборка Food_Porn", operation_id="getBotBuild",
         description="Проверка версии, которую сообщил адаптер Food_Porn, а не актуального состояния Railway. "
                     "Отсутствующие сведения null; секреты, контакты и сырые отчёты исключены.",
         responses=example(Build(state="known", observed_at="2026-12-28T10:00:00Z", git_sha="a"*40,
                                  deployment_id="11111111-1111-4111-8111-111111111111",
                                  menus_created_7d=12, menus_ready_7d=7)))
def build(response: Response, bot_id: BotId):
    require_resource(bot_id, "build")
    data = bot_passport.food_telemetry()
    deployment, menus = data.get("build"), data.get("menus") or {}
    return output(response, Build(state=data["state"], observed_at=datetime.strptime(data["seen"], "%d.%m.%Y %H:%M:%S UTC").replace(tzinfo=UTC) if data.get("seen") else None,
        git_sha=deployment.sha if deployment else None, deployment_id=deployment.deployment_id if deployment else None,
        menus_created_7d=menus.get("created"), menus_ready_7d=menus.get("ready")))


class Receipt(BaseModel):
    state: Literal["confirmed", "different", "stale", "unreported", "not_instrumented"]
    version: int | None = None
    observed_at: datetime | None = None


class Scenario(BaseModel):
    key: str
    title: str
    adapter: str
    active_version: int = Field(ge=0, description="0 — базовый встроенный граф; положительные — опубликованные версии.")
    receipt: Receipt
    href: str = Field(description="GET опубликованного сценария.")


class Scenarios(BaseModel):
    items: list[Scenario]


def scenario(db, binding):
    state = graphs.get_state(db, binding)
    signal = (fleet_direct.menu_receipt(db, state["active"], storefront=binding == graphs.FOOD_STOREFRONT)
              if binding.bot == "food_porn" else {"state": "not_instrumented"})
    seen = signal.get("seen")
    return Scenario(key=binding.key, title=binding.title, adapter=binding.adapter, active_version=state["active"],
                    receipt=Receipt(state=signal["state"], version=signal.get("version"),
                                    observed_at=datetime.fromtimestamp(seen, UTC) if seen else None),
                    href=f"{BASE}/{binding.bot}/scenarios/{binding.key}")


def scenario_example(binding):
    return Scenario(key=binding.key, title=binding.title, adapter=binding.adapter, active_version=0,
                    receipt=Receipt(state="unreported" if binding.bot == "food_porn" else "not_instrumented"),
                    href=f"{BASE}/{binding.bot}/scenarios/{binding.key}")


@api.get("/{bot_id}/scenarios", response_model=Scenarios, dependencies=[access("bots:configuration")],
         tags=[TAGS[2]["name"]], summary="Опубликованные сценарии и подтверждения", operation_id="listBotScenarios",
         description="Food_Porn: меню и витрина; Web_FactoryBot: подтверждение заявки. "
                     "Сверяйте active_version с receipt.version перед выводом о применении.",
         responses=example(Scenarios(items=[scenario_example(graphs.FOOD_MENU), scenario_example(graphs.FOOD_STOREFRONT)])))
def scenarios(response: Response, bot_id: BotId):
    require_resource(bot_id, "scenarios")
    with session_factory()() as db:
        result = Scenarios(items=[scenario(db, b) for b in graphs.BINDINGS.values() if b.bot == bot_id])
    return output(response, result)


class ScenarioDetail(Scenario):
    graph: Canvas = Field(description="Активный граф блоков и связей, без черновика. Версия 0 — базовый граф.")


@api.get("/{bot_id}/scenarios/{scenario_id}", response_model=ScenarioDetail,
         dependencies=[access("bots:configuration")], tags=[TAGS[2]["name"]],
         summary="Прочитать активный граф сценария", operation_id="getBotScenario",
         description="Используйте key из списка сценариев. Граф базовой версии отражает исходный контракт редактора, "
                     "а не все обработчики Telegram. Никаких действий или отправок не выполняется.",
         responses=example(ScenarioDetail(**scenario_example(graphs.FOOD_MENU).model_dump(),
                                         graph=graphs.source_canvas(graphs.FOOD_MENU))))
def scenario_detail(response: Response, bot_id: BotId,
                    scenario_id: Annotated[str, Path(max_length=80, examples=["food-porn-menu-steps"])]):
    require_resource(bot_id, "scenarios")
    binding = graphs.BINDINGS.get(scenario_id)
    if binding is None or binding.bot != bot_id:
        raise HTTPException(404, "Resource not supported", headers=PRIVATE)
    with session_factory()() as db:
        value = scenario(db, binding)
        result = ScenarioDetail(**value.model_dump(), graph=graphs.version_canvas(db, binding, value.active_version))
    return output(response, result)


class ScenarioPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    graph: Canvas = Field(description="Предлагаемый граф, полученный через GET или отредактированный локально.")


class TraceStep(BaseModel):
    node: str
    target: str | None = None
    port: str | None = None
    output: dict[str, str]


class ScenarioPreview(BaseModel):
    status: Literal["completed"]
    external_calls: Literal[False]
    reply: str
    trace: list[TraceStep]
    branches: dict[str, list[TraceStep]] | None = None


DEMO_GRAPH = graphs.source_canvas(graphs.SUPPORT_CONFIRMATION)
DEMO_PREVIEW = ScenarioPreview(**graphs.preview(graphs.SUPPORT_CONFIRMATION, DEMO_GRAPH, "Ответим в рабочее время."))


@api.post("/{bot_id}/scenarios/{scenario_id}/preview", response_model=ScenarioPreview,
          dependencies=[access("bots:configuration")], tags=[TAGS[2]["name"]],
          summary="Проверить и проиграть граф без публикации", operation_id="previewBotScenario",
          description="Передайте graph из GET сценария или измените его. Выполняется тот же компилятор, "
                      "что и в редакторе; ответ содержит трассу и тестовый текст. 422 — несовместимый граф. "
                      "Не сохраняет черновик, не публикует граф, не отправляет сообщения.",
          responses=example(DEMO_PREVIEW))
def preview_scenario(response: Response, bot_id: BotId,
                     scenario_id: Annotated[str, Path(max_length=80, examples=["web-factory-confirmation"])],
                     payload: Annotated[ScenarioPreviewRequest, Field(description="Только синтетические данные")]):
    require_resource(bot_id, "scenarios")
    binding = graphs.BINDINGS.get(scenario_id)
    if binding is None or binding.bot != bot_id:
        raise HTTPException(404, "Resource not supported", headers=PRIVATE)
    try:
        result = graphs.preview(binding, payload.graph, "Ответим в рабочее время.")
    except ValueError as exc:
        raise HTTPException(422, str(exc), headers=PRIVATE) from None
    return output(response, ScenarioPreview(**result))


class ReleaseStatus(BaseModel):
    active_version: int = Field(ge=0, description="0 — локальные значения бота.")
    confirmed: bool = Field(description="Бот подтвердил точную выбранную версию и хеш свежей квитанцией.")
    receipt_fresh: bool
    last_received_version: int | None
    last_received_at: datetime | None


def release(db, wire):
    now = int(datetime.now(UTC).timestamp())
    active, content = store.active_payload(db, spec=wire.spec)
    delivery = control_delivery(db, now, wire)
    result = ReleaseStatus(active_version=active, confirmed=delivery["confirmed"],
        receipt_fresh=delivery["ready"], last_received_version=delivery["received"],
        last_received_at=datetime.fromtimestamp(delivery["seen"], UTC) if delivery["seen"] is not None else None)
    return result, content, delivery["inventory"]


EMPTY_RELEASE = ReleaseStatus(active_version=0, confirmed=False, receipt_fresh=False,
                              last_received_version=None, last_received_at=None)


PresentationCopy = create_model(
    "PresentationCopy", __config__=ConfigDict(extra="forbid"),
    **{key: (str, Field(max_length=limit, description="Переопределение; пусто — локальное значение."))
       for key, limit in PRESENTATION_FIELDS.items()},
)


class PresentationLocales(BaseModel):
    ru: PresentationCopy
    uk: PresentationCopy
    en: PresentationCopy


class Presentation(BaseModel):
    release: ReleaseStatus
    locales: PresentationLocales = Field(
        description="Опубликованные переопределения текста. Пустая строка — локальный текст бота, не пустая кнопка.")
    bold_headline: bool
    wayforpay_first: bool
    providers: dict[str, Literal["configured", "test", "missing", "unknown", "local"]] = Field(
        description="Локальная инвентаризация адаптера. configured не подтверждает реальную оплату.")


@api.get("/{bot_id}/presentation", response_model=Presentation, dependencies=[access("bots:configuration")],
         tags=[TAGS[2]["name"]], summary="Опубликованный контент Telegram и признаки оплаты", operation_id="getBotPresentation",
         description="Food_Porn, три локали. Не возвращает токены, черновики и сведения клиента.",
         responses=example(Presentation(release=EMPTY_RELEASE, **PRESENTATION_WIRE.spec.blank(),
                                        providers=PRESENTATION_WIRE.empty_inventory())))
def presentation(response: Response, bot_id: BotId):
    require_resource(bot_id, "presentation")
    with session_factory()() as db:
        status, content, inventory = release(db, PRESENTATION_WIRE)
    return output(response, Presentation(release=status, **content, providers=inventory))


class ChannelCopy(BaseModel):
    welcome: str
    cta: str


class ChannelSettings(BaseModel):
    fallback: Literal["ru", "uk", "en"]
    locales: dict[Literal["ru", "uk", "en"], ChannelCopy]


class ChannelActivity(BaseModel):
    state: Literal["unknown", "accepted", "handled", "error"]
    at: int | None = Field(description="Unix UTC секунды, null если нет наблюдения.")


class ChannelInventory(BaseModel):
    checks: dict[str, bool | None] = Field(description="Локальные проверки настроек. null — неизвестно, не ошибка.")
    activity: ChannelActivity


class Channels(BaseModel):
    release: ReleaseStatus
    channels: dict[str, ChannelSettings]
    suppress_whatsapp_preview: bool
    inventory: dict[str, ChannelInventory]


@api.get("/{bot_id}/channels", response_model=Channels, dependencies=[access("bots:configuration")],
         tags=[TAGS[2]["name"]], summary="Шесть каналов Food_Porn: контент и готовность", operation_id="getBotChannels",
         description="Локальные параметры и последнее наблюдение; не доказывает подключение у внешнего провайдера. "
                     "Telegram описан в presentation. Сообщения не отправляются.",
         responses=example(Channels(release=EMPTY_RELEASE, **CHANNEL_WIRE.spec.blank(),
                                   inventory=CHANNEL_WIRE.empty_inventory())))
def channels(response: Response, bot_id: BotId):
    require_resource(bot_id, "channels")
    with session_factory()() as db:
        status, content, inventory = release(db, CHANNEL_WIRE)
    return output(response, Channels(release=status, **content, inventory=inventory))


class MenuPolicy(BaseModel):
    mode: Literal["local", "override", "pause"]
    price_uah: str | None = Field(description="Точная десятичная строка UAH; задана только в override.")
    currency: Literal["UAH"] = "UAH"


class Commerce(BaseModel):
    release: ReleaseStatus
    menu_wayforpay: MenuPolicy
    opted_in: bool
    gateway: Literal["unknown", "missing", "test", "configured"]
    default_uah: str | None = Field(description="Локальная цена из свежей квитанции, если известна.")
    applies_to: Literal["new_menu_invoices_only"] = "new_menu_invoices_only"


@api.get("/{bot_id}/commerce", response_model=Commerce, dependencies=[access("bots:commerce")],
         tags=[TAGS[3]["name"]], summary="Политика новых счетов за меню", operation_id="getMenuCommercePolicy",
         description="Food_Porn: только новые счета Menu WayForPay. override не равен применению: "
                     "проверьте opted_in, gateway и release.confirmed. Не охватывает коллажи, книги, Stars и оплаченные счета.",
         responses=example(Commerce(release=EMPTY_RELEASE, **COMMERCE_WIRE.spec.blank(),
                                    **COMMERCE_WIRE.empty_inventory())))
def commerce(response: Response, bot_id: BotId):
    require_resource(bot_id, "commerce")
    with session_factory()() as db:
        status, content, inventory = release(db, COMMERCE_WIRE)
    return output(response, Commerce(release=status, **content, **inventory))


class PdfPricing(numerologics_pricing.PricingConfig):
    revision: int = Field(ge=0)
    adapter_configured: bool = Field(description="Ключ адаптера задан, но применение тарифа ботом не подтверждено.")
    runtime_confirmation: Literal["not_available"] = "not_available"


@api.get("/{bot_id}/pdf-pricing", response_model=PdfPricing, dependencies=[access("bots:commerce")],
         tags=[TAGS[3]["name"]], summary="Тариф PDF NumerologicsBot в Telegram Stars", operation_id="getPdfPricing",
         description="enabled=false означает бесплатную выдачу независимо от amount; amount — целые Stars (XTR). "
                     "Это выбранная политика, а не фактическая оплата или цена портала.",
         responses=example(PdfPricing(enabled=False, amount=10, revision=0, adapter_configured=False)))
def pdf_pricing(response: Response, bot_id: BotId):
    require_resource(bot_id, "pdf-pricing")
    with session_factory()() as db:
        config, revision = numerologics_pricing.current(db)
    return output(response, PdfPricing(**config.model_dump(), revision=revision,
                                       adapter_configured=numerologics_pricing.token_configured()))


@lru_cache(maxsize=1)
def schema():
    result = get_openapi(title="OmniFactory · API ботов", version="2.0.0", routes=api.routes, tags=TAGS,
        description="Рабочий контракт чтения собственных ботов. В браузере — сессия оператора; "
                    "в Python/cURL — отдельный технический Bearer-ключ с нужными правами. "
                    "Все примеры синтетические. Изменения, отправка сообщений, платежи и внутренние HMAC-маршруты "
                    "сознательно отделены; v1 сохраняется для совместимости.")
    result["components"]["securitySchemes"]["OperatorSession"] = {
        "type": "apiKey", "in": "cookie", "name": SESSION_COOKIE,
        "description": "Войдите в OmniFactory. Swagger автоматически использует сессию.",
    }
    for path, entry in result["paths"].items():
        for method, op in entry.items():
            op["security"] = [{"OmniTechnicalBearer": []}, {"OperatorSession": []}]
            resource = path.rsplit("/", 1)[-1]
            scope = ("bots:configuration" if "{scenario_id}" in path else SCOPES.get(resource, "bots:registry"))
            bot = "web_factory" if method == "post" or resource == "support-metrics" else "numerologicsbot" if resource.startswith("pdf-") else "food_porn"
            concrete = path.replace("{bot_id}", bot).replace(
                "{scenario_id}", "web-factory-confirmation" if method == "post" else "food-porn-menu-steps")
            allowed = [key for key in KEYS if resource in FACETS[key]]
            if "{scenario_id}" in path:
                allowed = ["food_porn", "web_factory"]
            for param in op.get("parameters", []):
                if param["name"] == "bot_id":
                    param["schema"]["examples"] = [bot]
                    param["example"] = bot
                    param["description"] += " Допустимые боты: " + ", ".join(allowed or KEYS) + "."
                elif param["name"] == "scenario_id":
                    param["example"] = "web-factory-confirmation" if method == "post" else "food-porn-menu-steps"
                    param["schema"]["examples"] = [param["example"]]
                elif param["name"] == "days":
                    param["example"] = 30
            if "{bot_id}" in path:
                op["description"] += "\n\n**Откуда взять bot_id:** GET /api/v2/bots → bots[].id. Выбирайте ресурс из resources[].href."
            if "{scenario_id}" in path:
                op["description"] += "\n\n**Откуда взять scenario_id:** GET /api/v2/bots/{bot_id}/scenarios → items[].key. bot_id и scenario_id должны относиться к одному боту."
            cmd = f'curl -H "Authorization: Bearer $OMNI_API_KEY" "https://omnifactory.up.railway.app{concrete}"'
            if method == "post":
                body = {"graph": DEMO_GRAPH.model_dump(mode="json")}
                op["requestBody"]["content"]["application/json"]["examples"] = {
                    "confirmation": {"summary": "Демо-граф поддержки", "value": body}}
                cmd = ('curl -X POST -H "Authorization: Bearer $OMNI_API_KEY" '
                       '-H "Content-Type: application/json" '
                       f"--data-binary '{json.dumps(body, ensure_ascii=False)}' "
                       f'"https://omnifactory.up.railway.app{concrete}"')
            op["description"] += f"\n\n**Право:** `{scope}`.\n\nПример запроса:\n```bash\n{cmd}\n```"
            op["responses"]["200"]["headers"] = {
                "Cache-Control": {"schema": {"type": "string", "example": "private, no-store"}},
                "Vary": {"schema": {"type": "string", "example": "Authorization, Cookie"}},
            }
            op["responses"]["429"]["headers"] = {"Retry-After": {
                "description": "Подождите указанное число секунд.", "schema": {"type": "integer", "example": 60}}}
            if path == BASE:
                op["responses"].pop("404", None)
            if "422" in op["responses"]:
                op["responses"]["422"]["description"] = "Неверные параметры запроса или несовместимый граф."
                if method == "post":
                    op["responses"]["422"]["content"]["application/json"]["schema"] = {
                        "anyOf": [{"$ref": "#/components/schemas/HTTPValidationError"}, {"$ref": "#/components/schemas/Error"}]}
    # Links follow the contract, not a guessed identifier. For preview the
    # consumer must explicitly wrap the returned graph in the request object.
    result["paths"][BASE + "/{bot_id}/scenarios/{scenario_id}"]["get"]["responses"]["200"]["links"] = {
        "PreviewActiveGraph": {
            "operationId": "previewBotScenario",
            "parameters": {"bot_id": "$request.path.bot_id", "scenario_id": "$response.body#/key"},
            "description": "Передайте graph из ответа в JSON-объекте {graph: …}. Проверка ничего не публикует.",
        }
    }
    result["paths"][BASE + "/{bot_id}"]["get"]["responses"]["200"]["links"] = {
        "ReadHealth": {
            "operationId": "getBotHealth", "parameters": {"bot_id": "$response.body#/id"},
            "description": "Получить последнее наблюдение для выбранного бота.",
        }
    }
    # FastAPI's OpenAPI encoder excludes null recursively, even inside example
    # objects. Restore the original validated examples (null is meaningful).
    for route in api.routes:
        op = result["paths"][route.path][next(iter(route.methods)).lower()]
        for code, response in route.responses.items():
            if examples := response.get("content", {}).get("application/json", {}).get("examples"):
                op["responses"][str(code)]["content"]["application/json"]["examples"] = examples
    return describe_transport(describe_models(result))


@pages.get(DOCS, dependencies=[access("bots:registry")])
def openapi():
    return JSONResponse(schema(), headers=PRIVATE)
