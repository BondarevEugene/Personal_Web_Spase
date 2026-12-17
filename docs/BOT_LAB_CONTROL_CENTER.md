# OMNIFACTORY Bot Lab — unified control room

## What it replaces

A previously public `/admin` dashboard was based on an obsolete template
with fabricated CPU/RAM, 99.8% uptime and invented execution counters.
It is **not** an operational truth source and must not be exposed as an
administrator panel.

`/bots/lab` (also `/bot-lab`) is the new authenticated workspace. All
legacy `/admin` routes redirect to the corresponding protected/public
canonical area. It does not grant administrative privileges or leak other
customers' data.

## Current delivered features — pending acceptance

- Dedicated high-contrast, responsive Bot Lab interface.
- Logged-in account's persisted Telegram Builder drafts from
  `portal_builder_projects`.
- Account's Automation Studio workflows and revisions from
  `portal_automation_workflows`.
- Account's Cloud Deploy plans from `portal_cloud_deployments`, correctly
  labelled `planned`, **not running**.
- Railway OAuth connection status and expiration from
  `portal_cloud_oauth_connections`.
- An explicitly user-initiated **read-only** Railway GraphQL project inventory,
  showing project names, service count and environment count, fetched
  from an authorized OAuth connection.
- Search and selection in one dashboard; actions open the existing
  working editors and Cloud Deploy planner.
- No fake logs, cost, deployment health or monitoring values.
- API test coverage for account login, multi-tenant isolation, schema parsing
  and GraphQL errors, including HTTP 200 with an `errors` array.
- New GitHub Actions smoke tests.

## Access and security

`GET /api/v1/bot-lab/overview` requires existing portal session and returns
only that customer's projects. No API secrets or Railway tokens are included.

`GET /api/v1/bot-lab/railway/projects` requires the same session, an unexpired
Railway OAuth grant and a valid Fernet vault key. The provider call is
read-only, uses a fixed GraphQL query, HTTPS, short timeout, no proxy
inherited from environment, no redirects, capped response size.

It does not mutate any external resource or create a billable Railway project.
Do not call a project `online` unless verified separately through
Railway deployment status **and** application healthcheck.

A failure to read projects is not automatically a failure of a deployed bot.
It may indicate expired OAuth, changed permissions or upstream outage.

## Next step: provisioning and lifecycle

To make "Publish" genuinely functional without accidental customer charges:

1. Confirm valid Railway OAuth scopes and selected workspace/project.
2. Freeze an immutable runtime version and configuration and build a
   reproducible deploy package.
3. Implement a durable provisioning job in PostgreSQL with explicit
   financial approval, idempotency, provider resource IDs and per-tenant limits.
4. Wire projectCreate/serviceCreate, deploy and domain settings with
   confirmed Railway GraphQL schema and a reconciliation worker.
5. Use a secret-vault based Telegram token reference, not user-provided
   passwords or tokens in project JSON.
6. Validate healthchecks, webhook exclusivity, live Telegram delivery,
   deploy statuses and rollback.
7. Add logs, costs, budget alerts, controlled restart and rollback actions.
8. Support Managed Cloud billing/quotas distinct from customer-owned BYOC.

## Local acceptance

After checking out this PR branch and verifying it points to a **development**
database containing migrations 01 through 06:

```powershell
.\.venv-clean\Scripts\python.exe -m pytest tests/test_bot_lab.py tests/test_railway_inventory.py -q --tb=short
.\.venv-clean\Scripts\python.exe run.py --port 8002
```

Then visit `http://127.0.0.1:8002/bots/lab`, login, check your saved drafts,
open a bot in Graph Studio, return to Lab, and inspect Railway projects if
your OAuth application and permissions are configured.

## Official Railway API documentation

- https://docs.railway.com/integrations/api
- https://docs.railway.com/integrations/api/manage-projects
- https://docs.railway.com/integrations/api/manage-services
- https://docs.railway.com/integrations/oauth

## Рабочая панель Bot Lab

- В «Мои боты и планы» черновик и сохранённый план не считаются
  запущенным ботом. У плана Railway BYOC есть отдельная карточка сервиса.
- «Привязка сервиса» использует доступ владельца аккаунта Railway и выбирает
  конкретные проект, сервис и окружение. «Проверить статус в Railway» показывает
  результат последнего развёртывания, время проверки и доступные сведения о
  настройке сервиса. Если проверка не удалась, сохранённый статус помечен как
  сохранённый. Успешный деплой не доказывает, что бот отвечает.
- Данные Bot Fleet и финансовые отчёты не копируются в клиентский Bot Lab:
  ссылки на существующие страницы видны только соответственно разрешённым
  операторам. Затраты Mini CRM не следует трактовать как полный счёт Railway.
- Привязка меняет только запись OmniFactory. Перезапуск, откат и работа
  с логами выполняются в Railway, если у оператора есть доступ. Bot Lab не
  выполняет эти операции и не создаёт платные сервисы.

### Диагностика привязанного сервиса

Кнопка «Проверить статус в Railway» делает запрос чтения Railway и записывает
наблюдение в журнал OmniFactory. Журнал показывает 30 последних ручных
проверок, время и тип результата. Фильтр «Только сбои» показывает
ошибки деплоя, падения, неизвестные статусы и сбои связи с Railway.
Успешный деплой не подтверждает доступность самого бота. Если Railway
недоступен, новый сбой отображается отдельно, не затирая последний
подтверждённый статус. Логи и тексты провайдера, токены и данные клиентов
не попадают в журнал. Записи принадлежат только текущей привязке, доступны
её владельцу и очищаются при явной отвязке. Старые проверки, сделанные
до выпуска журнала, не импортируются. Фоновых запросов и действий
перезапуска нет.

### Сигнал приложения отдельно от деплоя

У владельца привязанного Railway-сервиса: **Bot Lab → план → Сигнал
приложения → Настроить сигнал приложения**. Выдать отдельный ключ и
поместить `OMNI_RUNTIME_SIGNAL_URL` и `OMNI_RUNTIME_SIGNAL_KEY`
в секреты того сервиса, который будет посылать сигнал. Ключ показан
один раз, его можно заменить или отключить, не меняя сервис. Это
не токен Telegram.

OmniFactory Telegram runtime v1 (SQLite/webhook) использует эти
переменные только если они обе заданы. После старта приложение раз
в минуту сообщает результат собственной проверки готовности (включая
локальное хранилище, если оно настроено). Для стороннего приложения
контракт: HTTPS POST по выданному URL, заголовок Authorization:
Bearer с выданным ключом, JSON `{"state":"ready"}` или
`{"state":"degraded"}`. Посылай сигнал именно из приложения после
проверки его зависимостей, не из отдельной cron-задачи. Не добавляй
пользовательские поля, сообщения и таблицы в запрос.

Если за 5 минут сигнала нет, панель помечает его устаревшим. Панель
показывает последний сигнал и его время как самостоятельные данные,
даже если Railway сообщает об успешном деплое. Это самоотчёт приложения,
не тест доставки Telegram и не наблюдение за клиентскими сообщениями.
Сигнал не активируется автоматически у ранее подключённых сервисов.
