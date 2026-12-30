"""@Web_FactoryBot: private support intake on the existing portal records."""
from __future__ import annotations

import hmac
import json
import os
import re
from datetime import timedelta
from http.client import HTTPException as HTTPClientError
from http.client import HTTPSConnection

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import case as sql_case
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from portal.db import lead_intake_configured, session_factory
from portal.growth_admin import STATUS_NAMES as LEAD_STATUSES
from portal.managed_bot_graphs import SUPPORT_CONFIRMATION, runtime_reply
from portal.models import (
    Customer,
    GrowthLead,
    Organization,
    SupportMessage,
    SupportTicket,
    utcnow,
    uuid,
)
from portal.routes import _SUPPORT_STATUS, form_page
from portal.security import verify_csrf
from portal.support_admin import ALLOWED_TRANSITIONS, require_operator
from portal.telegram_service_models import (
    TelegramCase,
    TelegramCaseMessage,
    TelegramIntake,
)

router = APIRouter()
QUEUE = "/ops/telegram-support"
SUPPORT_WEBHOOK_URL = "https://omnifactory.up.railway.app/hooks/studio-support"
STUDIO_BOT_USERNAME = "web_factorybot"
TITLES = {
    "service": "Оставить заявку на обслуживание",
    "urgent": "🚨 911 · Срочное обслуживание",
    "idea": "Обсудить идею",
    "consult": "Необходима консультация",
}
# Keep the stored CRM topic stable. New keyboards use icons, old reply keyboards
# send their original text and continue to route to the same intake branch.
BUTTON_ICONS = {"service": "🛠️", "urgent": "🚨", "idea": "💡", "consult": "💬"}
BUTTON_TITLES = {kind: title if title.startswith(BUTTON_ICONS[kind]) else f"{BUTTON_ICONS[kind]} {title}"
                 for kind, title in TITLES.items()}
CATEGORIES = {"service": "incident", "urgent": "incident", "idea": "change", "consult": "question"}


def support_secret():
    secret = os.getenv("OMNI_STUDIO_SUPPORT_WEBHOOK_SECRET", "").strip()
    return secret if re.fullmatch(r"[A-Za-z0-9_-]{32,256}", secret) else ""


def studio_token():
    token = os.getenv("OMNI_STUDIO_BOT_TOKEN", "").strip()
    return token if re.fullmatch(r"[1-9][0-9]{0,18}:[A-Za-z0-9_-]{20,100}", token) else ""


def settings():
    secret, token = support_secret(), studio_token()
    return (secret, token) if secret and token and lead_intake_configured() else ("", "")


def telegram_read(token, method):
    """Only read bot identity and webhook status; discard raw responses on failure."""
    if method not in {"getMe", "getWebhookInfo"}:
        raise ValueError("Not a Telegram diagnostic method")
    connection = HTTPSConnection("api.telegram.org", timeout=4)
    try:
        connection.request("GET", f"/bot{token}/{method}")
        response = connection.getresponse()
        if response.status != 200:
            return None
        payload = json.loads(response.read(16_384))
        result = payload.get("result")
        return result if payload.get("ok") is True and isinstance(result, dict) else None
    except (OSError, HTTPClientError, ValueError, AttributeError):
        return None
    finally:
        connection.close()


def webhook_status(token):
    if not token:
        return "missing_token", None
    identity = telegram_read(token, "getMe")
    if identity is None:
        return "unavailable", None
    name = identity.get("username")
    if (identity.get("is_bot") is not True or not isinstance(name, str)
            or name.lower() != STUDIO_BOT_USERNAME
            or str(identity.get("id")) != token.split(":", 1)[0]):
        return "wrong_bot", None
    info = telegram_read(token, "getWebhookInfo")
    if info is None or not isinstance(info.get("url"), str):
        return "no_webhook_info", None
    pending = info.get("pending_update_count")
    pending = pending if type(pending) is int and pending >= 0 else None
    if not info["url"]:
        return "no_webhook", pending
    if info["url"] != SUPPORT_WEBHOOK_URL:
        return "other_webhook", pending
    updates = info.get("allowed_updates")
    if updates is not None and isinstance(updates, list) and updates and "message" not in updates:
        return "no_messages", pending
    return "expected_webhook", pending


def linked_customer(db, chat):
    return db.scalar(select(Customer).where(Customer.telegram_id == chat, Customer.is_active.is_(True)))


def menu(chat, recognized, text="Выберите, чем мы можем помочь."):
    keys = [[{"text": title}] for kind, title in BUTTON_TITLES.items() if kind != "urgent" or recognized]
    return answer(chat, text, {"keyboard": keys, "resize_keyboard": True})


def answer(chat, text, markup=None):
    result = {"method": "sendMessage", "chat_id": chat, "text": text}
    if markup:
        result["reply_markup"] = markup
    return result


