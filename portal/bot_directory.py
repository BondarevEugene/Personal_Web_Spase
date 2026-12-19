"""Explicit first-party registry. No observed/client entries or secret values."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from portal import bot_passport, fleet_direct

DayWindow = Literal["7", "30", "90"]
LogLevel = Literal["INFO", "WARNING", "ERROR"]
LOG_LEVELS = ("INFO", "WARNING", "ERROR")


class RailwayTarget(BaseModel):
    project_id: str
    environment_id: str
    service_id: str
    environment: Literal["production"] = "production"


class RegisteredBot(BaseModel):
    id: str
    title: str
    owner: Literal["OmniFactory"] = "OmniFactory"
    telegram_username: str
    telegram_id: int | None = None
    delivery_mode: Literal["polling"] = "polling"
    repository: str
    public_origin: str
    railway: RailwayTarget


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
REGISTRY = {FOOD.id: FOOD}


class RegistryResponse(BaseModel):
    bots: list[RegisteredBot]


class BotHealth(BaseModel):
    state: Literal["fresh", "stale", "awaiting_signal", "unconfigured", "unavailable"]
    last_signal_utc: str | None = None
    selected_graph_version: int
    confirmed_graph_version: int | None = None
    receipt_state: Literal["confirmed", "different", "stale", "unreported"]


class ProductCounts(BaseModel):
    created: int
    draft: int
    commercial: int
    converted: int
    vip: int
    unclassified: int
    paid_cash: int
    paid_stars: int
    conversion_pct: float | None


class ProductMetrics(BaseModel):
    menu: ProductCounts
    gift: ProductCounts


class BotStats(BaseModel):
    state: Literal["fresh", "unconfigured", "unavailable"]
    days: int
    generated_at: datetime | None = None
    current: ProductMetrics | None = None
    previous: ProductMetrics | None = None
    unfinished_menus: dict[str, int] | None = None
    incidents: dict[str, int] | None = None


class RailwayPreview(BaseModel):
    target: RailwayTarget
    variable: Literal["LOG_LEVEL"] = "LOG_LEVEL"
    proposed: LogLevel
    current: None = None
    requires_deploy: Literal[True] = True
    applied: Literal[False] = False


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
