"""Editorial cloud hosting offers, independent of operator connections."""
from dataclasses import dataclass

from fastapi import Request
from fastapi.templating import Jinja2Templates


@dataclass(frozen=True)
class CloudPlatform:
    key: str
    name: str
    use_case: str
    description: str
    architecture: tuple[str, str, str]
    docs_url: str


CLOUD_PLATFORMS = (
    CloudPlatform(
        "railway", "Railway", "Небольшие продукты и быстрый старт",
        "Разместим Telegram-бота, API и фоновые задачи в одном проекте. "
        "Свяжем сервисы с PostgreSQL и настроим сборку из GitHub или Docker.",
        ("GitHub / Docker", "Railway Service", "PostgreSQL / worker"),
        "https://docs.railway.com/services",
    ),
    CloudPlatform(
        "gcp", "Google Cloud Run", "Контейнеры для API и событий",
        "Развернём HTTP-сервис или задачу из контейнера. Для Telegram-бота подойдёт "
        "вебхук; для постоянного фонового процесса подберём отдельную схему. "
        "При необходимости подключим Cloud SQL и настроим журналирование.",
        ("Artifact Registry", "Cloud Run", "Cloud SQL / Logging"),
        "https://docs.cloud.google.com/run/docs/overview/what-is-cloud-run",
    ),
    CloudPlatform(
        "aws", "AWS ECS на Fargate", "Продукты с несколькими сервисами",
        "Разделим API и фоновые процессы на задачи ECS. Подготовим сеть и роли "
        "доступа, подключим наблюдение; базу и хранилище выберем отдельно.",
        ("Amazon ECR", "ECS / Fargate", "RDS / CloudWatch"),
        "https://docs.aws.amazon.com/AmazonECS/latest/developerguide/AWS_Fargate.html",
    ),
    CloudPlatform(
        "azure", "Azure Container Apps", "Для команд, уже работающих в Azure",
        "Разместим контейнеры, настроим рабочие и тестовые окружения. "
        "При необходимости подключим корпоративный доступ и обработку событий из очереди.",
        ("Container Registry", "Container Apps", "Service Bus / Monitor"),
        "https://learn.microsoft.com/en-us/azure/container-apps/overview",
    ),
    CloudPlatform(
        "render", "Render", "Веб-приложения и отдельные воркеры",
        "Подключим репозиторий или образ и запустим веб-сервис. "
        "Фоновые задачи и PostgreSQL вынесем отдельно, если этого требует приложение.",
        ("Git / Docker", "Render Web Service", "Worker / PostgreSQL"),
        "https://render.com/docs/web-services",
    ),
)


def render_cloud_public(request: Request, templates: Jinja2Templates):
    """Render a static service offer without reading account or provider data."""
    return templates.TemplateResponse(
        request=request, name="cloud_integrations.html",
        context={"platforms": CLOUD_PLATFORMS},
    )
