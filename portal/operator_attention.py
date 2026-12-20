"""One operator queue, with bounded reads and no actions on customer records."""
from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from urllib.parse import quote

import httpx
from sqlalchemy import and_, case, func, or_, select

from portal.fleet_direct import configured_secret, observation
from portal.numerologics_monitor import BOT_KEY as NUMEROLOGICS_KEY
from portal.fleet_gateway import fleet_observations
from portal.growth_admin import ACTIVE_STATUSES
from portal.growth_records import priority_order
from portal.models import GrowthLead
from portal.support_attention import support_reply_queue
from portal.telegram_service_models import TelegramCase

FOOD_ORIGIN = "https://foodporn-production.up.railway.app"
FOOD_RECOVERY = {
    "wayforpay_overdue": "https://t.me/MenuDishesForLove_bot?start=fleet_recovery_payments",
    "menu_failed_7d": "https://t.me/MenuDishesForLove_bot?start=fleet_recovery_menu",
}
FOOD_PATH = "/internal/omni/v1/attention"
DOMAIN = "omni.food-porn.attention.v1"
FOOD_LABELS = {
    "wayforpay_overdue": ("Оплачено, но файлы не выданы", "WayForPay: меню и коллажи, в ожидании более 15 минут", "urgent"),
    "gift_delivery_error": ("Не удалось выдать подарок", "Подтверждённая оплата, в журнале выдачи есть ошибка", "urgent"),
    "book_delivery_review": ("Нужно сверить выдачу книги", "Telegram не подтвердил доставку PDF. Не отправляйте повторно вслепую.", "urgent"),
    "menu_failed_7d": ("Сбой сборки меню", "Ошибки за последние 7 дней", "warning"),
}
AREAS = {"all": "Все", "leads": "Заявки", "support": "Поддержка", "bots": "Боты", "delivery": "Выдача"}
PAGE_SIZE = 25


@dataclass(frozen=True)
class AttentionRow:
    title: str
    reason: str
    action: str
    href: str
    severity: str
    area: str
    count: int | None = None


def iso_local(value):
    return value.strftime("%d.%m.%Y") if value else ""


def work_rows(db, *, today: date, ids: set[str], area: str, page: int):
    overdue = and_(GrowthLead.next_step_due.is_not(None), GrowthLead.next_step_due < today)
    cutoff = datetime.now(UTC) - timedelta(hours=24)
    new_without_reply = and_(GrowthLead.status == "new", GrowthLead.created_at <= cutoff)
    sources = [
        ("leads", select(GrowthLead).where(
            GrowthLead.status.in_(ACTIVE_STATUSES),
            or_(GrowthLead.deadline <= today, overdue, new_without_reply),
        ).order_by(
            case((GrowthLead.deadline < today, 0), (overdue, 1), else_=2),
            priority_order(), GrowthLead.id,
        )),
    ]
    waiting = support_reply_queue(ids)
    urgent = select(TelegramCase.id).where(
        TelegramCase.ticket_id == waiting.c.id,
        TelegramCase.kind == "urgent",
    ).exists().label("urgent")
    sources.append(("support", select(waiting.c.id, waiting.c.subject, waiting.c.waiting_since, urgent).order_by(
        urgent.desc(), waiting.c.waiting_since, waiting.c.id,
    )))
    rows = []
    totals = {}
    for key, stmt in sources:
        totals[key] = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
        if area not in {"all", key}:
            continue
        selected = stmt.limit(PAGE_SIZE + 1)
        if area == key:
            selected = selected.offset((page - 1) * PAGE_SIZE)
        for row in db.execute(selected).all()[:PAGE_SIZE]:
            if key == "leads":
                lead = row[0]
                tags = []
                if lead.deadline and lead.deadline <= today:
                    tags.append(("Просрочен дедлайн" if lead.deadline < today else "Дедлайн сегодня")
                                + " · " + iso_local(lead.deadline))
                if lead.next_step_due and lead.next_step_due < today:
                    tags.append("Просрочен следующий шаг · " + iso_local(lead.next_step_due))
                if lead.status == "new" and lead.created_at.replace(tzinfo=lead.created_at.tzinfo or UTC) <= cutoff:
                    tags.append("Новая заявка без обработки более суток")
                link_id = quote(lead.id, safe="")
                rows.append(AttentionRow(
                    lead.topic, " / ".join(tags), "Открыть заявку",
                    f"/support/growth?lead={link_id}#lead-{link_id}",
                    "urgent" if lead.deadline and lead.deadline < today else "warning", key,
                ))
            else:
                rows.append(AttentionRow(
                    row.subject,
                    ("911 · " if row.urgent else "") + "Ждёт ответа оператора с " + iso_local(row.waiting_since),
                    "Ответить", f"/support/desk/{quote(row.id, safe='')}",
                    "critical" if row.urgent else "warning", key,
                ))
    return rows, totals


