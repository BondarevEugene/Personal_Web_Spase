"""Builder operations derived from the existing integration catalogue and engine.

The catalogue distinguishes an executable engine node from a provider description.
No external calls, credentials, OAuth scopes, or permissions are obtained here.
"""
from __future__ import annotations

from dataclasses import asdict

from automation.integration_catalog import PROVIDERS

# Explicit engine capabilities, not inferred from provider SDK names.
OPERATIONS = {
    "http": (
        {"id": "http-get", "title": "Получить данные (GET)", "kind": "http", "direction": "Действие",
         "config": {"method": "GET", "url": "https://example.com/api/demo", "save_as": "response"}},
        {"id": "http-post", "title": "Передать данные (POST)", "kind": "http", "direction": "Действие",
         "config": {"method": "POST", "url": "https://example.com/api/demo",
                    "body": {"reference": "{{reference}}"}, "save_as": "response"}},
    ),
    "google_docs": (
        {"id": "docs-create", "title": "Создать документ", "kind": "google_docs", "direction": "Действие",
         "config": {"action": "create", "title": "Демо {{reference}}",
                    "credential": "OMNI_CREDENTIAL_GOOGLE", "save_as": "document"}},
    ),
    "google_sheets": (
        {"id": "sheets-append", "title": "Добавить строки", "kind": "google_sheets", "direction": "Действие",
         "config": {"action": "append", "spreadsheet_id": "", "range": "Sheet1!A1",
                    "rows": [["{{reference}}"]], "credential": "OMNI_CREDENTIAL_GOOGLE",
                    "save_as": "sheet_result"}},
    ),
    "facebook_page": (
        {"id": "facebook-publish", "title": "Опубликовать пост на странице", "kind": "facebook_page",
         "direction": "Действие", "config": {"action": "publish", "page_id": "",
                                             "message": "Демо {{reference}}",
                                             "credential": "OMNI_CREDENTIAL_FACEBOOK",
                                             "save_as": "post_result"}},
    ),
    "instagram": (
        {"id": "instagram-image", "title": "Опубликовать изображение", "kind": "instagram",
         "direction": "Действие", "config": {"action": "publish_image", "account_id": "",
                                             "image_url": "https://example.com/image.jpg",
                                             "caption": "Демо {{reference}}",
                                             "credential": "OMNI_CREDENTIAL_INSTAGRAM",
                                             "save_as": "image_result"}},
    ),
    "webhook": (
        {"id": "webhook-trigger", "title": "Входное событие (Webhook / вручную)", "kind": "trigger",
         "direction": "Событие", "config": {}},
    ),
}

EXTRA = (
    ("http", "HTTPS API", "API", "Настройки оператора"),
    ("google_docs", "Google Docs", "Документы", "OAuth 2.0"),
    ("facebook_page", "Facebook Pages", "Связь", "OAuth 2.0 Meta"),
    ("webhook", "Incoming Webhook", "API", "Токен, выдаваемый отдельно для сохранённого сценария"),
)

NOTES = {
    "webhook": "Триггер читает входные данные. Webhook включается отдельно для сохранённого сценария и работает в dry-run.",
    "http": "GET/POST. В live требуются разрешённые HTTPS-хосты, прокси и включение оператором.",
    "google_docs": "Только создание документа. OAuth-запись в реестре не используется движком как токен выполнения.",
    "google_sheets": "Только добавление строк в движке. Отдельный закрытый пилот записи находится в Полотне процессов.",
    "facebook_page": "Только публикация в ленту страницы; OAuth-права публикации здесь не подтверждены.",
    "instagram": "Только публикация изображения. Direct из каталога не выполняется данным движком.",
    "telegram": "Telegram реализован отдельным Graph Studio / Bot Control, а не узлом внешнего вызова этого движка.",
    "wayforpay": "Оплаты подключённых продуктов управляются отдельно. Платёжные узлы здесь не исполняются.",
}

LINKS = {"telegram": "/architect", "google_sheets": "/automation/canvas"}

CREDENTIALS = {
    "google_docs": "OMNI_CREDENTIAL_GOOGLE", "google_sheets": "OMNI_CREDENTIAL_GOOGLE",
    "facebook_page": "OMNI_CREDENTIAL_FACEBOOK", "instagram": "OMNI_CREDENTIAL_INSTAGRAM",
}


def catalog() -> dict:
    rows = []
    for provider in PROVIDERS:
        data = asdict(provider)
        # Existing component descriptions remain specifications, not actions with implicit execution.
        data["described"] = data.pop("components")
        rows.append(data)
    rows.extend({"key": key, "title": title, "group": group, "auth": auth, "python": "", "described": []}
                for key, title, group, auth in EXTRA)
    for row in rows:
        key = row["key"]
        row["operations"] = list(OPERATIONS.get(key, ()))
        row["availability"] = ("dry_run" if key == "webhook" else "engine" if key in OPERATIONS
                               else "separate" if key == "telegram" else "catalog_only")
        row["note"] = NOTES.get(key, "Описание возможностей. Исполняемый узел пока не реализован.")
        row["workspace_url"] = LINKS.get(key)
    return {"version": 1, "providers": rows, "network_calls": 0,
            "notice": "Каталог не даёт разрешений на внешние действия."}
