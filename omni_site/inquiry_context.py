"""Public inquiry links: curated destinations and bounded campaign attribution."""
from urllib.parse import urlencode

from omni_site.case_library import CASE_BY_SLUG
from omni_site.services_catalog import SERVICE_BY_SLUG
from omni_site.solution_journeys import BY_SLUG

TOPICS = (
    "CRM / управление бизнесом",
    "Telegram Bot / Mini App",
    "AI / автоматизация",
    "AI / интеллектуальные системы",
    "Веб-портал / Full-Stack",
    "Другая задача",
)
BRIEF_STAGES = {
    "idea": "Есть идея, нужен план",
    "build": "Нужно создать первую рабочую версию",
    "evolve": "Есть система, нужно улучшить или связать",
    "unsure": "Пока не определились",
}


def brief_stage(value: str) -> str:
    """Allow only the curated stage codes, never arbitrary query copy."""
    return value if value in BRIEF_STAGES else ""


UTM_FIELDS = ("utm_source", "utm_medium", "utm_campaign")
CASE_TOPICS = {
    "client-workspace": TOPICS[0],
    "graph-studio": TOPICS[1],
    "food-porn": TOPICS[1],
    "automation-studio": TOPICS[2],
}
PUBLIC_SOURCES = {
    "/demo/blueprint": "Архитектурный бриф",
    **{"/cases/" + slug: case.title for slug, case in CASE_BY_SLUG.items()},
    **{"/services/" + slug: service.title for slug, service in SERVICE_BY_SLUG.items()},
    **{"/demo/" + slug: journey.title for slug, journey in BY_SLUG.items()},
}
DIRECT_PATHS = frozenset(("/", "/studio", "/studio/"))


def known_source(path: str) -> str:
    return path if path in PUBLIC_SOURCES or path in DIRECT_PATHS else "/studio"


def topic_for(path: str, supplied: str) -> str:
    path = known_source(path)
    if path.startswith("/services/"):
        return SERVICE_BY_SLUG[path.removeprefix("/services/")].lead_topic
    if path.startswith("/cases/"):
        return CASE_TOPICS.get(path.removeprefix("/cases/"), "")
    if path != "/demo/blueprint" and path.startswith("/demo/"):
        service = BY_SLUG[path.removeprefix("/demo/")].service_url.removeprefix("/services/")
        return SERVICE_BY_SLUG[service].lead_topic
    return supplied if supplied in TOPICS else ""


def campaign(params) -> dict[str, str]:
    # Keep only attribution identifiers, not arbitrary search parameters or long input.
    data = {}
    for key in UTM_FIELDS:
        value = params.get(key, "").strip()
        if value and len(value) <= 80 and all(c.isalnum() or c in "-_." for c in value):
            data[key] = value
    return data


def inquiry_url(path: str, params=None, *, topic: str = "") -> str:
    data = {}
    if topic in TOPICS:
        data["topic"] = topic
    if path in PUBLIC_SOURCES:
        data["from_page"] = path
    if params:
        data.update(campaign(params))
    suffix = "?" + urlencode(data) if data else ""
    return "/studio" + suffix + "#contact"
