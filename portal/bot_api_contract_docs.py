"""Bot API v2 field and transport reference, generated with the executable schema.

Maintain this registry when adding a response or body field. Contract tests reject
undocumented fields; never invent a parameter or expand a permission in docs alone.
"""
from copy import deepcopy

from portal import bot_channels_contract, bot_control_contract
from portal.bot_channel_routes import CHANNEL_NAMES, CHECK_NAMES
from portal.bot_control_routes import FIELD_NAMES
from portal.management_report import BACKLOG
from portal.operator_attention import FOOD_LABELS

HEALTH_STATE = (
    "fresh — последний сигнал свежий; stale — просрочен; awaiting_signal — первого сигнала нет; "
    "unconfigured — источник не настроен; unavailable — источник недоступен; degraded — бот сообщил о сбое."
)
FIELDS = {
    "Error": {"detail": "Причина отказа; строка для человека. Обработку ветвите по HTTP-коду, а не по тексту."},
    "Bot": {
        "id": "Стабильный идентификатор OmniFactory для path-параметра bot_id.",
        "title": "Отображаемое имя бота; не использовать как идентификатор.",
        "telegram_username": "Публичное имя Telegram без @; регистрационная запись, не результат getMe.",
        "delivery_mode": "polling — бот запрашивает события; webhook — события приходят в обработчик.",
        "resources": "Доступные GET-ресурсы данного бота и требуемые scopes. Наличие не означает, что источник настроен.",
    },
    "Registry": {"bots": "Список собственных ботов из фиксированного реестра; клиентские боты не включены."},
    "Health": {
        "bot_id": "Ключ бота из реестра.",
        "state": HEALTH_STATE + " not_instrumented — отдельный heartbeat не реализован.",
        "telemetry_source": "signed_heartbeat — сигнал Food_Porn; numerology_pulse — pulse Numerologics; none — источника нет.",
        "telegram_id": "Числовой ID из принятого сигнала; null, когда источник не подтвердил ID.",
    },
    "OrderMetrics": {
        "bot_id": "Фиксированный ключ food_porn.",
        "current_window": "Фактические UTC-границы текущего периода; null без свежего снимка.",
        "previous_window": "UTC-границы предыдущего равного периода; null без свежего снимка.",
    },
    "SupportMetrics": {
        "state": "known — агрегат рассчитан из БД текущего бота; unconfigured — нет настроенного токена бота.",
        "days": "Число суток в каждом из двух непересекающихся UTC-окон: 7, 30 или 90.",
        "current_window": "Границы текущего окна (до времени запроса).",
        "previous_window": "Границы предыдущего равного окна.",
        "current": "Счётчики когорты текущего периода или null, если источник не настроен.",
        "previous": "Счётчики когорты предыдущего периода или null, если источник не настроен.",
    },
    "PdfMetrics": {
        "state": HEALTH_STATE,
        "observed_at": "Время последнего принятого pulse в UTC, null при его отсутствии.",
        "counter_scope": "current_process — счётчики с запуска экземпляра, сбрасываются при перезапуске.",
    },
    "Build": {
        "state": "known — получен отчёт; unconfigured — нет ключа адаптера; unavailable — отчёт не получен.",
        "observed_at": "Время формирования отчёта в UTC; null без отчёта.",
        "git_sha": "40 символов SHA-1 Git, сообщённый адаптером, либо null.",
        "deployment_id": "UUID деплоя Railway из отчёта адаптера, либо null; не результат запроса Railway.",
        "menus_created_7d": "Число созданных меню за семь суток из отчёта; null без метрики.",
        "menus_ready_7d": "Число готовых из созданных меню за семь суток; null без метрики.",
    },
    "Receipt": {
        "state": "confirmed — свежая квитанция активной версии; different — другой версии; stale — устарела; "
                 "unreported — не получена; not_instrumented — подтверждение не реализовано.",
        "version": "Последняя сообщённая версия сценария; 0 — встроенная; null без квитанции.",
        "observed_at": "Время последней квитанции UTC; null при отсутствии.",
    },
    "Scenario": {
        "key": "Стабильный ключ scenario_id из реестра сценариев, не имя графа.",
        "title": "Отображаемое название сценария.",
        "adapter": "Версионированный контракт исполняющего адаптера; не код для самостоятельного запуска.",
        "receipt": "Состояние последнего подтверждения применения графа.",
    },
    "Scenarios": {"items": "Поддерживаемые опубликованные сценарии указанного бота."},
    "Canvas": {
        "name": "Имя графа редактора; от 2 до 100 символов.",
        "blocks": "От 1 до 25 блоков. Уникальные id, ровно один trigger, ссылки ведут к существующим блокам.",
    },
    "Block": {
        "id": "Уникальный внутри графа идентификатор; допустим шаблон IDENT, длина до 40 символов.",
        "kind": "Тип блока из перечисления; фактический адаптер разрешает только поддерживаемые типы.",
        "value": "Параметр блока: текст, действие или значение селектора; 1–240 символов, зависит от kind.",
        "x": "Горизонтальная координата в редакторе, 0–3500; не меняет логику исполнения.",
        "y": "Вертикальная координата в редакторе, 0–2100; не меняет логику исполнения.",
        "links": "Карта выходной порт → id следующего блока; до двух связей. Допустимые порты зависят от kind.",
    },
    "TraceStep": {
        "node": "Идентификатор обработанного блока.",
        "target": "Идентификатор следующего блока; null при завершении.",
        "port": "Имя выбранного выходного порта; null при завершении.",
        "output": "Подписи и синтетические значения шага для диагностики; ключи зависят от адаптера.",
    },
    "ScenarioPreview": {
        "status": "completed — граф принят компилятором и синтетический прогон завершён.",
        "external_calls": "Всегда false: никаких вызовов Telegram, CRM и платёжных систем.",
        "reply": "Тестовый текст или описание последовательности; не отправленное сообщение.",
        "trace": "Упорядоченная трасса выполнения; для ветвления по приёму пищи — трасса завтрака.",
        "branches": "Трассы по веткам breakfast/dinner, если граф ветвится; иначе null.",
    },
    "ReleaseStatus": {
        "receipt_fresh": "Получена свежая квитанция (настроенный канал и допустимый возраст); не гарантия совпадения версии.",
        "last_received_version": "Последняя версия из квитанции, даже устаревшей; null без квитанции.",
        "last_received_at": "Время последней квитанции UTC; null без квитанции.",
    },
    "PresentationLocales": {
        "ru": "Русская локаль.", "uk": "Украинская локаль.", "en": "Английская локаль.",
    },
    "Presentation": {
        "release": "Версия и подтверждение доставки пакета контента.",
        "bold_headline": "Включено жирное оформление заголовка витрины.",
        "wayforpay_first": "Сортировка карточного способа оплаты первой при его доступности; не включает эквайринг.",
    },
    "ChannelCopy": {
        "welcome": "Приветствие канала; до 240 символов. Пустое значение оставляет локальное значение.",
        "cta": "Текст действия открытия Mini App; до 80 символов. Пустое значение оставляет локальный текст.",
    },
    "ChannelSettings": {
        "fallback": "Язык по умолчанию при неопределённой локали: ru, uk или en.",
        "locales": "Переопределения текста для трёх обязательных локалей ru, uk, en.",
    },
    "ChannelActivity": {
        "state": "unknown — не наблюдалось; accepted — событие принято; handled — обработка завершена; error — сбой обработки.",
    },
    "ChannelInventory": {"activity": "Последнее наблюдение локального адаптера, не статус доставки провайдера."},
    "Channels": {
        "release": "Версия пакета каналов и подтверждение его применения.",
        "channels": "Настройки шести каналов: whatsapp, messenger, instagram, viber, slack, discord.",
        "suppress_whatsapp_preview": "Не показывать предварительный просмотр ссылки в WhatsApp при поддержке адаптером.",
        "inventory": "Локальные проверки готовности и последнее наблюдение каждого из шести каналов.",
    },
    "MenuPolicy": {
        "mode": "local — локальная цена; override — выбранная цена OmniFactory; pause — пауза новых счетов.",
        "currency": "UAH, украинская гривна.",
    },
    "Commerce": {
        "release": "Версия коммерческой политики и подтверждение её применения.",
        "menu_wayforpay": "Политика новых WayForPay-счетов за меню. Не политика остальных продуктов.",
        "opted_in": "Рабочий адаптер заявил явное согласие на управляемую политику; false при отсутствии свежих данных.",
        "gateway": "unknown — неизвестно; missing — отсутствует конфигурация; test — тестовый режим; configured — локальная настройка есть.",
        "applies_to": "new_menu_invoices_only — новые счета за меню; существующие счета не меняются.",
    },
    "PdfPricing": {
        "enabled": "true — выбран платный режим; false — бесплатная выдача независимо от amount.",
        "amount": "Целое число Telegram Stars (XTR), от 1 до 10000. Не конвертировать в фиат без отдельного источника.",
        "currency": "XTR — Telegram Stars.",
        "revision": "Ревизия тарифа; 0 — начальная настройка, положительное число — сохранённая ревизия.",
        "runtime_confirmation": "not_available — подтверждение фактического применения тарифа ботом не реализовано.",
    },
    "HTTPValidationError": {"detail": "Список ошибок проверки path, query или JSON-тела."},
    "ValidationError": {
        "loc": "Путь к неверному параметру, например ['query', 'days'] или ['body', 'graph', 'blocks', 0].",
        "msg": "Человекочитаемое объяснение.",
        "type": "Машинный код нарушения валидации.",
        "input": "Полученное значение (может присутствовать); не записывайте чувствительные данные в запросы.",
        "ctx": "Дополнительные сведения о нарушенном ограничении, если доступны.",
        "url": "Ссылка на справку валидатора, если доступна.",
    },
}

