"""Explicit first-party registry. No observed/client entries or secret values."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from portal import bot_passport, fleet_direct

DayWindow = Literal["7", "30", "90"]
LogLevel = Literal["INFO", "WARNING", "ERROR"]
LOG_LEVELS = ("INFO", "WARNING", "ERROR")


class RailwayTarget(BaseModel):
    project_id: str = Field(description="UUID целевого проекта Railway.")
    environment_id: str = Field(description="UUID окружения внутри проекта. Не выбирается вызывающим.")
    service_id: str = Field(description="UUID сервиса бота. Это приложение бота, не база данных.")
    environment: Literal["production"] = Field(
        default="production", description="Имя окружения, к которому привязан бот.",
    )


class RegisteredBot(BaseModel):
    id: str = Field(description="Стабильный ключ OmniFactory для подстановки в bot_id.", examples=["food_porn"])
    title: str = Field(description="Отображаемое название бота.", examples=["Food_Porn"])
    owner: Literal["OmniFactory"] = Field(default="OmniFactory", description="Собственный бот платформы.")
    telegram_username: str = Field(description="Имя Telegram из регистрации, без начального @.")
    telegram_id: int | None = Field(
        default=None, description="Числовой идентификатор из подтверждённого сигнала. null, если сигнал не получен.",
    )
    delivery_mode: Literal["polling"] = Field(default="polling", description="Как процесс бота получает события Telegram.")
    repository: str = Field(description="Ссылка на исходный репозиторий; GitHub-права не меняются.")
    public_origin: str | None = Field(description="Базовый HTTPS-адрес приложения; null у сервиса без домена.")
    railway: RailwayTarget = Field(description="Привязка к Railway. Только идентификаторы, без переменных и секретов.")


FOOD_TARGET = RailwayTarget(
    project_id="2bfc3b91-9f9d-411b-ae91-97ad062b77bc",
    environment_id="28f96361-d5ce-41c2-8e7b-0e7151d3a160",
    service_id="98e015e2-408f-4dd8-af5c-1e082fb4cb7a",
)
FOOD = RegisteredBot(
    id=fleet_direct.BOT_KEY,
    title="Food_Porn",
    telegram_username=fleet_direct.USERNAME,
    repository=bot_passport.FOOD_REPO,
    public_origin=bot_passport.FOOD_ORIGIN,
    railway=FOOD_TARGET,
)
NUMEROLOGICS = RegisteredBot(
    id="numerologicsbot",
    title="NumerologicsBot",
    telegram_username="NumerologicsBot",
    repository="https://github.com/BondarevEugene/numerology_project",
    public_origin=None,
    railway=RailwayTarget(
        project_id="6fcc8700-232c-4077-8ef9-d53393356d03",
        environment_id="e52f898a-7c63-4885-b73f-fa9349c6d105",
        service_id="8783938c-d74b-484a-9e39-fef4fb443929",
    ),
)
REGISTRY = {FOOD.id: FOOD, NUMEROLOGICS.id: NUMEROLOGICS}


class RegistryResponse(BaseModel):
    bots: list[RegisteredBot] = Field(description="Собственные боты пилотного реестра. Клиентские не включены.")


class BotHealth(BaseModel):
    state: Literal["fresh", "stale", "awaiting_signal", "unconfigured", "unavailable", "degraded"] = Field(
        description=(
            "fresh — свежий сигнал; stale — срок истёк (Food_Porn: 5 минут; NumerologicsBot: 3 минуты); "
            "awaiting_signal — первый сигнал не поступил; unconfigured — источник не подключён; "
            "unavailable — сигнал нельзя проверить; degraded — сообщена проблема с Telegram."
        )
    )
    last_signal_utc: str | None = Field(
        default=None, description="Момент последнего подтверждённого сигнала в UTC или null.",
        examples=["2026-12-19 10:25:00 UTC"],
    )
    selected_graph_version: int | None = Field(description="0 — встроенный сценарий; null — управление не подключено.")
    confirmed_graph_version: int | None = Field(
        default=None, description="Версия, если получено свежее подтверждение именно выбранного графа.",
    )
    receipt_state: Literal["confirmed", "different", "stale", "unreported"] = Field(
        description=(
            "confirmed — бот подтвердил выбранную версию; different — другую версию; "
            "stale — подтверждение истекло; unreported — подтверждения нет."
        )
    )


class ProductCounts(BaseModel):
    created: int = Field(description="Записи заказов, созданные в интервале, включая черновики.")
    draft: int = Field(description="Не дошли до коммерческого этапа на момент среза.")
    commercial: int = Field(description="Коммерческие заказы когорты, без VIP, черновиков и неизвестного провайдера.")
    converted: int = Field(description="Коммерческие заказы этой когорты, оплаченные до конца её интервала.")
    vip: int = Field(description="Бесплатные и VIP-заказы среди созданных в интервале.")
    unclassified: int = Field(description="Оплаченные записи с нераспознанным провайдером среди созданных.")
    paid_cash: int = Field(description="Количество денежных оплат по фактической дате оплаты, не сумма денег.")
    paid_stars: int = Field(description="Количество оплат Telegram Stars по фактической дате, не число Stars.")
    conversion_pct: float | None = Field(description="converted ÷ commercial × 100. null при нулевом знаменателе.")


class ProductMetrics(BaseModel):
    menu: ProductCounts = Field(description="Показатели заказов меню.")
    gift: ProductCounts = Field(description="Показатели коллажей Mini CRM. Little Legend и видео не входят.")


class BotStats(BaseModel):
    state: Literal["fresh", "unconfigured", "unavailable"] = Field(
        description="fresh — принят свежий снимок; unconfigured — нет настройки; unavailable — снимок не получен."
    )
    days: int = Field(description="Длительность каждого из двух сравниваемых окон в днях.", examples=[30])
    generated_at: datetime | None = Field(default=None, description="Время формирования свежего снимка в UTC.")
    current: ProductMetrics | None = Field(default=None, description="Текущее скользящее окно UTC, либо null.")
    previous: ProductMetrics | None = Field(
        default=None, description="Равный предыдущий интервал без пересечения с текущим, либо null.",
    )
    unfinished_menus: dict[str, int] | None = Field(
        default=None, description="Текущий остаток меню без черновиков: wait_payment, production, print, failed.",
    )
    incidents: dict[str, int] | None = Field(
        default=None, description=(
            "Сигналы сейчас: wayforpay_overdue, gift_delivery_error, book_delivery_review, menu_failed_7d. "
            "Сигналы могут пересекаться, их нельзя суммировать."
        ),
    )


class RailwayPreview(BaseModel):
    target: RailwayTarget = Field(description="Закреплённый сервис, для которого сформирован план.")
    variable: Literal["LOG_LEVEL"] = Field(default="LOG_LEVEL", description="Единственная настройка пилота.")
    proposed: LogLevel = Field(description="Уровень, который был бы передан в конфигурацию.")
    current: None = Field(default=None, description="Текущее значение не запрашивается; null не означает «не задано».")
    requires_deploy: Literal[True] = Field(default=True, description="Для фактического применения понадобится деплой.")
    applied: Literal[False] = Field(default=False, description="План ничего не изменил и не запустил.")


def health(bot, registration):
    observation = registration["observation"]
    state = (
        {
            "Сигнал получен": "fresh",
            "Сигнал устарел": "stale",
            "Первый сигнал ещё не получен": "awaiting_signal",
        }.get(observation.status, "unavailable")
        if observation else "unconfigured"
    )
    receipt = registration["receipt"] or {}
    receipt_state = receipt.get("state", "unreported")
    return bot.model_copy(update={"telegram_id": observation.telegram_id if observation else None}), BotHealth(
        state=state,
        last_signal_utc=observation.heartbeat_utc or None if observation else None,
        selected_graph_version=registration["active"],
        confirmed_graph_version=receipt.get("version") if receipt_state == "confirmed" else None,
        receipt_state=receipt_state,
    )
