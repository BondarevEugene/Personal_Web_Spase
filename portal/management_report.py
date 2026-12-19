"""Bounded aggregate transport and read model for the management dashboard."""

from __future__ import annotations

import hmac
import json
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import func, select

from portal import bot_finance, bot_finance_view
from portal.growth_admin import ACTIVE_STATUSES
from portal.models import GrowthLead, SupportTicket
from portal.operator_attention import FOOD_LABELS, FOOD_ORIGIN
from portal.support_attention import support_reply_queue
from portal.telegram_service_models import TelegramCase

PATH = "/internal/omni/v1/management"
DOMAIN = "omni.food-porn.management.v1"
WINDOWS = (7, 30, 90)
PRODUCTS = {"menu": "Меню", "gift": "Коллажи"}
FIELDS = ("created", "draft", "commercial", "converted", "vip", "unclassified", "paid_cash", "paid_stars")
BACKLOG = {
    "wait_payment": "Ждут оплаты",
    "production": "Сборка и подготовка",
    "print": "Переданы в типографию",
    "failed": "Сбой сборки",
}
SUPPORT_OPEN = ("new", "review", "approved", "in_progress", "waiting_customer")


def _numbers(value, keys):
    if (not isinstance(value, dict) or set(value) != set(keys)
            or any(type(x) is not int or not 0 <= x <= 100_000_000 for x in value.values())):
        raise ValueError("Invalid counters")
    return value


def _period(value):
    if not isinstance(value, dict) or set(value) != set(PRODUCTS):
        raise ValueError("Invalid products")
    checked = {product: _numbers(value[product], FIELDS) for product in PRODUCTS}
    for row in checked.values():
        if not (row["converted"] <= row["commercial"] <= row["created"]
                and row["draft"] <= row["created"]
                and row["vip"] + row["unclassified"] + row["commercial"] <= row["created"]):
            raise ValueError("Invalid cohort")
    return checked


def fetch_operations(secret, days, *, now=None, client=None):
    if not secret or days not in WINDOWS:
        return None
    now = now or datetime.now(UTC)
    target = f"{PATH}/{days}"
    stamp = str(int(now.timestamp()))
    signature = hmac.digest(secret.encode(), f"{DOMAIN}.{stamp}.GET.{target}".encode(), "sha256").hex()
    headers = {"X-Omni-Timestamp": stamp, "X-Omni-Signature": signature}
    transport = client or httpx.Client(timeout=4, follow_redirects=False, trust_env=False)
    try:
        payload = bytearray()
        with transport.stream("GET", FOOD_ORIGIN + target, headers=headers) as response:
            if response.status_code != 200:
                return None
            for chunk in response.iter_bytes(chunk_size=2048):
                payload.extend(chunk)
                if len(payload) > 6144:
                    return None
        data = json.loads(payload)
        if (not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1
                or data.get("bot_key") != "food_porn" or type(data.get("days")) is not int or data["days"] != days
                or not isinstance(data.get("generated_at"), str)):
            return None
        generated = datetime.fromisoformat(data["generated_at"])
        if generated.tzinfo is None or abs((now - generated).total_seconds()) > 90:
            return None
        return {
            "seen": generated.astimezone(UTC),
            "current": _period(data.get("current")),
            "previous": _period(data.get("previous")),
            "backlog": _numbers(data.get("backlog"), BACKLOG),
            "incidents": _numbers(data.get("incidents"), FOOD_LABELS),
        }
    except (httpx.HTTPError, ValueError, OverflowError, RecursionError):
        return None
    finally:
        if client is None:
            transport.close()


def support_metrics(db, *, now, days, today, ids):
    """Only aggregate activity; a Telegram case is an attribution, not another request."""
    stamp = now.astimezone(UTC).replace(tzinfo=None)
    step = timedelta(days=days)
    rows = []
    for start, end in ((stamp - step, stamp), (stamp - 2 * step, stamp - step)):
        support_in_period = (SupportTicket.created_at >= start, SupportTicket.created_at < end)
        leads_in_period = (GrowthLead.created_at >= start, GrowthLead.created_at < end)
        received, resolved, closed, via_bot = db.execute(
            select(
                func.count(SupportTicket.id),
                func.count(SupportTicket.id).filter(SupportTicket.status == "resolved"),
                func.count(SupportTicket.id).filter(SupportTicket.status == "closed"),
                func.count(TelegramCase.id),
            ).outerjoin(TelegramCase, TelegramCase.ticket_id == SupportTicket.id).where(*support_in_period)
        ).one()
        leads, won, bot_leads = db.execute(
            select(
                func.count(GrowthLead.id),
                func.count(GrowthLead.id).filter(GrowthLead.status == "won"),
                func.count(TelegramCase.id),
            ).outerjoin(TelegramCase, TelegramCase.lead_id == GrowthLead.id).where(*leads_in_period)
        ).one()
        rows.append({"support": received, "resolved": resolved, "closed": closed, "via_bot": via_bot,
                     "leads": leads, "won": won, "bot_leads": bot_leads})
    open_tickets = db.scalar(select(func.count()).select_from(SupportTicket).where(
        SupportTicket.status.in_(SUPPORT_OPEN), SupportTicket.created_at < stamp,
    ))
    waiting = support_reply_queue(ids)
    waiting_count, overdue = db.execute(select(
        func.count(), func.count().filter(waiting.c.waiting_since <= stamp - timedelta(hours=24)),
    ).select_from(waiting).where(waiting.c.waiting_since < stamp)).one()
    due = db.scalar(select(func.count()).select_from(GrowthLead).where(
        GrowthLead.status.in_(ACTIVE_STATUSES), GrowthLead.next_step_due < today, GrowthLead.created_at < stamp,
    ))
    return rows, {"open": open_tickets, "waiting": waiting_count, "overdue": overdue, "lead_due": due}


def conversion(row):
    return round(row["converted"] * 100 / row["commercial"], 1) if row["commercial"] else None


def totals(operations):
    if operations is None:
        return None
    return {period: {key: sum(row[key] for row in operations[period].values()) for key in FIELDS}
            for period in ("current", "previous")}


def finance_summary(now):
    """Reuse the finance-only trust boundary and calendar financial statement."""
    period = bot_finance.Period(kind="month", year=now.year, index=now.month)
    try:
        sources = tuple(x for x in bot_finance.source_configuration() if x.bot_key == "food_porn")
    except ValueError:
        return None, "Ошибка настройки финансового источника", period
    if not sources:
        return None, "Финансовый источник не подключён", period
    result, = bot_finance.read_reports(sources, period)
    statement = bot_finance_view.presentation(result.report).statement if result.report else None
    return statement, result.generated_label if statement else "Финансовые данные недоступны", period