# Dictionary fields with known keys should document those keys, not just additionalProperties.
def named_keys(prop, values):
    item = prop.get("additionalProperties")
    if not isinstance(item, dict):
        return
    prop["properties"] = {key: {**deepcopy(item), "description": doc} for key, doc in values.items()}
    prop["required"] = list(values)
    prop["additionalProperties"] = False


def nullable_object(prop):
    return next((entry for entry in prop.get("anyOf", []) if entry.get("type") == "object"), prop)


def describe_models(document):
    models = document["components"]["schemas"]
    for name, model in models.items():
        key = name.removesuffix("-Input").removesuffix("-Output")
        descriptions = FIELDS.get("Scenario" if key == "ScenarioDetail" else key, {})
        if key == "PresentationCopy":
            descriptions = {field: f"{FIELD_NAMES[field]}. До {limit} символов; пустая строка оставляет локальный текст."
                            for field, limit in bot_control_contract.FIELDS.items()}
        for field, prop in model.get("properties", {}).items():
            if field in descriptions:
                prop["description"] = descriptions[field]
    for name, fields in {
        "Presentation": {"providers": {k: f"{k}: локальный статус ({', '.join(v)}); не проверка платежа."
                                       for k, v in bot_control_contract.PROVIDERS.items()}},
        "Channels": {
            "channels": {k: f"Контент адаптера {v}." for k, v in CHANNEL_NAMES.items()},
            "inventory": {k: f"Инвентаризация адаптера {v}." for k, v in CHANNEL_NAMES.items()},
        },
        "ChannelSettings": {"locales": {"ru": "Русский", "uk": "Українська", "en": "English"}},
        "OrderMetrics": {
            "unfinished_menus": BACKLOG,
            "incidents": {key: f"{value[0]}. {value[1]}" for key, value in FOOD_LABELS.items()},
        },
    }.items():
        for field, values in fields.items():
            named_keys(nullable_object(models[name]["properties"][field]), values)
    # Check keys vary by channel; publish the exact mapping in the description
    # without falsely requiring a union of flags for every channel.
    checks = models["ChannelInventory"]["properties"]["checks"]
    checks["description"] += "\n\n" + "\n".join(
        f"- {CHANNEL_NAMES[channel]}: " + "; ".join(f"`{key}` — {CHECK_NAMES[key]}" for key in keys)
        for channel, keys in bot_channels_contract.CHANNELS.items())

    # Response serialization includes defaults and nulls. Do not mark optional
    # request properties required; shared Canvas/Block keep input semantics.
    for name, model in models.items():
        if name not in {"Canvas", "Block", "Canvas-Input", "Block-Input", "ScenarioPreviewRequest",
                        "HTTPValidationError", "ValidationError"} and model.get("properties"):
            model["required"] = list(model["properties"])
    return document


