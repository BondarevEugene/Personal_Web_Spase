"""Strict read-only acquisition/receipt reports from first-party product services.

The sources retain all customer data. No report is posted to the accounting
register, or treated as an invoice, refund or settlement.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import func, select

from portal.accounting_register import AccountingBook, AccountingOperation, money
from portal.bot_finance import source_configuration
from portal.managed_web import (
    NUMEROLOGY_ORIGIN,
    NUMEROLOGY_READ_TOKEN_ENV,
    _numerology_token,
    _reject_json_constant,
    _strict_json_pairs,
)
from portal.marketing_campaigns import KYIV, cost_per_lead

FOOD_PATH = "/internal/omni/v1/marketing"
NUM_PATH = "/api/ops/v1/marketing"
MAX_RESPONSE = 128 * 1024
PRODUCTS = {"food_porn": "Food_Porn", "numerology": "Numerology"}
OFFERINGS = {
    "menu": "Меню", "kids_menu": "Детское меню", "gift": "Карта желаний",
    "video": "Видео", "little_legend": "Little Legend", "portrait_pdf": "PDF-портрет",
}
CHANNELS = {
    "instagram": "Instagram", "facebook": "Facebook", "threads": "Threads", "telegram": "Telegram",
    "google": "Google", "email": "Email", "partner": "Партнёр", "other": "Другой канал",
}
FOOD_CODE = re.compile(r"[A-Za-z0-9_-]{16}", re.ASCII)
NUM_CODE = re.compile(r"(" + "|".join(CHANNELS) + r")--num-[0-9a-f]{16}", re.ASCII)
Number = Annotated[int, Field(ge=0, le=2**53)]
DateString = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$", max_length=10)]
Coin = Literal["UAH", "USD", "EUR", "XTR"]


class Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Amount(Strict):
    currency: Coin
    minor: Number


def unique_currencies(amounts):
    if len({row.currency for row in amounts}) != len(amounts):
        raise ValueError("Duplicate currency")


class Campaign(Strict):
    code: str = Field(min_length=16, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    channel: Literal["instagram", "facebook", "threads", "telegram", "google", "email", "partner", "other"]
    offering: Literal["menu", "kids_menu", "gift", "video", "little_legend", "portrait_pdf"]
    archived: bool
    starts: Number
    actions: Number | None = None
    orders: Number
    paid_orders: Number
    gross: list[Amount] = Field(max_length=4)
    buyers: Number | None = None
    first_buyers: Number | None = None
    repeat_buyers: Number | None = None

    @model_validator(mode="after")
    def valid_amounts(self):
        unique_currencies(self.gross)
        if not self.paid_orders and any(row.minor for row in self.gross):
            raise ValueError("Receipts without paid orders")
        buyers = (self.buyers, self.first_buyers, self.repeat_buyers)
        if any(x is not None for x in buyers):
            if any(x is None for x in buyers) or self.first_buyers + self.repeat_buyers != self.buyers:
                raise ValueError("Inconsistent buyer counts")
            if self.buyers > self.paid_orders:
                raise ValueError("Buyers exceed orders")
        return self


class Unattributed(Strict):
    registrations: Number | None
    orders: Number
    paid_orders: Number
    gross: list[Amount] = Field(max_length=4)

    @model_validator(mode="after")
    def valid_amounts(self):
        unique_currencies(self.gross)
        if not self.paid_orders and any(row.minor for row in self.gross):
            raise ValueError("Receipts without paid orders")
        return self


class Report(Strict):
    version: Literal[1]
    product: Literal["food_porn", "numerology"]
    from_day: DateString
    through_day: DateString
    generated_at: str = Field(min_length=20, max_length=40)
    campaigns: list[Campaign] = Field(max_length=100)
    coverage: Literal["existing_attribution", "unattributed_only"]
    note_codes: list[Annotated[str, Field(pattern=r"^[a-z0-9_]+$", max_length=80)]] = Field(max_length=25)
    unattributed: Unattributed | None = None
    registration_counting_since: DateString | None = None

    @model_validator(mode="after")
    def identity(self):
        if type(self.version) is not int or len({c.code for c in self.campaigns}) != len(self.campaigns):
            raise ValueError("Duplicate campaign or invalid version")
        date.fromisoformat(self.from_day)
        date.fromisoformat(self.through_day)
        if self.registration_counting_since:
            date.fromisoformat(self.registration_counting_since)
        if self.coverage == "unattributed_only" and self.campaigns:
            raise ValueError("Contradictory coverage")
        if self.product == "food_porn":
            if self.unattributed is not None or any(
                not FOOD_CODE.fullmatch(c.code) or c.offering == "portrait_pdf"
                or c.channel not in {"instagram", "facebook", "telegram", "google", "other"}
                for c in self.campaigns
            ):
                raise ValueError("Wrong source identity")
        elif self.unattributed is None or any(
            not NUM_CODE.fullmatch(c.code) or not c.code.startswith(c.channel + "--")
            or c.offering != "portrait_pdf" or c.archived
            or any(row.currency not in {"UAH", "XTR"} for row in c.gross)
            for c in self.campaigns
        ):
            raise ValueError("Wrong source identity")
        return self


@dataclass(frozen=True)
class SourceResult:
    product: str
    state: str
    report: Report | None = None


def report_target(path: str, first: date, today: date) -> str:
    return f"{path}?from_day={first.isoformat()}&through_day={today.isoformat()}"


def load_report(client, product, origin, target, secret, first, today):
    if product == "food_porn":
        stamp = str(int(time.time()))
        signature = hmac.new(secret.encode("ascii"), f"{stamp}.GET.{target}".encode("ascii"),
                             hashlib.sha256).hexdigest()
        headers = {"X-Omni-Timestamp": stamp, "X-Omni-Signature": signature}
    else:
        headers = {"Authorization": "Bearer " + secret}
    headers["Accept"] = "application/json"
    try:
        with client.stream("GET", origin + target, headers=headers) as response:
            if response.status_code == 404:
                return SourceResult(product, "unsupported")
            if response.status_code in (401, 403):
                return SourceResult(product, "unauthorized")
            response.raise_for_status()
            if response.headers.get("content-type", "").split(";", 1)[0] != "application/json":
                raise ValueError("Unexpected content type")
            raw = bytearray()
            for chunk in response.iter_bytes(chunk_size=8192):
                raw.extend(chunk)
                if len(raw) > MAX_RESPONSE:
                    raise ValueError("Too large")
        payload = json.loads(raw, object_pairs_hook=_strict_json_pairs, parse_constant=_reject_json_constant)
        report = Report.model_validate(payload)
        generated = datetime.fromisoformat(report.generated_at)
        if (report.product != product or report.from_day != first.isoformat()
                or report.through_day != today.isoformat() or generated.tzinfo is None
                or abs(datetime.now(UTC) - generated) > timedelta(minutes=5)):
            raise ValueError("Wrong source, dates or freshness")
        return SourceResult(product, "ok", report)
    except (httpx.HTTPError, ValidationError, ValueError, TypeError, UnicodeError, RecursionError):
        return SourceResult(product, "unavailable")


def read_reports(first: date, today: date):
    results = {}
    sources = []
    try:
        food = next((s for s in source_configuration() if s.bot_key == "food_porn"), None)
    except (ValueError, TypeError):
        results["food_porn"] = SourceResult("food_porn", "unconfigured")
        food = None
    if food:
        sources.append(("food_porn", food.origin, report_target(FOOD_PATH, first, today), food.read_key))
    else:
        results["food_porn"] = SourceResult("food_porn", "unconfigured")
    token = _numerology_token(NUMEROLOGY_READ_TOKEN_ENV)
    if token:
        sources.append(("numerology", NUMEROLOGY_ORIGIN, report_target(NUM_PATH, first, today), token))
    else:
        results["numerology"] = SourceResult("numerology", "unconfigured")
    if sources:
        with (httpx.Client(timeout=httpx.Timeout(8, connect=3), follow_redirects=False, trust_env=False) as client,
              ThreadPoolExecutor(max_workers=2) as pool):
            futures = [pool.submit(load_report, client, *source, first, today) for source in sources]
            for future in futures:
                result = future.result()
                results[result.product] = result
    return [results[key] for key in PRODUCTS]


def direction(product: str, code: str) -> str:
    if product == "food_porn" and FOOD_CODE.fullmatch(code):
        return "ads:food:" + code
    if product == "numerology" and NUM_CODE.fullmatch(code):
        return "ads:num:" + code
    raise ValueError("Invalid campaign")


def accounting_rows(db, directions, first, today):
    """Signed exact-link sales, refunds, fees and expenses: never join on free text."""
    if not directions:
        return {}
    op, book = AccountingOperation, AccountingBook
    rows = db.execute(
        select(op.direction, book.id, book.name, op.currency, op.kind, func.sum(op.amount_minor))
        .join(book, book.id == op.book_id)
        .where(op.direction.in_(directions), op.occurred_on >= first, op.occurred_on <= today,
               op.kind.in_(("sale", "refund", "fee", "expense")))
        .group_by(op.direction, book.id, book.name, op.currency, op.kind)
        .order_by(op.direction, book.name, op.currency)
    )
    grouping = {}
    for link, bid, name, currency, kind, value in rows:
        grouping.setdefault(link, {}).setdefault((bid, name, currency), {})[kind] = int(value)
    return {link: [{"book": name, "currency": cur, **values}
                   for (_, name, cur), values in by_book.items()] for link, by_book in grouping.items()}


def ratio(numerator, denominator):
    if numerator is None or denominator is None or numerator < 0 or denominator <= 0:
        return None
    return f"{Decimal(numerator) / Decimal(denominator):.2f}"


def product_costs(costs, campaign):
    # A product report doesn't identify the taxpayer: do not compute ROAS if
    # competing books in the matching currency make the denominator ambiguous.
    by_currency = {c.currency: c.minor for c in campaign.gross} if campaign else {}
    result = []
    for row in costs:
        if "expense" not in row:
            continue
        cur, amount = row["currency"], row["expense"]
        same_currency_books = sum(r["currency"] == cur and "expense" in r for r in costs)
        cpa = cost_per_lead(amount, campaign.paid_orders) if campaign and same_currency_books == 1 else None
        cac = cost_per_lead(amount, campaign.first_buyers) if campaign and campaign.first_buyers is not None and same_currency_books == 1 else None
        result.append({"book": row["book"], "currency": cur, "spend": money(amount, cur),
                       "cpa": money(cpa, cur) if cpa is not None else None,
                       "cac": money(cac, cur) if cac is not None else None,
                       "roas": ratio(by_currency.get(cur), amount) if same_currency_books == 1 else None})
    return result


def studio_costs(rows):
    result = []
    for row in rows:
        cur = row["currency"]
        sales = row.get("sale")
        net = sales - row.get("refund", 0) if sales is not None else None
        spend = row.get("expense")
        result.append({"book": row["book"], "currency": cur,
                       "sales": money(sales, cur) if sales is not None else None,
                       "net": money(net, cur) if net is not None else None,
                       "refunds": money(row["refund"], cur) if "refund" in row else None,
                       "spend": money(spend, cur) if spend is not None else None,
                       "fees": money(row["fee"], cur) if "fee" in row else None,
                       "roas": ratio(net, spend)})
    return result


def money_list(rows):
    totals = {}
    for row in rows:
        totals[row.currency] = totals.get(row.currency, 0) + row.minor
    return [{"currency": cur, "amount": money(total, cur)} for cur, total in sorted(totals.items())]


def overview(result: SourceResult):
    report = result.report
    if report is None:
        return {"product": result.product, "title": PRODUCTS[result.product], "state": result.state}
    rows = report.campaigns
    unknown = report.unattributed
    data = {
        "product": result.product, "title": PRODUCTS[result.product], "state": result.state,
        "coverage": report.coverage, "campaigns": rows, "notes": report.note_codes,
        "generated": datetime.fromisoformat(report.generated_at).astimezone(KYIV).strftime("%d.%m %H:%M"),
        "registration_since": report.registration_counting_since,
        "starts": sum(c.starts for c in rows),
        "actions": sum(c.actions for c in rows if c.actions is not None) if rows and all(c.actions is not None for c in rows) else None,
        "orders": sum(c.orders for c in rows),
        "paid_orders": sum(c.paid_orders for c in rows),
        "gross": money_list(m for c in rows for m in c.gross),
        "unattributed": unknown,
        "unattributed_gross": money_list(unknown.gross) if unknown is not None else [],
    }
    data["channels"] = [
        {"channel": title, "starts": sum(c.starts for c in group),
         "orders": sum(c.orders for c in group), "paid": sum(c.paid_orders for c in group),
         "gross": money_list(m for c in group for m in c.gross)}
        for channel, title in CHANNELS.items()
        if (group := [c for c in rows if c.channel == channel])
    ]
    return data
