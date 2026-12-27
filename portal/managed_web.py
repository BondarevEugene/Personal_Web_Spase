"""First-party web products and bounded service-to-service requests.

The web product remains the authority for its public content and counters.
No client accounts, progress, personal metrics or provider secrets cross here.
"""
from __future__ import annotations

import json
import os
import re
from secrets import compare_digest
from time import monotonic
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
NUMEROLOGY_READ_TOKEN_ENV = "OMNI_NUMEROLOGY_MANAGEMENT_TOKEN"
NUMEROLOGY_WRITE_TOKEN_ENV = "OMNI_NUMEROLOGY_WRITE_TOKEN"
NUMEROLOGY_MAX_RESPONSE = 32 * 1024
NUMEROLOGY_COUNTS = {
    "accounts": "Аккаунты", "readings": "Сохранённые расчёты",
    "routes": "Маршруты развития", "telegram_links": "Привязки Telegram",
    "observations": "Наблюдения", "lila_games": "Игры Лила",
    "reflections": "Рефлексии", "goals": "Цели", "published_articles": "Опубликованные материалы",
}
NUMEROLOGY_FEATURES = {
    "public_library": "Публичная библиотека",
    "daily_focus": "Фокус дня", "atlas": "Атлас",
    "personality": "Личность", "scientific_profile": "Научный профиль",
    "reflection": "Рефлексия", "change_route": "Маршрут перемен",
    "cycles": "Циклы", "pair": "Совместимость",
    "portrait": "Портрет личности", "lila": "Лила",
    "development_book": "Книга развития", "situation_library": "Библиотека ситуаций",
}
NUMEROLOGY_REVISION = re.compile(r"[0-9a-f]{64}", re.ASCII)
API_BASE = "/api/ops/v1"
MAX_RESPONSE = 128 * 1024
MAX_HISTORY_RESPONSE = 160 * 1024  # 50 bounded UTF-8 public revisions + baseline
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


class NumerologyPayload(BaseModel):
    # This is a new, versioned fixed contract. A payload carrying unrecognised
    # keys (including client data) is rejected entirely rather than displayed.
    model_config = ConfigDict(strict=True, extra="forbid")


class NumerologyStatus(NumerologyPayload):
    version: Literal["1"]
    product: Literal["numerology"]
    status: Literal["ok"]
    scope: Literal["aggregate:read"]
    capabilities: list[Literal["aggregate:read", "features:write"]] = Field(min_length=1, max_length=2)
    counts: dict[str, Number] = Field(max_length=len(NUMEROLOGY_COUNTS))
    features: dict[str, bool] = Field(min_length=len(NUMEROLOGY_FEATURES), max_length=len(NUMEROLOGY_FEATURES))
    revision: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")


class NumerologyFeatures(NumerologyPayload):
    version: Literal["1"]
    product: Literal["numerology"]
    status: Literal["ok"]
    features: dict[str, bool] = Field(min_length=len(NUMEROLOGY_FEATURES), max_length=len(NUMEROLOGY_FEATURES))
    revision: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")


COMMERCE_MODES = {"pilot": "Бесплатно для всех", "sandbox": "Проверка оплаты (тест)", "paid": "Оплата за полный PDF", "paused": "Приостановить продажи"}
COMMERCE_STATES = {"pending": "Ожидает оплаты", "approved": "Оплачен", "sandbox_approved": "Проверен тест", "declined": "Не оплачен", "refunded": "Возвращён", "duplicate": "Повторная оплата"}


class NumerologyCommerce(NumerologyPayload):
    version: Literal["1"]
    product: Literal["portrait_pdf"]
    currency: Literal["UAH"]
    mode: Literal["pilot", "sandbox", "paid", "paused"]
    price_minor: int = Field(ge=0, le=10000000)
    revision: Number
    ready: bool
    counts: dict[str, Number] = Field(min_length=len(COMMERCE_STATES), max_length=len(COMMERCE_STATES))
    collected_minor: Number


class Status(Payload):
    version: Literal["1"]
    product: Literal["gen-os"]
    status: Literal["ok"]
    capabilities: list[Literal["status", "content", "catalog", "analytics"]] = Field(max_length=8)
    extensions: list[Literal["content_history", "analytics_totals"]] = Field(default_factory=list, max_length=8)


class LaunchFlags(Payload):
    google_calendar: bool
    jooble: bool