def reset(state):
    state.kind = state.phone = state.email = None


def confirmation_promise():
    return ("Свяжемся с вами в течение часа."
            if os.getenv("OMNI_STUDIO_SUPPORT_HOUR_PROMISE") == "1"
            else "Команда ответит вам здесь, в Telegram.")


def create_case(db, state, user, description):
    kind = state.kind
    number = uuid()
    title = TITLES[kind]
    case = TelegramCase(id=number, chat_id=state.chat_id, bot_id=state.bot_id, kind=kind, email=state.email, phone=state.phone)
    if user is not None:
        ticket = SupportTicket(org_id=user.org_id, created_by_id=user.id, subject=title,
                               category=CATEGORIES[kind], description=description)
        db.add(ticket)
        db.flush()
        case.ticket_id = ticket.id
    else:
        lead = GrowthLead(name="Клиент Telegram", contact=f"{state.phone} · {state.email}"[:200],
                          topic=title, message=description, source_path="/telegram/support",
                          telegram_status="not_applicable")
        db.add(lead)
        db.flush()
        case.lead_id = lead.id
    db.add(case)
    state.last_request_at = utcnow()
    reset(state)
    text = runtime_reply(db, SUPPORT_CONFIRMATION, number[:8].upper(), confirmation_promise())
    return menu(state.chat_id, bool(user), text)


def inbound_reply(db, chat, bot_id, text, reply_id, user):
    if type(reply_id) is not int or not 1 <= len(text) <= 3000:
        return False
    case = db.scalar(select(TelegramCase).join(TelegramCaseMessage).where(
        TelegramCase.chat_id == chat, TelegramCase.bot_id == bot_id,
        TelegramCaseMessage.telegram_message_id == reply_id,
        TelegramCaseMessage.status == "sent",
    ).with_for_update())
    if case is None:
        return False
    if case.ticket_id:
        ticket = db.get(SupportTicket, case.ticket_id)
        if (not user or not ticket or user.id != ticket.created_by_id or user.org_id != ticket.org_id
                or ticket.status in {"closed", "resolved"}):
            return False
        db.add(SupportMessage(ticket_id=ticket.id, author_id=user.id, body=text))
        ticket.updated_at = utcnow()
    else:
        lead = db.get(GrowthLead, case.lead_id)
        if not lead or lead.status in {"won", "lost"}:
            return False
        lead.updated_at = utcnow()
    db.add(TelegramCaseMessage(case_id=case.id, body=text, status="received"))
    return True


def handle_message(db, message, bot_id):
    chat_data = message.get("chat")
    sender = message.get("from")
    message_id = message.get("message_id")
    if not isinstance(chat_data, dict) or not isinstance(sender, dict):
        return {}
    cid = chat_data.get("id")
    if (chat_data.get("type") != "private" or sender.get("is_bot") or type(cid) is not int
            or not 0 < cid < 2**52 or cid != sender.get("id")
            or type(message_id) is not int or not 0 < message_id < 2**31):
        return {}
    chat = str(cid)
    user = linked_customer(db, chat)
    now = utcnow()
    state = db.get(TelegramIntake, chat, with_for_update=True)
    if state is None:
        state = TelegramIntake(chat_id=chat, bot_id=bot_id, last_message_id=0, updated_at=now)
        db.add(state)
        db.flush()
    if state.bot_id != bot_id:
        reset(state)
        state.bot_id, state.last_message_id, state.last_request_at = bot_id, 0, None
    if state.last_message_id >= message_id:
        return {}
    if now - state.updated_at > timedelta(hours=24):
        reset(state)
    state.updated_at = now
    state.last_message_id = message_id
    value = message.get("text")
    value = value.strip() if isinstance(value, str) else ""
    if "\x00" in value:
        return answer(chat, "Пожалуйста, отправьте обычный текст.")
    if value.split(maxsplit=1)[:1] in (["/start"], ["/cancel"], ["/menu"]):
        reset(state)
        return menu(chat, bool(user))
    reply = message.get("reply_to_message")
    if isinstance(reply, dict) and inbound_reply(db, chat, bot_id, value, reply.get("message_id"), user):
        return answer(chat, "Дополнение добавлено к заявке.")
    kind = next((key for key, title in TITLES.items() if value in {title, BUTTON_TITLES[key]}), None)
    if value == "911":
        kind = "urgent"
    if kind:
        reset(state)
        if kind == "urgent" and user is None:
            return menu(chat, False, "Срочное обслуживание доступно подключённым клиентам. Оставьте обычную заявку.")
        state.kind = kind
        return answer(chat, "Введите контактный номер телефона. Мы используем его только для этой заявки.",
                      {"remove_keyboard": True})
    if not state.kind:
        return menu(chat, bool(user))
    if state.kind == "urgent" and user is None:
        reset(state)
        return menu(chat, False, "Подключение к организации не подтверждено. Выберите обычную заявку.")
    if not state.phone:
        phone = re.sub(r"[ ().-]", "", value)
        if not re.fullmatch(r"\+?[0-9]{7,15}", phone):
            return answer(chat, "Введите номер с кодом страны, например +380XXXXXXXXX.")
        state.phone = phone
        return answer(chat, "Введите ваш email.")
    if not state.email:
        if len(value) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s.]+(?:\.[^@\s.]+)+", value):
            return answer(chat, "Проверьте email и отправьте его ещё раз.")
        state.email = value
        return answer(chat, "В нескольких предложениях опишите задачу или проблему.")
    if not 5 <= len(value) <= 3000:
        return answer(chat, "Отправьте описание текстом (от 5 до 3000 символов).")
    if state.last_request_at and now - state.last_request_at < timedelta(seconds=30):
        return answer(chat, "Подождите 30 секунд после предыдущей заявки и повторите описание.")
    return create_case(db, state, user, value)


