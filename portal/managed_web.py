"""First-party web products and bounded service-to-service requests.

The web product remains the authority for its public content and counters.
No client accounts, progress, personal metrics or provider secrets cross here.
"""
from __future__ import annotations

import os
import re
from typing import Annotated, Literal
from urllib.parse import urlencode

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

GENOS_ORIGIN = "https://gen-os-production.up.railway.app"
GENOS_REPO = "https://github.com/BondarevEugene/GEN-OS"
GENOS_TARGET = {
    "project_id": "6fcc8700-232c-4077-8ef9-d53393356d03",
    "environment_id": "e52f898a-7c63-4885-b73f-fa9349c6d105",
    "service_id": "f373562c-8c44-4951-bc14-083a06c88cee",
}
GENOS_RESOURCE = "8f7eba06-caf8-4bb2-994a-c80bd077ba5c"
RAILWAY_URL = (
    f'https://railway.com/project/{GENOS_TARGET["project_id"]}/service/{GENOS_TARGET["service_id"]}'
    f'?environmentId={GENOS_TARGET["environment_id"]}'
)
NUMEROLOGY_ORIGIN = "https://numerologyportal-production.up.railway.app"
NUMEROLOGY_REPO = "https://github.com/BondarevEugene/numerology_project"
NUMEROLOGY_TARGET = {
    "project_id": GENOS_TARGET["project_id"],
    "environment_id": GENOS_TARGET["environment_id"],
    "service_id": "91a9b95a-8f7c-4996-9fad-bdad15666d7e",
}
NUMEROLOGY_RESOURCE = "3159c975-628a-4b38-bfd9-3fdfb89a8332"
NUMEROLOGY_RAILWAY = (
    f'https://railway.com/project/{NUMEROLOGY_TARGET["project_id"]}/service/{NUMEROLOGY_TARGET["service_id"]}'
    f'?environmentId={NUMEROLOGY_TARGET["environment_id"]}'
)
TOKEN_ENV = "OMNI_GENOS_MANAGEMENT_TOKEN"
API_BASE = "/api/ops/v1"
MAX_RESPONSE = 128 * 1024
FIELDS = {
    "page_title": ("Заголовок страницы", 80),
    "meta_description": ("Описание для поисковых систем", 160),
    "hero_eyebrow": ("Надзаголовок первого экрана", 80),
    "hero_intro": ("Вводная первого экрана", 240),
    "hero_cta": ("Основная кнопка", 50),
}
SOURCES = ("instagram", "facebook", "google", "telegram", "linkedin", "other")
MEDIUMS = ("paid", "social", "organic", "referral")
SLUG = re.compile(r"^[a-z0-9_-]{1,50}$", re.ASCII)
Number = Annotated[int, Field(ge=0, le=2**53)]
ShortText = Annotated[str, Field(min_length=1, max_length=240)]


