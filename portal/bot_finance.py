"""Read reports prepared by each bot's Mini CRM; no central financial calculations."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from portal.platform_roles import role_ids

REPORT_PATH = "/internal/omni/v1/finance"
MAX_RESPONSE = 200 * 1024
REPORT_READ_TIMEOUT_SECONDS = 20
PERIOD_LIMIT = {"month": 12, "quarter": 4, "half": 2, "year": 1}
MONTHS = (
    "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
    "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь",
)
PERIOD_OPTIONS = (
    ("Месяц", tuple((f"month-{i}", name) for i, name in enumerate(MONTHS, 1))),
    ("Квартал", tuple((f"quarter-{i}", f"{i}-й квартал") for i in range(1, 5))),
    ("Полугодие", (("half-1", "1-е полугодие"), ("half-2", "2-е полугодие"))),
    ("Год", (("year-1", "Весь год"),)),
)
KEY = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
SECRET = re.compile(r"[0-9a-f]{64}")
SHORT_LABEL = Annotated[str, Field(min_length=1, max_length=80)]
CELL = Annotated[str, Field(max_length=180)]


class Period(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["month", "quarter", "half", "year"]
    year: int = Field(ge=2000, le=2100)
    index: int = Field(ge=1, le=12)

    @model_validator(mode="after")
    def limit(self):
        if self.index > PERIOD_LIMIT[self.kind]:
            raise ValueError("Invalid period index")
        return self

    @property
    def target(self) -> str:
        return f"{REPORT_PATH}?period={self.kind}&year={self.year}&index={self.index}"


class Table(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    title: str = Field(min_length=1, max_length=100)
    columns: list[SHORT_LABEL] = Field(min_length=1, max_length=16)
    rows: list[list[CELL]] = Field(max_length=120)
    note: str = Field(default="", max_length=250)

    @model_validator(mode="after")
    def rectangular(self):
        if any(len(row) != len(self.columns) for row in self.rows):
            raise ValueError("Invalid report shape")
        return self


class Report(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: Literal[1]
    bot_key: str = Field(min_length=1, max_length=64)
    generated_at: str = Field(min_length=20, max_length=40)
    period: Period
    tables: list[Table] = Field(min_length=1, max_length=24)


@dataclass(frozen=True)
class Source:
    bot_key: str
    title: str
    origin: str
    read_key: str = field(repr=False)


@dataclass(frozen=True)
class Result:
    source: Source
    report: Report | None = None
    generated_label: str = ""
    timed_out: bool = False


def period_from_form(bucket: str, year: int | None, *, today: datetime | None = None) -> Period:
    today = today or datetime.now(ZoneInfo("Europe/Kyiv"))
    kind, idx = (bucket or f"month-{today.month}").split("-", 1)
    if not idx.isascii() or not idx.isdecimal() or len(idx) > 2:
        raise ValueError("Invalid period index")
    return Period(kind=kind, year=year if year is not None else today.year, index=int(idx))


def finance_operator_ids() -> set[str]:
    return role_ids("finance")


def finance_allowed(request, user):
    """Legacy finance access OR a specifically granted financial/marketing operation."""
    if user.id.lower() in finance_operator_ids():
        return True
    from urllib.parse import parse_qs

    from portal.rbac import grants_for, permitted, requirements

    query = parse_qs(request.url.query, keep_blank_values=True)
    req = requirements(request.method, request.url.path, query)
    if req is None or not req[0] & {"finance", "accounting", "marketing"}:
        return False
    return permitted(grants_for(user.id), request.method, request.url.path, query)


def source_configuration() -> tuple[Source, ...]:
    raw = os.getenv("OMNI_BOT_FINANCE_SOURCES", "").strip()
    if not raw:
        return ()
    if len(raw) > 12_000:
        raise ValueError("Invalid finance configuration")
    rows = json.loads(raw)
    if not isinstance(rows, list) or len(rows) > 12:
        raise ValueError("Invalid finance sources")
    sources = []
    seen_keys, seen_origins = set(), set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"bot_key", "title", "origin", "read_key"}:
            raise ValueError("Invalid finance source")
        key, title, origin, secret = (row[k] for k in ("bot_key", "title", "origin", "read_key"))
        if (not all(isinstance(v, str) for v in (key, title, origin, secret))
                or not KEY.fullmatch(key) or key in seen_keys or not (1 <= len(title.strip()) <= 64)
                or not SECRET.fullmatch(secret) or not (9 <= len(origin) <= 260)):
            raise ValueError("Invalid finance source")
        if not re.fullmatch(r"https://[A-Za-z0-9.-]+/?", origin):
            raise ValueError("Invalid finance origin")
        url = urlsplit(origin)
        if not url.hostname or "." not in url.hostname or url.hostname in seen_origins:
            raise ValueError("Invalid finance origin")
        sources.append(Source(key, title.strip(), origin.rstrip("/"), secret))
        seen_keys.add(key)
        seen_origins.add(url.hostname)
    return tuple(sources)


def report_headers(source: Source, period: Period, *, stamp: str) -> dict[str, str]:
    message = f"{stamp}.GET.{period.target}".encode("ascii")
    signature = hmac.new(source.read_key.encode("ascii"), message, hashlib.sha256).hexdigest()
    return {"X-Omni-Timestamp": stamp, "X-Omni-Signature": signature, "Accept": "application/json"}


def read_report(client: httpx.Client, source: Source, period: Period) -> Result:
    try:
        with client.stream("GET", source.origin + period.target,
                           headers=report_headers(source, period, stamp=str(int(time.time())))) as response:
            response.raise_for_status()
            if response.headers.get("content-type", "").split(";", 1)[0] != "application/json":
                raise ValueError("Invalid response type")
            data = bytearray()
            for chunk in response.iter_bytes(chunk_size=16_384):
                data.extend(chunk)
                if len(data) > MAX_RESPONSE:
                    raise ValueError("Report exceeds limit")
        report = Report.model_validate_json(data)
        if type(report.version) is not int or report.bot_key != source.bot_key or report.period != period:
            raise ValueError("Incorrect report identity")
        generated = datetime.fromisoformat(report.generated_at)
        if generated.tzinfo is None or abs(datetime.now(UTC) - generated) > timedelta(minutes=5):
            raise ValueError("Not a recent report")
        label = generated.astimezone(ZoneInfo("Europe/Kyiv")).strftime("%d.%m.%Y, %H:%M · Киев")
        return Result(source, report, label)
    except httpx.TimeoutException:
        return Result(source, timed_out=True)
    except (httpx.HTTPError, ValidationError, ValueError):
        return Result(source)


def read_reports(sources: tuple[Source, ...], period: Period) -> list[Result]:
    if not sources:
        return []
    with (httpx.Client(timeout=httpx.Timeout(REPORT_READ_TIMEOUT_SECONDS, connect=3), follow_redirects=False, trust_env=False) as client,
          ThreadPoolExecutor(max_workers=4) as workers):
        return list(workers.map(lambda source: read_report(client, source, period), sources))