@router.post("/hooks/studio-support", include_in_schema=False)
async def webhook(request: Request):
    secret, token = settings()
    provided = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not secret or not hmac.compare_digest(secret.encode(), provided.encode()):
        raise HTTPException(404)
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 65_536:
            raise HTTPException(413)
        raw.extend(chunk)
    try:
        update = json.loads(raw)
    except (ValueError, UnicodeError):
        raise HTTPException(400) from None
    if not isinstance(update, dict) or not isinstance(update.get("message"), dict):
        return {}
    # SQLAlchemy and psycopg2 are synchronous; keep them off the async event loop.
    return await run_in_threadpool(process_update, update["message"], token.split(":", 1)[0])


def process_update(message, bot_id):
    for _ in range(2):
        with session_factory()() as db:
            try:
                result = handle_message(db, message, bot_id)
                db.commit()
                return result
            except IntegrityError:
                db.rollback()
    raise HTTPException(503, detail="Intake unavailable")


def send_reply(token, chat, body):
    connection = HTTPSConnection("api.telegram.org", timeout=8)
    try:
        connection.request("POST", f"/bot{token}/sendMessage", json.dumps({
            "chat_id": chat, "text": body, "link_preview_options": {"is_disabled": True},
        }).encode(), {"Content-Type": "application/json"})
        response = connection.getresponse()
        if 400 <= response.status < 500:
            return "failed", None
        if response.status != 200:
            return "unknown", None
        result = json.loads(response.read(65_536))
        mid = result["result"]["message_id"]
        if result.get("ok") is not True or type(mid) is not int or mid <= 0:
            return "unknown", None
        return "sent", mid
    except (OSError, HTTPClientError, ValueError, KeyError, TypeError, AttributeError):
        # A transport error may arrive after Telegram accepted the reply. Never blindly retry.
        return "unknown", None
    finally:
        connection.close()


@router.get(QUEUE, response_class=HTMLResponse)
def queue(request: Request, page: int = 1):
    if not 1 <= page <= 10000:
        raise HTTPException(422)
    with session_factory()() as db:
        operator = require_operator(request, db)
        rows = db.execute(select(TelegramCase, SupportTicket, GrowthLead, Organization)
                          .outerjoin(SupportTicket, SupportTicket.id == TelegramCase.ticket_id)
                          .outerjoin(Organization, Organization.id == SupportTicket.org_id)
                          .outerjoin(GrowthLead, GrowthLead.id == TelegramCase.lead_id)
                          .order_by(sql_case((
                              (TelegramCase.kind == "urgent") & (TelegramCase.first_reply_at.is_(None))
                              & SupportTicket.status.not_in({"closed", "resolved"}), 0), else_=1),
                              TelegramCase.created_at.desc(), TelegramCase.id)
                          .offset((page - 1) * 50).limit(51)).all()
        return form_page(request, "telegram_support_queue.html", operator=operator, rows=rows[:50],
                         titles=TITLES, statuses=_SUPPORT_STATUS, lead_statuses=LEAD_STATUSES, page=page, more=len(rows) > 50)


@router.get(QUEUE + "/clients", response_class=HTMLResponse)
def clients(request: Request, username: str = ""):
    with session_factory()() as db:
        operator = require_operator(request, db)
        row = db.execute(select(Customer, Organization).join(Organization)
                         .where(Customer.username == username.strip()[:32])).first() if username.strip() else None
        return form_page(request, "telegram_support_clients.html", operator=operator, match=row,
                         username=username[:32])