class Payload(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")


class Status(Payload):
    version: Literal["1"]
    product: Literal["gen-os"]
    status: Literal["ok"]
    capabilities: list[Literal["status", "content", "catalog", "analytics"]] = Field(max_length=8)


class Content(Payload):
    revision: Number
    published_revision: Number
    draft: dict[str, ShortText]
    published: dict[str, ShortText]
    defaults: dict[str, ShortText]
    # Upstream display metadata deliberately stays on the service; use fixed
    # field limits on both sides rather than trusting arbitrary remote fields.


class Catalog(Payload):
    source: Literal["O*NET 30.3"]
    occupations: Number
    skills: Number
    methods: Number
    method_bindings: Number
    occupations_with_method: Number
    body_goals: Number
    body_exercises: Number
    soul_practices: Number


class Campaign(Payload):
    source: Literal["instagram", "facebook", "google", "telegram", "linkedin", "other"]
    medium: Literal["paid", "social", "organic", "referral"]
    campaign: str = Field(pattern=r"^[a-z0-9_-]{1,50}$", max_length=50)
    landing_views: Number


class Analytics(Payload):
    available: bool
    reason: Literal["not_collected", "storage_unavailable"] | None = None
    period_days: int | None = Field(default=None, ge=1, le=90)
    from_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    through_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    landing_views: Number | None = None
    visitors: None = None
    conversions: None = None
    campaigns: list[Campaign] = Field(default_factory=list, max_length=100)
    truncated: bool = False


READS = {"status": Status, "catalog": Catalog, "content": Content, "analytics": Analytics}
WRITES = {"content/draft": Content, "content/publish": Content}
DOCS = (
    ("GET", "/status", "Доступность и версия контракта", "status"),
    ("GET", "/catalog", "Реальные размеры справочников и покрытие навыков", "catalog"),
    ("GET", "/content", "Поля, черновик, публикация и ревизия", "content"),
    ("POST", "/content/draft", "Редактировать черновик: revision, values", ""),
    ("POST", "/content/publish", "Опубликовать явным действием: revision", ""),
    ("GET", "/analytics", "Агрегированные рекламные переходы без идентификации", "analytics"),
)


class ManagementError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def configured() -> bool:
    secret = os.getenv(TOKEN_ENV, "")
    return re.fullmatch(r"[A-Za-z0-9_-]{32,128}", secret, re.ASCII) is not None


def validate_copy(values: dict[str, str]) -> dict[str, str]:
    if set(values) != set(FIELDS):
        raise ManagementError("invalid")
    cleaned = {}
    for key, value in values.items():
        if not isinstance(value, str):
            raise ManagementError("invalid")
        value = value.strip()
        if not value or len(value) > FIELDS[key][1] or any(ord(c) < 32 for c in value):
            raise ManagementError("invalid")
        cleaned[key] = value
    return cleaned


def campaign_url(source: str, medium: str, campaign: str) -> str:
    if source not in SOURCES or medium not in MEDIUMS or not SLUG.fullmatch(campaign):
        raise ManagementError("invalid_campaign")
    return GENOS_ORIGIN + "/?" + urlencode({
        "utm_source": source, "utm_medium": medium, "utm_campaign": campaign,
    })


def call(method: str, endpoint: str, body: dict | None = None) -> dict:
    """Allowlist exact methods, a fixed HTTPS origin, and an explicit response schema."""
    schema = (READS if method == "GET" else WRITES if method == "POST" else {}).get(endpoint)
    if schema is None or not configured():
        raise ManagementError("unconfigured" if schema is not None else "invalid")
    if method == "POST":
        expected = {"revision", "values"} if endpoint == "content/draft" else {"revision"}
        if not isinstance(body, dict) or set(body) != expected or type(body["revision"]) is not int:
            raise ManagementError("invalid")
        if not 0 <= body["revision"] <= 2**53:
            raise ManagementError("invalid")
        if endpoint == "content/draft":
            if not isinstance(body["values"], dict):
                raise ManagementError("invalid")
            body = {"revision": body["revision"], "values": validate_copy(body["values"])}
    try:
        with (
            httpx.Client(timeout=8, follow_redirects=False, trust_env=False) as client,
            client.stream(
                method, GENOS_ORIGIN + API_BASE + "/" + endpoint,
                json=body if method == "POST" else None,
                headers={"Authorization": "Bearer " + os.environ[TOKEN_ENV], "Accept": "application/json"},
            ) as response,
        ):
            if response.status_code == 409:
                raise ManagementError("conflict")
            if response.status_code in (401, 403):
                raise ManagementError("unauthorized")
            if response.status_code == 503:
                raise ManagementError("unavailable")
            if response.status_code in (400, 422):
                raise ManagementError("invalid")
            if response.status_code != 200:
                raise ManagementError("unavailable")
            chunks = bytearray()
            for chunk in response.iter_bytes(chunk_size=8192):
                chunks.extend(chunk)
                if len(chunks) > MAX_RESPONSE:
                    raise ManagementError("unavailable")
        result = schema.model_validate_json(bytes(chunks)).model_dump()
        if schema is Content:
            for key in ("draft", "published", "defaults"):
                result[key] = validate_copy(result[key])
        return result
    except (httpx.HTTPError, ValidationError, ValueError):
        raise ManagementError("unavailable") from None