def bot_rows(direct, *, monitoring=None):
    alternatives, message = fleet_observations()
    merged = alternatives
    if direct:
        merged = [direct, *[v for v in alternatives if v.key != direct.key
                            and v.username.casefold() != direct.username.casefold()]]
        if message == "OmniBotCRM gateway is not connected.":
            message = ""
    configured = monitoring is not None and monitoring.state != "unconfigured"
    if configured:
        merged = [bot for bot in merged if bot.key.casefold() != NUMEROLOGICS_KEY
                  and bot.username.casefold().lstrip("@") != NUMEROLOGICS_KEY]
    rows = [
        AttentionRow(f"@{bot.username}", bot.status + (f" · {bot.heartbeat_utc}" if bot.heartbeat_utc else ""),
                     "Проверить бота", "/admin/fleet", "warning", "bots")
        for bot in merged if bot.status not in {"Signal received", "Сигнал получен"}
    ]
    if message and (merged or message != "OmniBotCRM gateway is not connected."):
        rows.append(AttentionRow("Реестр ботов", "Не удалось получить статус реестра.",
                                 "Открыть реестр", "/admin/fleet", "warning", "bots"))
    if configured and monitoring.state != "fresh":
        details = monitoring.status + (f" · {monitoring.last_seen}" if monitoring.last_seen else "")
        rows.append(AttentionRow(
            "@NumerologicsBot", details, "Проверить бота", "/admin/fleet#own-bot-monitor",
            "warning", "bots",
        ))
    return rows, bool(merged) or configured


def fetch_food_report(secret: str, *, now: datetime | None = None, client=None, timeout=7):
    """Never follows redirects or accepts actions/URLs supplied by the remote service."""
    if not secret:
        return None
    now = now or datetime.now(UTC)
    stamp = str(int(now.timestamp()))
    sig = hmac.new(secret.encode(), f"{DOMAIN}.{stamp}.GET.{FOOD_PATH}".encode(), hashlib.sha256).hexdigest()
    headers = {"X-Omni-Timestamp": stamp, "X-Omni-Signature": sig}
    transport = client or httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False)
    try:
        payload = bytearray()
        with transport.stream("GET", FOOD_ORIGIN + FOOD_PATH, headers=headers) as response:
            response.raise_for_status()
            for chunk in response.iter_bytes(chunk_size=2048):
                payload.extend(chunk)
                if len(payload) > 4096:
                    return None
        data = json.loads(payload)
        if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1:
            return None
        if data.get("bot_key") != "food_porn" or not isinstance(data.get("generated_at"), str):
            return None
        generated = datetime.fromisoformat(data["generated_at"])
        if generated.tzinfo is None or abs((now - generated).total_seconds()) > 90:
            return None
        values = data.get("counts")
        if (not isinstance(values, dict) or set(values) != set(FOOD_LABELS)
                or any(type(v) is not int or not 0 <= v <= 1_000_000 for v in values.values())):
            return None
        return {"counts": values, "generated_at": generated, "passport": data.get("passport")}
    except (httpx.HTTPError, ValueError, RecursionError):
        return None
    finally:
        if client is None:
            transport.close()


def fetch_food_attention(secret: str, *, now: datetime | None = None, client=None):
    report = fetch_food_report(secret, now=now, client=client)
    return report["counts"] if report is not None else None


def delivery_rows(direct, *, show: bool):
    secret = configured_secret()
    if not show or not secret:
        return [], "not_checked"
    data = fetch_food_attention(secret)
    link = direct.mini_crm_url if direct and direct.mini_crm_url else "/admin/fleet"
    if data is None:
        return [AttentionRow("Food_Porn: состояние выдачи неизвестно", "Показатели сейчас недоступны.",
                             "Проверить в Mini CRM", link, "warning", "delivery")], "unavailable"
    return [
        AttentionRow(title, reason, "Открыть проблемные заказы" if code in FOOD_RECOVERY else "Открыть Mini CRM",
                     FOOD_RECOVERY.get(code, link), severity, "delivery", data[code])
        for code, (title, reason, severity) in FOOD_LABELS.items() if data[code]
    ], "known"


def direct_observation(db):
    return observation(db)