@router.post(QUEUE + "/clients")
def bind_client(request: Request, csrf_token: str = Form(""), customer_id: str = Form(""),
                telegram_id: str = Form("")):
    verify_csrf(request, csrf_token)
    ident = telegram_id.strip()
    with session_factory()() as db:
        require_operator(request, db)
        user = db.get(Customer, customer_id, with_for_update=True)
        if not user or not user.is_active:
            raise HTTPException(404)
        if ident and (not re.fullmatch(r"[1-9][0-9]{0,15}", ident) or int(ident) >= 2**52):
            raise HTTPException(422, detail="Нужен числовой Telegram ID")
        user.telegram_id = ident or None
        try:
            db.commit()
        except IntegrityError:
            raise HTTPException(409, detail="Telegram ID уже привязан к другому аккаунту") from None
    return RedirectResponse(f"{QUEUE}/clients?username={user.username}", status_code=303)


def can_reply(db, case, ticket, lead):
    if ticket:
        user = linked_customer(db, case.chat_id)
        return bool(user and user.id == ticket.created_by_id and user.org_id == ticket.org_id
                    and ticket.status not in {"closed", "resolved"})
    # A guest thread can never expose a tenant ticket.
    return bool(lead and lead.status not in {"won", "lost"})


@router.get(QUEUE + "/connection", response_class=HTMLResponse)
def connection_status(request: Request):
    with session_factory()() as db:
        operator = require_operator(request, db)
        status, pending = webhook_status(studio_token())
        return form_page(
            request, "telegram_support_connection.html", operator=operator,
            status=status, pending=pending, secret_ready=bool(support_secret()),
            database_configured=lead_intake_configured(),
        )


@router.get(QUEUE + "/{case_id}", response_class=HTMLResponse)
def detail(request: Request, case_id: str):
    with session_factory()() as db:
        operator = require_operator(request, db)
        case = db.get(TelegramCase, case_id)
        if case is None:
            raise HTTPException(404)
        ticket = db.get(SupportTicket, case.ticket_id) if case.ticket_id else None
        lead = db.get(GrowthLead, case.lead_id) if case.lead_id else None
        org = db.get(Organization, ticket.org_id) if ticket else None
        messages = db.scalars(select(TelegramCaseMessage).where(TelegramCaseMessage.case_id == case_id)
                              .order_by(TelegramCaseMessage.created_at.desc()).limit(100)).all()
        return form_page(request, "telegram_support_detail.html", operator=operator, case=case,
                         ticket=ticket, lead=lead, org=org, messages=list(reversed(messages)), titles=TITLES,
                         statuses=_SUPPORT_STATUS, lead_statuses=LEAD_STATUSES, edges=ALLOWED_TRANSITIONS, nonce=uuid(),
                         deadline=case.created_at + timedelta(hours=1), now=utcnow(),
                         lead_actions=tuple(LEAD_STATUSES) if lead and lead.status not in {"won", "lost"} else (),
                         can_send=(settings()[1].split(":", 1)[0] == case.bot_id
                                   and can_reply(db, case, ticket, lead)))


@router.post(QUEUE + "/{case_id}/reply")
def reply(request: Request, case_id: str, csrf_token: str = Form(""),
          nonce: str = Form(""), body: str = Form("")):
    verify_csrf(request, csrf_token)
    body = body.strip()
    destination = f"{QUEUE}/{case_id}"
    with session_factory()() as db:
        operator = require_operator(request, db)
        case = db.get(TelegramCase, case_id, with_for_update=True)
        if case is None:
            raise HTTPException(404)
        _, token = settings()
        ticket = db.get(SupportTicket, case.ticket_id) if case.ticket_id else None
        lead = db.get(GrowthLead, case.lead_id) if case.lead_id else None
        if token.split(":", 1)[0] != case.bot_id or not can_reply(db, case, ticket, lead):
            raise HTTPException(409, detail="Отправка по этому обращению недоступна")
        if not 1 <= len(body) <= 3000 or "\x00" in body or not re.fullmatch(r"[a-f0-9-]{36}", nonce):
            raise HTTPException(422)
        if db.get(TelegramCaseMessage, nonce):
            return RedirectResponse(destination, status_code=303)
        record = TelegramCaseMessage(id=nonce, case_id=case.id, operator_id=operator.id,
                                     status="sending", body=body)
        db.add(record)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            return RedirectResponse(destination, status_code=303)
        status, mid = send_reply(token, case.chat_id, f"Заявка №{case.id[:8].upper()}\n\n{body}")
        case = db.get(TelegramCase, case_id, populate_existing=True, with_for_update=True)
        record.status, record.telegram_message_id = status, mid
        if status == "sent":
            case.first_reply_at = case.first_reply_at or utcnow()
            if ticket:
                db.add(SupportMessage(ticket_id=ticket.id, author_id=operator.id, body=body))
                ticket.updated_at = utcnow()
            if lead:
                lead.updated_at = utcnow()
        db.commit()
    return RedirectResponse(destination, status_code=303)