class LaunchConfigured(Payload):
    google: bool
    facebook: bool
    email: bool
    google_calendar: bool
    jooble: bool
    telegram: bool
    telegram_dispatch: bool
    notification_worker: bool


class Launch(Payload):
    revision: Number
    flags: LaunchFlags
    configured: LaunchConfigured
    access: Literal["invitation_only"]
    key_login: Literal[True]
    delivery_verified: Literal[False]


class Content(Payload):
    revision: Number
    published_revision: Number
    draft: dict[str, ShortText]
    published: dict[str, ShortText]
    defaults: dict[str, ShortText]
    # Upstream display metadata deliberately stays on the service; use fixed
    # field limits on both sides rather than trusting arbitrary remote fields.


class HistoryEntry(Payload):
    revision: Number
    published_at: str | None = Field(default=None, max_length=40)
    content: dict[str, ShortText]


class History(Payload):
    revision: Number
    published_revision: Number
    retention: int = Field(ge=1, le=50)
    entries: list[HistoryEntry] = Field(max_length=51)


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
    total_landing_views: Number | None = None
    tagged_landing_views: Number | None = None
    total_counting_since: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    visitors: None = None
    conversions: None = None
    campaigns: list[Campaign] = Field(default_factory=list, max_length=100)
    truncated: bool = False


READS = {"status": Status, "catalog": Catalog, "content": Content, "analytics": Analytics,
         "content/history": History, "launch": Launch}
WRITES = {"content/draft": Content, "content/publish": Content, "content/restore": Content, "launch/settings": Launch}
DOCS = (
    ("GET", "/status", "Доступность и версия контракта", "status"),
    ("GET", "/catalog", "Реальные размеры справочников и покрытие навыков", "catalog"),
    ("GET", "/content", "Поля, черновик, публикация и ревизия", "content"),
    ("POST", "/content/draft", "Редактировать черновик: revision, values", ""),
    ("POST", "/content/publish", "Опубликовать явным действием: revision", ""),
    ("GET", "/content/history", "История публикаций и исходный текст", "content/history"),
    ("POST", "/content/restore", "Вернуть публикацию в черновик: revision, source_revision", ""),
    ("GET", "/launch", "Готовность подключения и действующие ограничения", "launch"),
    ("POST", "/launch/settings", "Обратимые переключатели внешних функций", ""),
    ("GET", "/analytics", "Агрегированные рекламные переходы без идентификации", "analytics"),
)


class ManagementError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def configured() -> bool:
    secret = os.getenv(TOKEN_ENV, "")
    return re.fullmatch(r"[A-Za-z0-9_-]{32,128}", secret, re.ASCII) is not None


