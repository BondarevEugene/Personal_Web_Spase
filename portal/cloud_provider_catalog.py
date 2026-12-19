"""Documented provider API scope; these are not promises of live adapters."""


def _provider(title, subtitle, docs, fields, rows):
    return {
        "title": title, "subtitle": subtitle, "docs": docs,
        "fields": [{"code": code, "label": label, "hint": hint} for code, label, hint in fields],
        "rows": [{"label": label, "read": read, "write": write, "doc": doc} for label, read, write, doc in rows],
    }


_RAILWAY = "https://docs.railway.com/integrations/api"
_GCLOUD = "https://docs.cloud.google.com/run/docs"
_ECS = "https://docs.aws.amazon.com/AmazonECS/latest"
_AZURE = "https://learn.microsoft.com/en-us"
_RENDER = "https://api-docs.render.com/reference"
PROVIDERS = {
    "railway": _provider(
        "Railway", "Проекты, окружения и сервисы через GraphQL.", _RAILWAY,
        [("project_id", "ID проекта", "UUID из Railway."),
         ("environment_id", "ID окружения", "UUID, не название production или staging."),
         ("service_id", "ID сервиса", "UUID сервиса в выбранном окружении.")],
        [
            ("Сервис", "Имя, регион, число реплик, healthcheck, команды сборки и запуска.",
             "Изменить разрешённые свойства через serviceInstanceUpdate.", _RAILWAY + "/manage-services"),
            ("Деплои", "История, состояние и время деплоя.",
             "Запустить, повторить или перезапустить выбранный деплой.", _RAILWAY + "/manage-deployments"),
            ("Переменные", "Имена ключей. Значения и секреты в интерфейсе не отображаются.",
             "Точечно изменить разрешённый ключ; не применять все чужие отложенные изменения.",
             _RAILWAY + "/manage-variables"),
            ("Метрики", "CPU, память, диск и сеть при доступности для ресурса.",
             "Метрики не редактируются.", "https://docs.railway.com/observability/metrics"),
            ("Доступ", "Токен проекта может охватывать всё окружение, не отдельный сервис.",
             "Нужны отдельные границы ресурса и операций в OmniFactory.", _RAILWAY),
        ],
    ),
    "gcloud": _provider(
        "Google Cloud Run", "Контейнерные HTTPS-сервисы и ревизии.", _GCLOUD + "/reference/rest",
        [("project_id", "ID проекта Google Cloud", "Project ID или номер, не отображаемое имя."),
         ("region", "Регион", "Например, europe-west1."),
         ("service_id", "Имя сервиса", "Имя ресурса Cloud Run Service, не URL.")],
        [
            ("Сервис и ревизии", "URI, готовность, доли трафика, ревизии и настройки шаблона.",
             "PATCH v2: образ, конфигурация или доли трафика; ждать завершения операции.",
             _GCLOUD + "/reference/rest/v2/projects.locations.services/patch"),
            ("Наблюдение", "Запросы, задержки, ошибки, CPU и память; логи через Cloud Logging.",
             "Оповещения и диагностика требуют отдельных API и IAM.", _GCLOUD + "/monitoring"),
            ("Секреты", "Имена и ссылки на Secret Manager, не значения.",
             "Обновить ссылку на версию секрета; права исполнения выдать отдельно.",
             _GCLOUD + "/configuring/services/secrets"),
            ("Доступ", "Cloud Run Viewer для чтения; метрики и журналы не наследуют автоматически эти права.",
             "Cloud Run Developer или отдельная роль; Service Account User при назначении аккаунта исполнения.",
             _GCLOUD + "/reference/iam/roles"),
            ("Фоновые процессы", "Worker Pools отличаются от HTTPS-сервиса.",
             "Polling-воркер требует отдельного проектирования и методов Worker Pools.",
             _GCLOUD + "/managing/workerpools"),
        ],
    ),
    "aws": _provider(
        "Amazon ECS / Fargate", "Контейнерные задачи, ECS service и CloudWatch.", _ECS + "/APIReference/Welcome.html",
        [("account_id", "ID аккаунта AWS", "12 цифр."),
         ("region", "Регион AWS", "Например, eu-central-1."),
         ("cluster", "Кластер ECS", "Имя кластера."),
         ("service_id", "Сервис ECS", "Имя сервиса в кластере.")],
        [
            ("Сервис", "Состояние, desired/running/pending tasks, события, сеть, развёртывания.",
             "UpdateService; доступные действия зависят от deployment controller.",
             _ECS + "/APIReference/API_UpdateService.html"),
            ("Контейнеры", "Ревизия Task Definition, образ, CPU и память, без значений переменных.",
             "Зарегистрировать ревизию и направить сервис на неё.", _ECS + "/APIReference/API_RegisterTaskDefinition.html"),
            ("Наблюдение", "CloudWatch: метрики и журнал контейнера при настроенном сборе.",
             "Настройка журналов требует отдельных прав.", _ECS + "/developerguide/ecs-logging-monitoring.html"),
            ("Секреты", "Ссылки на Secrets Manager и Parameter Store, не значения.",
             "Изменить ссылки в Task Definition; при чтении через env может понадобиться запуск новых задач.",
             _ECS + "/developerguide/specifying-sensitive-data-tutorial.html"),
            ("Доступ", "Временная IAM-роль, ограниченная действиями и ARN.",
             "Отдельная роль для изменений и узкое iam:PassRole при необходимости.",
             "https://docs.aws.amazon.com/service-authorization/latest/reference/list_ecs.html"),
        ],
    ),
    "azure": _provider(
        "Azure Container Apps", "Приложения, ревизии и Azure Monitor.",
        _AZURE + "/rest/api/resource-manager/containerapps/container-apps",
        [("subscription_id", "Azure Subscription ID", "UUID подписки."),
         ("resource_group", "Группа ресурсов", "Имя Resource Group."),
         ("service_id", "Имя Container App", "Имя приложения, не hostname.")],
        [
            ("Приложение", "ARM GET: состояние, ingress/FQDN, шаблон и масштабирование.",
             "ARM PATCH: конфигурация, ingress и масштабирование; шаблон создаёт ревизию.",
             _AZURE + "/rest/api/resource-manager/containerapps/container-apps/update"),
            ("Ревизии", "Список, активность и готовность ревизий.",
             "Активировать, деактивировать или перезапустить выбранную ревизию.",
             _AZURE + "/rest/api/resource-manager/containerapps/container-apps-revisions"),
            ("Наблюдение", "Метрики, консольные и системные журналы при настроенной диагностике.",
             "Диагностика управляется отдельно.", _AZURE + "/azure/container-apps/observability"),
            ("Секреты", "Имена и ссылки на Key Vault, без значений.",
             "Обновить ссылку через managed identity; изменение секрета само по себе не создаёт ревизию.",
             _AZURE + "/azure/container-apps/manage-secrets"),
            ("Доступ", "Azure RBAC на конкретный ресурс; Azure Monitor и Key Vault отдельно.",
             "Выделить ограниченную роль для изменений.",
             _AZURE + "/azure/role-based-access-control/built-in-roles/containers"),
        ],
    ),
    "render": _provider(
        "Render", "Веб-сервисы, фоновые процессы и REST API.", _RENDER + "/authentication",
        [("workspace_id", "ID рабочей области", "ID владельца ресурса в Render API (ownerId)."),
         ("service_id", "ID сервиса", "ID из Render Dashboard или API, начинается с srv-.")],
        [
            ("Сервис", "Тип, URL, источник сборки, настройки запуска, состояние и ownerId.",
             "PATCH конфигурации; для выката запустить отдельный деплой.", _RENDER + "/update-service"),
            ("Деплои", "История и состояние, Git-коммит или образ.",
             "Запустить деплой и дождаться конечного статуса.", _RENDER + "/create-deploy"),
            ("Метрики", "Ресурсные показатели при доступности для типа сервиса, области и прав.",
             "Метрики не редактируются.", _RENDER + "/metrics-1"),
            ("Переменные", "Использовать имена; API может вернуть значения, которые мы не отображаем.",
             "Изменить конкретный ключ, а не заменять весь набор.", _RENDER + "/update-env-var"),
            ("Доступ", "Проверять ownerId и права API.",
             "Только явные разрешения; ключи и значения не передавать в интерфейс.", _RENDER + "/authentication"),
        ],
    ),
}