def describe_transport(document):
    document["servers"] = [{"url": "/", "description": "Тот же HTTPS origin OmniFactory"}]
    document["info"]["description"] += (
        "\n\n### Как читать схему\n"
        "Path-параметры обязательны. Query-параметры помечены required/default. "
        "В ответах обязательное поле может принимать null: это отсутствие данных, не ноль. "
        "Схема и примеры описывают фактические форматы, а не дополнительные полномочия."
    )
    document["components"]["securitySchemes"]["OmniTechnicalBearer"]["description"] = (
        "Заголовок Authorization: Bearer <технический ключ>. Ключ выдаётся отдельно, ограничен scope, сроком и лимитом. "
        "Обязателен для внешних приложений. Если заголовок присутствует, cookie не заменяет неверный ключ."
    )
    for entry in document["paths"].values():
        for method, op in entry.items():
            op["description"] += (
                "\n\n### Заголовки запроса\n"
                "| Заголовок | Обязательность | Значение |\n|---|---|---|\n"
                "| Authorization | Да для внешних интеграций | Bearer <технический ключ> |\n"
                "| Cookie | Альтернатива только для оператора в браузере | Сессионная cookie; автоматически после входа |\n"
                "| Accept | Нет | application/json (ответ API — JSON) |\n"
            )
            if method == "post":
                op["description"] += "| Content-Type | Укажите для JSON-тела | application/json |\n"
                op["requestBody"]["description"] = (
                    "Обязательный JSON-объект ScenarioPreviewRequest. Содержит граф из GET сценария; "
                    "не передавайте реальные контакты или токены. Поля и ограничения приведены ниже."
                )
                op["requestBody"]["required"] = True
            for param in op.get("parameters", []):
                if param["name"] == "scenario_id":
                    param["description"] = (
                        "Обязательный ключ из GET /api/v2/bots/{bot_id}/scenarios. "
                        "Для food_porn: food-porn-menu-steps, food-porn-storefront; "
                        "для web_factory: web-factory-confirmation. Должен принадлежать указанному боту."
                    )
                elif param["name"] == "days":
                    param["description"] += " Необязательный целочисленный параметр, по умолчанию 30."
            for code, response in op["responses"].items():
                headers = response.setdefault("headers", {})
                headers.update({
                    "Cache-Control": {"description": "Ответ закрытый; не хранится промежуточным кэшем.",
                                      "schema": {"type": "string", "example": "private, no-store"}},
                    "Vary": {"description": "Ответ зависит от технического ключа или текущей сессии.",
                             "schema": {"type": "string", "example": "Authorization, Cookie"}},
                })
                if code == "401":
                    headers["WWW-Authenticate"] = {
                        "description": "Bearer при отсутствии/невалидности технической авторизации; "
                                       "при отсутствии браузерной сессии может отсутствовать.",
                        "schema": {"type": "string", "example": "Bearer"},
                    }
            if "422" in op["responses"]:
                location = ["body", "graph"] if method == "post" else (["query", "days"] if any(p["name"] == "days" for p in op.get("parameters", [])) else ["path", "bot_id"])
                op["responses"]["422"]["content"]["application/json"]["examples"] = {
                    "validation": {"summary": "Неверное значение параметра",
                                   "value": {"detail": [{"loc": location,
                                                         "msg": "Invalid value", "type": "value_error"}]}},
                }
                if method == "post":
                    op["responses"]["422"]["content"]["application/json"]["examples"]["graph"] = {
                        "summary": "Граф не поддерживается адаптером",
                        "value": {"detail": "Оставьте {{ticket}} и {{promise}} по одному разу; используйте обычный текст."},
                    }
    return document