def _numerology_token(name: str) -> str:
    token = os.getenv(name, "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token, re.ASCII):
        return ""
    # Product credentials must never be reused for the other service.
    genos_token = os.getenv(TOKEN_ENV, "")
    if genos_token and compare_digest(token.encode(), genos_token.encode()):
        return ""
    return token


def numerology_configured(*, write: bool = False) -> bool:
    read_token = _numerology_token(NUMEROLOGY_READ_TOKEN_ENV)
    if not write:
        return bool(read_token)
    write_token = _numerology_token(NUMEROLOGY_WRITE_TOKEN_ENV)
    return bool(read_token and write_token and not compare_digest(read_token, write_token))


def _strict_json_pairs(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate key")
        value[key] = item
    return value


def _reject_json_constant(_value):
    raise ValueError("non-finite JSON")


def numerology_call(method: str, endpoint: str, body: dict | None = None) -> dict:
    """Independent read/write bearer tokens; one fixed origin, exact contract."""
    schema = {("GET", "status"): NumerologyStatus,
              ("POST", "features"): NumerologyFeatures,
              ("GET", "commerce"): NumerologyCommerce, ("POST", "commerce"): NumerologyCommerce}.get((method, endpoint))
    if schema is None:
        raise ManagementError("invalid")
    if method == "GET" and body is not None:
        raise ManagementError("invalid")
    if method == "POST" and endpoint == "commerce":
        if (type(body) is not dict or set(body) != {"revision", "mode", "price_minor", "confirm"}
                or type(body["revision"]) is not int or not 0 <= body["revision"] <= 2**53
                or type(body["price_minor"]) is not int or not 0 <= body["price_minor"] <= 10000000
                or not isinstance(body["mode"],str) or body["mode"] not in COMMERCE_MODES or body["confirm"] is not True):
            raise ManagementError("invalid")
    elif method == "POST":
        if (type(body) is not dict or set(body) != {"revision", "flags"}
                or not isinstance(body["revision"], str)
                or not NUMEROLOGY_REVISION.fullmatch(body["revision"])):
            raise ManagementError("invalid")
        flags = body["flags"]
        if (type(flags) is not dict or not flags or not set(flags) <= set(NUMEROLOGY_FEATURES)
                or any(type(value) is not bool for value in flags.values())):
            raise ManagementError("invalid")
    if not numerology_configured(write=method == "POST"):
        raise ManagementError("unconfigured")
    token = _numerology_token(NUMEROLOGY_WRITE_TOKEN_ENV if method == "POST" else NUMEROLOGY_READ_TOKEN_ENV)
    try:
        with (
            httpx.Client(timeout=8, follow_redirects=False, trust_env=False) as client,
            client.stream(method, NUMEROLOGY_ORIGIN + API_BASE + "/" + endpoint,
                          json=body if method == "POST" else None,
                          headers={"Authorization": "Bearer " + token, "Accept": "application/json"}) as response,
        ):
            if response.status_code == 409:
                raise ManagementError("conflict")
            if response.status_code in (401, 403):
                raise ManagementError("unauthorized")
            if response.status_code == 404:
                raise ManagementError("unsupported")
            if response.status_code in (400, 422):
                raise ManagementError("invalid")
            if response.status_code != 200:
                raise ManagementError("unavailable")
            chunks = bytearray()
            for chunk in response.iter_bytes(chunk_size=8192):
                chunks.extend(chunk)
                if len(chunks) > NUMEROLOGY_MAX_RESPONSE:
                    raise ManagementError("unavailable")
        document = json.loads(bytes(chunks).decode("utf-8"),
                              object_pairs_hook=_strict_json_pairs, parse_constant=_reject_json_constant)
        result = schema.model_validate(document).model_dump()
        if schema is NumerologyCommerce:
            if set(result["counts"]) != set(COMMERCE_STATES):
                raise ManagementError("unavailable")
            if method == "POST" and (result["mode"] != body["mode"] or result["price_minor"] != body["price_minor"] or result["revision"] != body["revision"] + 1):
                raise ManagementError("unavailable")
            return result
        if set(result["features"]) != set(NUMEROLOGY_FEATURES):
            raise ManagementError("unavailable")
        if not NUMEROLOGY_REVISION.fullmatch(result["revision"]):
            raise ManagementError("unavailable")
        if schema is NumerologyStatus:
            caps = result["capabilities"]
            if "aggregate:read" not in caps or len(caps) != len(set(caps)):
                raise ManagementError("unavailable")
            if not set(result["counts"]) <= set(NUMEROLOGY_COUNTS):
                raise ManagementError("unavailable")
        else:
            if any(result["features"][key] is not value for key, value in body["flags"].items()):
                raise ManagementError("unavailable")
        return result
    except (httpx.HTTPError, ValidationError, ValueError, UnicodeError, RecursionError):
        raise ManagementError("unavailable") from None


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
        expected = ({"revision", "values"} if endpoint == "content/draft" else
                    {"revision", "source_revision"} if endpoint == "content/restore" else
                    {"revision", "flags"} if endpoint == "launch/settings" else {"revision"})
        if not isinstance(body, dict) or set(body) != expected or type(body["revision"]) is not int:
            raise ManagementError("invalid")
        if not 0 <= body["revision"] <= 2**53:
            raise ManagementError("invalid")
        if endpoint == "content/restore" and (type(body["source_revision"]) is not int
                                               or not 0 <= body["source_revision"] <= 2**53):
            raise ManagementError("invalid")
        if endpoint == "launch/settings":
            flags = body["flags"]
            if type(flags) is not dict or set(flags) != {"google_calendar", "jooble"} or any(type(v) is not bool for v in flags.values()):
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
            if response.status_code == 404 and endpoint in ("content/history", "content/restore", "launch", "launch/settings"):
                raise ManagementError("unsupported")
            if response.status_code in (400, 422):
                raise ManagementError("invalid")
            if response.status_code != 200:
                raise ManagementError("unavailable")
            chunks = bytearray()
            for chunk in response.iter_bytes(chunk_size=8192):
                chunks.extend(chunk)
                if len(chunks) > (MAX_HISTORY_RESPONSE if schema is History else MAX_RESPONSE):
                    raise ManagementError("unavailable")
        model = schema.model_validate_json(bytes(chunks))
        result = model.model_dump()
        if schema is Status and "extensions" not in model.model_fields_set:
            result.pop("extensions")
        if schema is Analytics:
            for key in ("total_landing_views", "tagged_landing_views", "total_counting_since"):
                if key not in model.model_fields_set:
                    result.pop(key)
            total, tagged, since = (result.get(key) for key in (
                "total_landing_views", "tagged_landing_views", "total_counting_since",
            ))
            if (total is None) != (tagged is None) or (total is None) != (since is None):
                raise ManagementError("unavailable")
            if total is not None and tagged > total:
                raise ManagementError("unavailable")
        if schema is History:
            for row in result["entries"]:
                row["content"] = validate_copy(row["content"])
        if schema is Content:
            for key in ("draft", "published", "defaults"):
                result[key] = validate_copy(result[key])
        return result
    except (httpx.HTTPError, ValidationError, ValueError):
        raise ManagementError("unavailable") from None



def check_landing(product):
    """Explicit check of public root using HEAD, never a tagged/countable GET."""
    origin = {"gen-os": GENOS_ORIGIN, "numerology": NUMEROLOGY_ORIGIN}.get(product)
    if origin is None:
        raise ManagementError("invalid")
    started = monotonic()
    try:
        with httpx.Client(timeout=5, follow_redirects=False, trust_env=False) as client:
            response = client.head(origin + "/")
        return {"state": "response", "http_status": response.status_code,
                "duration_ms": min(120000, int((monotonic() - started) * 1000))}
    except httpx.HTTPError:
        return {"state": "unavailable", "http_status": None, "duration_ms": None}


def observe(product, *, owner=False):
    """Return bounded diagnostics; never persist content copy or campaign dimensions."""
    result = {"landing": check_landing(product)}
    if product == "numerology":
        result.update({"catalog": {"state": "unsupported"},
                       "analytics": {"state": "unsupported"}, "cms": {"state": "unsupported"}})
        if not numerology_configured():
            return {**result, "api": {"state": "unconfigured"}}
        try:
            status = numerology_call("GET", "status")
            return {**result, "api": {"state": "ok", "version": status["version"],
                                     "scope": status["scope"], "capabilities": status["capabilities"]},
                    "numerology": {"counts": status["counts"], "features": status["features"],
                                   "revision": status["revision"], "features_state": "ok"}}
        except ManagementError as error:
            return {**result, "api": {"state": error.code}}
    if product != "gen-os":
        return {**result, "api": {"state": "unsupported"}, "catalog": {"state": "unsupported"},
                "analytics": {"state": "unsupported"}, "cms": {"state": "unsupported"}}
    if not configured():
        return {**result, "api": {"state": "unconfigured"}, "catalog": {"state": "not_checked"},
                "analytics": {"state": "not_checked"}, "cms": {"state": "not_checked"}}
    try:
        status = call("GET", "status")
        result["api"] = {"state": "ok", "version": status["version"],
                         "extensions": status.get("extensions", [])}
    except ManagementError as error:
        return {**result, "api": {"state": error.code}, "catalog": {"state": "not_checked"},
                "analytics": {"state": "not_checked"}, "cms": {"state": "not_checked"}}
    for section, endpoint in (("catalog", "catalog"), ("analytics", "analytics"), ("cms", "content")):
        if section == "cms" and not owner:
            result[section] = {"state": "not_checked"}
            continue
        try:
            data = call("GET", endpoint)
            if section == "cms":
                result[section] = {"state": "ok", "revision": data["revision"],
                                   "published_revision": data["published_revision"],
                                   "draft_changes": sum(data["draft"][key] != data["published"][key] for key in FIELDS)}
            elif section == "analytics":
                result[section] = {"state": "ok" if data["available"] else "unavailable",
                                   **{key: data.get(key) for key in (
                                       "landing_views", "from_date", "through_date", "total_landing_views",
                                       "tagged_landing_views", "total_counting_since",
                                   )}}
            else:
                result[section] = {"state": "ok", **data}
        except ManagementError as error:
            result[section] = {"state": error.code}
    return result
