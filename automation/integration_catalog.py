"""Provider descriptors only: no dynamic imports, credentials or execution."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Component:
    direction: str
    resource: str
    operation: str
    fields: tuple[str, ...]


@dataclass(frozen=True)
class Provider:
    key: str
    title: str
    group: str
    auth: str
    python: str
    components: tuple[Component, ...]


def action(resource, operation, *fields):
    return Component("Действие", resource, operation, fields)


def trigger(resource, operation, *fields):
    return Component("Событие", resource, operation, fields)


# A shortlist for the studio, not an assertion about worldwide market share.
PROVIDERS = (
    Provider("telegram", "Telegram", "Связь", "Токен бота", "aiogram", (
        trigger("Чат", "Получить сообщение, документ или нажатие кнопки", "Тип события"),
        action("Чат", "Отправить сообщение или документ", "ID чата", "Текст или файл"),
    )),
    Provider("google_sheets", "Google Sheets", "Данные", "OAuth 2.0", "google-api-python-client, google-auth", (
        action("Строка", "Найти по значению", "Таблица", "Лист", "Поле", "Значение"),
        action("Строка", "Добавить строку", "Таблица", "Лист", "Ячейки"),
    )),
    Provider("gmail", "Gmail", "Связь", "OAuth 2.0", "google-api-python-client, google-auth", (
        trigger("Письмо", "Входящее письмо", "Ярлык", "Фильтр"),
        action("Письмо", "Отправить письмо", "Получатель", "Тема", "Текст", "Вложения"),
    )),
    Provider("google_drive", "Google Drive", "Файлы", "OAuth 2.0", "google-api-python-client, google-auth", (
        action("Файл", "Загрузить файл", "Папка", "Файл"),
        action("Файл", "Скачать файл", "ID файла"),
    )),
    Provider("google_calendar", "Google Calendar", "Планирование", "OAuth 2.0",
             "google-api-python-client, google-auth", (
                 action("Событие", "Создать встречу", "Календарь", "Начало", "Окончание", "Часовой пояс"),
             )),
    Provider("slack", "Slack", "Связь", "OAuth 2.0", "slack-sdk", (
        trigger("Сообщение", "Получить сообщение", "Канал"),
        action("Сообщение", "Ответить в ветке", "Канал", "ID ветки", "Текст"),
    )),
    Provider("teams", "Microsoft Teams", "Связь", "Microsoft Entra OAuth 2.0", "msgraph-sdk, azure-identity", (
        action("Канал", "Отправить сообщение", "Команда", "Канал", "Текст"),
    )),
    Provider("whatsapp", "WhatsApp Business", "Связь", "Токен Meta", "httpx", (
        trigger("Сообщение", "Получить сообщение или медиа", "Тип события"),
        action("Сообщение", "Отправить сообщение", "Получатель", "Текст или шаблон"),
    )),
    Provider("messenger", "Facebook Messenger", "Связь", "Токен страницы Meta", "httpx", (
        trigger("Диалог", "Получить сообщение", "Страница"),
        action("Диалог", "Ответить", "Получатель", "Текст"),
    )),
    Provider("instagram", "Instagram", "Связь", "OAuth 2.0 Meta", "httpx", (
        trigger("Direct", "Получить сообщение", "Профессиональный аккаунт"),
        action("Direct", "Ответить", "Получатель", "Текст"),
    )),
    Provider("notion", "Notion", "Документы", "Токен интеграции или OAuth 2.0", "notion-client", (
        action("Страница", "Создать страницу", "Родительский объект", "Свойства"),
    )),
    Provider("airtable", "Airtable", "Данные", "Токен доступа или OAuth 2.0", "pyairtable", (
        action("Запись", "Создать запись", "База", "Таблица", "Поля"),
    )),
    Provider("postgres", "PostgreSQL", "Данные", "DSN из хранилища секретов", "SQLAlchemy, psycopg", (
        action("Запись", "Найти запись", "Источник", "Разрешённая таблица", "Ключ"),
    )),
    Provider("github", "GitHub", "Разработка", "GitHub App", "httpx", (
        trigger("Pull request", "Изменён статус PR", "Репозиторий", "Тип события"),
        action("Issue", "Создать задачу", "Репозиторий", "Заголовок", "Описание"),
    )),
    Provider("hubspot", "HubSpot", "CRM", "OAuth 2.0", "hubspot-api-client", (
        action("Контакт", "Найти по почте", "Эл. почта"),
        action("Сделка", "Создать сделку", "Воронка", "Этап", "Название"),
    )),
    Provider("salesforce", "Salesforce", "CRM", "OAuth 2.0", "simple-salesforce", (
        action("Лид", "Создать лид", "Имя", "Компания", "Эл. почта"),
    )),
    Provider("jira", "Jira", "Разработка", "OAuth 2.0", "httpx", (
        action("Задача", "Создать задачу", "Проект", "Тип", "Тема", "Описание"),
    )),
    Provider("s3", "Amazon S3", "Файлы", "Роль AWS или ключи доступа", "boto3", (
        action("Объект", "Сохранить файл", "Бакет", "Ключ объекта", "Файл"),
    )),
    Provider("openai", "OpenAI", "ИИ", "API-ключ", "openai", (
        action("Ответ", "Извлечь поля из текста", "Модель", "Текст", "Схема результата"),
    )),
    Provider("wayforpay", "WayForPay", "Платежи", "Ключ мерчанта и проверка подписи", "httpx, hmac (Python)", (
        trigger("Оплата", "Получить подтверждённый статус", "ID заказа", "Статус"),
        action("Счёт", "Создать счёт", "Номер заказа", "Сумма", "Валюта"),
    )),
)
