# OmniFactory Bot API 2.0 — интеграционный контракт

## Навигация и контракт

В подвале OmniFactory, в группе «Информация», ссылка «API ботов · документация». Она управляется через `/admin/footer`; открытие защищённого Swagger требует входа оператора. Сама ссылка не выдаёт разрешения.

Для каждой операции Swagger показывает path/query, схему JSON-тела (если есть), допустимые значения, типы, ограничения, обязательность и пояснения всех полей ответа. Обязательное поле с типом nullable присутствует в ответе, но может иметь значение null. В модели графа `links` не обязателен при вводе (значение по умолчанию — пустая карта); остальные обязательные поля видны в Schema. Форматы и обязательность берутся из реальных моделей.

| Заголовок запроса | Когда нужен | Значение |
| --- | --- | --- |
| Authorization | Внешнее приложение | Bearer <технический ключ> |
| Cookie | Альтернатива при входе оператора | Сессия; браузер добавляет автоматически |
| Accept | Необязательный | application/json |
| Content-Type | Для JSON-тела POST | application/json; тело обязательно |

Авторизация описана стандартным OpenAPI security scheme, не дублируется в path/query. Для каждого кода ответа указаны заголовки кэширования, для Bearer 401 — WWW-Authenticate, для 429 — Retry-After. Не передавать ключ в URL.

## Быстрый старт

1. Войти как оператор: `/admin/bots/api`. Swagger выполняет запросы в текущей сессии.
2. Для отдельного приложения создать аккаунт в `/admin/roles/technical`. Выбрать необходимые права, срок действия (1–90 дней), сохранить одноразовый ключ в secret manager. Отзыв и ротация действуют сразу.
3. Скачать OpenAPI с `/admin/bots/api/v2/openapi.json` с сессией или ключом с `bots:registry`.
4. Использовать HTTPS и `Authorization: Bearer <ключ>`. Никаких Telegram токенов, ключей HMAC и Railway credentials. Не добавлять токены в URL или логи. При переданном Authorization сессия не используется как запасной способ входа.

```python
import os
import httpx

with httpx.Client(
    base_url="https://omnifactory.up.railway.app",
    headers={"Authorization": "Bearer " + os.environ["OMNI_API_KEY"]},
    timeout=10,
) as api:
    registry = api.get("/api/v2/bots")
    registry.raise_for_status()
    for bot in registry.json()["bots"]:
        print(bot["id"], bot["resources"])
        health = api.get(f"/api/v2/bots/{bot['id']}/health")
        health.raise_for_status()
        print(health.json()["state"])
```

## Методы и назначение

Префикс: `/api/v2/bots`. Ключи: `food_porn`, `numerologicsbot`, `web_factory`. Для неизвестного бота или неподдерживаемого ресурса возвращается 404; не подставляйте Telegram ID.

| HTTP | Ресурс | Право | Источник |
| --- | --- | --- | --- |
| GET | (префикс без суффикса) | bots:registry | Статическая регистрация трёх собственных ботов |
| GET | /{bot_id} | bots:registry | Метаданные и доступные ресурсы |
| GET | /{bot_id}/health | bots:registry | Подписанный сигнал Food_Porn, pulse Numerologics; Web_FactoryBot не инструментирован |
| GET | /food_porn/order-metrics?days=30 | bots:metrics | Проверенный свежий снимок Mini CRM (меню и коллажи) |
| GET | /food_porn/build | bots:metrics | Отчёт адаптера, не состояние Railway |
| GET | /numerologicsbot/pdf-metrics | bots:metrics | Pulse текущего процесса, счётчики выдачи/сбоев |
| GET | /web_factory/support-metrics?days=30 | bots:metrics | Агрегаты заявок текущего Telegram-бота из БД OmniFactory |
| GET | /{bot_id}/scenarios | bots:configuration | Food_Porn и Web_FactoryBot, опубликованная версия и квитанция |
| GET | /{bot_id}/scenarios/{scenario_id} | bots:configuration | Активный граф, не черновик |
| POST | /{bot_id}/scenarios/{scenario_id}/preview | bots:configuration | Компилятор редактора, синтетический прогон |
| GET | /food_porn/presentation | bots:configuration | Опубликованные переопределения контента в трёх локалях |
| GET | /food_porn/channels | bots:configuration | Шесть локальных адаптеров, проверки и наблюдения |
| GET | /food_porn/commerce | bots:commerce | Только политика новых Menu WayForPay invoices |
| GET | /numerologicsbot/pdf-pricing | bots:commerce | Выбранный XTR тариф PDF, ревизия |

### Сценарий безопасного интеграционного теста

Получить активный граф; локально изменить допустимый блок и передать его на предпросмотр. Пример с реальным существующим адаптером:

```python
path = "/api/v2/bots/web_factory/scenarios/web-factory-confirmation"
response = api.get(path)
response.raise_for_status()
graph = response.json()["graph"]
for block in graph["blocks"]:
    if block["id"] == "reply":
        block["value"] = "Спасибо! Заявка {{ticket}} принята. {{promise}}"
check = api.post(path + "/preview", json={"graph": graph})
check.raise_for_status()
assert check.json()["external_calls"] is False
print(check.json()["trace"])
```

Предпросмотр не сохраняет черновик, не применяет изменения, не создаёт заказ и не отправляет Telegram-сообщение. Публикация остаётся в управляемых административных редакторах.

### Сценарий мониторинга и отчётности

* Использовать `state`, а не просто 200. `fresh` — подтверждённый свежий сигнал, `stale` — прошлый сигнал, `unconfigured` — не настроено, `unavailable` — нет источника, `not_instrumented` — отдельный компонент не наблюдается. Не заменять null нулём.
* Интервалы статистики заказов и поддержки: 7, 30, 90 суток; границы UTC, начало включено, конец исключён. Число оплат не денежная сумма. Счётчики PDF относятся к текущему процессу и сбрасываются. Ответы поддержки учитываются на момент запроса по когорте заявок.
* Для выпуска сценария сверить active_version и receipt. Для платёжной политики дополнительно проверять receipt_fresh, confirmed, opted_in и gateway. Не считать локальную готовность доказательством реальной оплаты.
* 401 — ключ недействителен или нет сессии; 403 — нет разрешения; 404 — нет ресурса; 422 — проверка параметров/графа; 429 — 120 запросов на ключ в минуту (Retry-After); 503 — недоступен источник/HTTPS. При 429 и временном 503 повторять с ограниченной задержкой. При 401/403 не повторять до исправления доступа.

## Границы версии

Старый `/api/v1/bots` и его схема `/admin/bots/api/openapi.json` не изменены, кроме выделения общего адаптера чтения статистики. Внутренние HMAC-маршруты, webhook, подтверждение доставки, изменения цен и другие действия остаются отдельными. Технические аккаунты не получают прав владельца, доступа к клиентским профилям, переписке, сырым заказам, ключам, платежным реквизитам или запуску деплоя. Не заявлены неподключённые финансовые модули, управление всеми ветвлениями, реальная проверка внешних каналов или финансовый реестр. Для них нужны отдельные реализованные адаптеры и авторизация, а не фиктивные методы Swagger.
