"""Synthetic examples for the read-only Bot API schema."""

from portal.bot_directory import (
    FOOD,
    NUMEROLOGICS,
    BotHealth,
    BotStats,
    ProductCounts,
    ProductMetrics,
    RailwayPreview,
    RailwayTarget,
)

EXAMPLE_TARGET = RailwayTarget(
    project_id="11111111-1111-4111-8111-111111111111",
    environment_id="22222222-2222-4222-8222-222222222222",
    service_id="33333333-3333-4333-8333-333333333333",
)
EXAMPLE_BOT = FOOD.model_copy(update={"telegram_id": 123456789, "railway": EXAMPLE_TARGET})
EXAMPLE_NUMEROLOGICS = NUMEROLOGICS.model_copy(update={"railway": EXAMPLE_TARGET})
EMPTY = ProductCounts(
    created=0, draft=0, commercial=0, converted=0, vip=0, unclassified=0, paid_cash=0, paid_stars=0,
    conversion_pct=None,
)
FRESH = BotStats(
    state="fresh", days=30, generated_at="2026-12-19T10:25:00Z",
    current=ProductMetrics(
        menu=ProductCounts(
            created=12, draft=2, commercial=9, converted=3, vip=1, unclassified=0, paid_cash=2, paid_stars=1,
            conversion_pct=33.3,
        ),
        gift=EMPTY,
    ),
    previous=ProductMetrics(menu=EMPTY, gift=EMPTY),
    unfinished_menus={"wait_payment": 4, "production": 2, "print": 0, "failed": 1},
    incidents={"wayforpay_overdue": 1, "gift_delivery_error": 0, "book_delivery_review": 0, "menu_failed_7d": 1},
)
EXAMPLES = {
    "": {"registry": {"summary": "Собственные боты", "value": {"bots": [
        EXAMPLE_BOT.model_dump(mode="json"), EXAMPLE_NUMEROLOGICS.model_dump(mode="json"),
    ]}}},
    "/{bot_id}": {"bot": {"summary": "Зарегистрированный бот", "value": EXAMPLE_BOT.model_dump(mode="json")}},
    "/{bot_id}/health": {
        "confirmed": {
            "summary": "Свежий сигнал и подтверждение версии",
            "value": BotHealth(
                state="fresh", last_signal_utc="2026-12-19 10:25:00 UTC", selected_graph_version=4,
                confirmed_graph_version=4, receipt_state="confirmed",
            ).model_dump(mode="json"),
        },
        "stale": {
            "summary": "Сигнал и подтверждение устарели",
            "value": BotHealth(
                state="stale", last_signal_utc="2026-12-19 10:12:00 UTC", selected_graph_version=4,
                confirmed_graph_version=None, receipt_state="stale",
            ).model_dump(mode="json"),
        },
    },
    "/{bot_id}/stats": {
        "fresh": {"summary": "Есть данные, ноль означает отсутствие событий", "value": FRESH.model_dump(mode="json")},
        "unavailable": {
            "summary": "Нет свежего снимка, показатели неизвестны",
            "value": BotStats(state="unavailable", days=30).model_dump(mode="json"),
        },
    },
    "/{bot_id}/railway-preview": {
        "plan": {
            "summary": "План WARNING без изменения Railway",
            "value": RailwayPreview(target=EXAMPLE_TARGET, proposed="WARNING").model_dump(mode="json"),
        },
    },
}
HEADERS = {
    "Cache-Control": {"description": "Ответ нельзя сохранять.", "schema": {"type": "string", "example": "private, no-store"}},
    "Vary": {"description": "Представление зависит от сессии.", "schema": {"type": "string", "example": "Cookie"}},
}


def annotate_examples(schema):
    for path, method in schema["paths"].items():
        responses = method["get"]["responses"]
        if examples := EXAMPLES.get(path.removeprefix("/api/v1/bots")):
            responses["200"]["content"]["application/json"]["examples"] = examples
        responses["200"]["headers"] = HEADERS
        if "422" in responses:
            responses["422"]["description"] = "Отсутствует обязательный параметр или передано недопустимое значение."
    return schema
