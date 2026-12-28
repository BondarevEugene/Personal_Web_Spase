"""Owner-controlled presentation editor and trusted server-to-server delivery."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import parse_qsl

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from portal import bot_control_store as store
from portal import fleet_direct as direct
from portal.bot_control_contract import (
    DOMAIN,
    FIELDS,
    LANGUAGES,
    PATH,
    PROVIDERS,
    RECEIPT,
    encode,
    validate_content,
    validate_inventory,
)
from portal.db import lead_intake_configured, session_factory
from portal.routes import form_page
from portal.security import verify_csrf
from portal.support_admin import require_operator, require_operator_page

router = APIRouter(include_in_schema=False)
ADMIN_PATH = "/admin/fleet/food_porn/presentation"
MAX_FORM = 65_536
FIELD_NAMES = {
    "home_menu": "Кнопка: меню", "home_examples": "Кнопка: примеры",
    "home_gift": "Кнопка: подарок", "home_book": "Кнопка: книга",
    "home_headline": "Заголовок витрины (если доступно меню)",
    "home_intro": "Описание витрины (если доступно меню)",
    "meal_title": "Вопрос: приём пищи", "mood_title": "Вопрос: тематика",
    "appearance_title": "Вопрос: оформление", "payment_card": "Действие: оплатить картой",
}
LANG_NAMES = {"uk": "Українська", "ru": "Русский", "en": "English"}
# Exact built-in presentation in the compatible Food_Porn release. These are
# preview/placeholder values; the runtime still owns the actual defaults.
_DEFAULT_ROWS = {
    "uk": (
        "🍽 Створити меню", "🖼 Подивитися приклади", "🎁 Створити подарунок", "📚 Книга про дитину",
        "Сніданок як у ресторані. Тільки для вас двох.",
        ("Ваше фото на обкладинці, улюблені страви всередині. У жартівливому рахунку — поцілунки.\n\n"
        "Отримаєте меню в PDF, рецепти й список покупок."),
        "Який прийом їжі перетворимо на подію?", "Выберите настроение меню",
        "Яке оформлення вам до вподоби?", "💳 Оплатити карткою",
    ),
    "ru": (
        "🍽 Создать меню", "🖼 Посмотреть примеры", "🎁 Создать подарок", "📚 Книга о ребёнке",
        "Завтрак как в ресторане. Только для вас двоих.",
        ("Ваше фото на обложке, любимые блюда внутри. В шуточном счёте — поцелуи.\n\n"
        "Получите меню в PDF, рецепты и список покупок."),
        "Какой приём пищи превратим в событие?", "Выберите настроение меню",
        "Какое оформление вам нравится?", "💳 Оплатить картой",
    ),
    "en": (
        "🍽 Create a menu", "🖼 See examples", "🎁 Create a gift", "📚 Personal storybook",
        "A restaurant-style breakfast, just for the two of you.",
        ("Your photo on the cover, favorite dishes inside. The playful bill is payable in kisses.\n\n"
        "Get a PDF menu, recipes and a shopping list."),
        "Which meal are we making special?", "Выберите настроение меню",
        "Choose a look for your menu.", "💳 Pay by card",
    ),
}
DEFAULT_COPY = {lang: dict(zip(FIELDS, row, strict=True)) for lang, row in _DEFAULT_ROWS.items()}


@dataclass(frozen=True)
class ControlWire:
    spec: store.ControlSpec
    path: str
    domain: bytes
    receipt: bytes
    signature_header: str
    empty_inventory: Callable
    validate_inventory: Callable
    max_receipt: int


PRESENTATION_WIRE = ControlWire(
    store.PRESENTATION, PATH, DOMAIN, RECEIPT, "X-Presentation-Signature",
    lambda: dict.fromkeys(PROVIDERS, "unknown"), validate_inventory, 1024,
)


def _trusted(db, ident, now):
    return db.scalar(select(direct.signals.c.telegram_bot_id).where(
        direct.signals.c.bot_key == store.BOT_KEY,
        direct.signals.c.telegram_bot_id == ident,
        direct.signals.c.observed_epoch.between(
            now - int(direct.STALE_AFTER.total_seconds()), now + 5,
        ),
    )) == ident


def control_delivery(db, now, wire=PRESENTATION_WIRE):
    row = db.get(store.BotControlDelivery, wire.spec.key)
    active, content = store.active_payload(db, spec=wire.spec)
    digest = hashlib.sha256(encode({"version": active, "content": content})).hexdigest()
    observed = row.received_at if row else None
    ready = (
        direct.configured_secret() and lead_intake_configured()
        and observed is not None and 0 <= now - observed < direct.RECEIPT_MAX_AGE
    )
    inventory = wire.empty_inventory()
    if ready and row.provider_status:
        try:
            inventory = wire.validate_inventory(json.loads(row.provider_status))
        except ValueError:
            pass
    return {
        "inventory": inventory,
        "ready": bool(ready),
        "confirmed": bool(ready and row.received_version == active and row.received_digest == digest),
        "received": row.received_version if row else None,
        "seen": observed,
    }


def _display(request, db, actor, *, draft=None, message=None, error=None, status=200, preview=False):
    state = store.state_for(db)
    result = form_page(request, "admin_bot_control.html", user=actor, state=state,
                       draft=state["draft"] if draft is None else draft,
                       live=store.active_payload(db)[1], fields=FIELDS,
                       field_names=FIELD_NAMES, defaults=DEFAULT_COPY, langs=LANG_NAMES, delivery=control_delivery(db, int(time.time())),
                       page_path=ADMIN_PATH, message=message, error=error, preview=preview)
    result.status_code = status
    return result


@router.get(ADMIN_PATH, response_class=HTMLResponse)
def presentation(request: Request):
    with session_factory()() as db:
        return _display(request, db, require_operator_page(request, db))


async def _form(request):
    if request.headers.get("content-type", "").split(";")[0] != "application/x-www-form-urlencoded":
        raise HTTPException(415)
    raw = bytearray()
    async for part in request.stream():
        if len(raw) + len(part) > MAX_FORM:
            raise HTTPException(413)
        raw.extend(part)
    try:
        pairs = parse_qsl(raw.decode(), keep_blank_values=True, max_num_fields=60,
                          strict_parsing=True, encoding="utf-8", errors="strict")
        data = dict(pairs)
        if len(data) != len(pairs):
            raise ValueError
        return data
    except (ValueError, UnicodeError):
        raise HTTPException(422, "Invalid form") from None


def _form_content(data):
    flags = ("bold_headline", "wayforpay_first")
    if any(data.get(key, "") not in ("", "1") for key in flags):
        raise ValueError("Invalid flag")
    return validate_content({
        "locales": {lang: {field: data[f"{lang}_{field}"].strip() for field in FIELDS} for lang in LANGUAGES},
        **{key: data.get(key) == "1" for key in flags},
    })


@router.post(ADMIN_PATH, response_class=HTMLResponse)
async def edit_presentation(request: Request):
    data = await _form(request)
    verify_csrf(request, data.get("csrf_token", ""))
    with session_factory()() as db:
        actor = require_operator(request, db)
        if not lead_intake_configured():
            raise HTTPException(503)
        content = None
        try:
            rev = int(data["revision"])
            if not 0 <= rev < 2**31 - 1:
                raise ValueError
            action = data["action"]
            if action in {"save", "preview"}:
                allowed = {"revision", "csrf_token", "action", "bold_headline", "wayforpay_first"} | {
                    f"{lang}_{field}" for lang in LANGUAGES for field in FIELDS
                }
                if set(data) - allowed:
                    raise ValueError
                content = _form_content(data)
                if action == "preview":
                    return _display(request, db, actor, draft=content, preview=True)
                store.save(db, content, actor=actor.id, revision=rev)
            elif action in {"publish", "rollback"}:
                if set(data) - {"revision", "csrf_token", "action", "confirm", "version"}:
                    raise ValueError
                if data.get("confirm") != "1":
                    raise ValueError
                version = int(data["version"]) if action == "rollback" else None
                if version is not None and not 0 <= version < 2**31:
                    raise ValueError
                if version != 0 and not control_delivery(db, int(time.time()))["ready"]:
                    return _display(request, db, actor, error="Нет свежего подтверждения адаптера. Черновик сохранён.",
                                    status=409)
                store.switch(db, actor=actor.id, revision=rev, version=version)
            else:
                raise ValueError
        except store.ConcurrentEdit:
            return _display(request, db, actor, draft=content, error="Параллельное изменение. Проверьте текущую версию.",
                            status=409)
        except (ValueError, LookupError, KeyError):
            return _display(request, db, actor, draft=content,
                            error="Проверьте длину, состав полей и подтверждение действия.", status=422)
    return RedirectResponse(ADMIN_PATH, status_code=303, headers={"Cache-Control": "no-store"})


def read_control(request: Request, wire):
    secret = direct.configured_secret()
    if not secret or not lead_intake_configured():
        raise HTTPException(404)
    now = int(time.time())
    stamp, nonce, ident, signature = (request.headers.get(name, "") for name in (
        "X-Timestamp", "X-Nonce", "X-Bot-Id", "X-Signature",
    ))
    if (
        not re.fullmatch(r"[0-9]{1,12}", stamp) or abs(now - int(stamp)) > direct.MAX_AGE
        or not re.fullmatch(r"[a-f0-9]{32}", nonce) or not re.fullmatch(r"[1-9][0-9]{0,15}", ident)
        or int(ident) >= 2**52 or not re.fullmatch(r"[a-f0-9]{64}", signature)
    ):
        raise HTTPException(403)
    intent = f"GET\n{wire.path}\n{stamp}\n{nonce}\n{ident}".encode()
    if not hmac.compare_digest(signature, hmac.digest(secret.encode(), intent, "sha256").hex()):
        raise HTTPException(403)
    try:
        with session_factory()() as db:
            if not _trusted(db, int(ident), now):
                raise HTTPException(409)
            version, content = store.active_payload(db, spec=wire.spec)
            raw = encode({"version": version, "content": content})
            digest = hashlib.sha256(raw).hexdigest()
            table = store.BotControlDelivery.__table__
            insert = {"sqlite": sqlite_insert, "postgresql": pg_insert}.get(db.get_bind().dialect.name)
            if not insert:
                raise HTTPException(503)
            values = {"nonce": nonce, "pulled_version": version, "pulled_digest": digest, "pulled_at": now}
            stmt = insert(table).values(key=wire.spec.key, **values)
            db.execute(stmt.on_conflict_do_update(index_elements=[table.c.key], set_=values))
            db.commit()
    except (SQLAlchemyError, ValueError, LookupError):
        raise HTTPException(503) from None
    return Response(raw, media_type="application/json", headers={
        "Cache-Control": "no-store",
        wire.signature_header: hmac.digest(secret.encode(), wire.domain + nonce.encode() + b"\n" + raw,
                                               "sha256").hex(),
    })


def record_receipt(ident, nonce, version, digest, inventory, stamp, now, wire):
    try:
        with session_factory()() as db:
            if not _trusted(db, ident, now):
                raise HTTPException(409)
            table = store.BotControlDelivery
            result = db.execute(update(table).where(
                table.key == wire.spec.key, table.nonce == nonce,
                table.pulled_version == version, table.pulled_digest == digest,
                table.pulled_at.between(now - direct.MAX_AGE, now),
                table.received_at.is_(None) | (table.received_at <= min(stamp, now)),
            ).values(nonce="", received_version=version, received_digest=digest, received_at=min(stamp, now),
                     provider_status=encode(inventory).decode()))
            if result.rowcount != 1:
                raise HTTPException(409, "Receipt has no matching pending delivery")
            db.commit()
    except SQLAlchemyError:
        raise HTTPException(503) from None


async def confirm_control(request: Request, wire):
    secret = direct.configured_secret()
    if not secret or not lead_intake_configured():
        raise HTTPException(404)
    stamp, signature = (request.headers.get(name, "") for name in ("X-Timestamp", "X-Signature"))
    now = int(time.time())
    if (not re.fullmatch(r"[0-9]{1,12}", stamp) or not -5 <= now - int(stamp) <= direct.MAX_AGE
            or not re.fullmatch(r"[a-f0-9]{64}", signature)):
        raise HTTPException(403)
    raw = bytearray()
    async for part in request.stream():
        if len(raw) + len(part) > wire.max_receipt:
            raise HTTPException(413)
        raw.extend(part)
    expected = hmac.digest(secret.encode(), wire.receipt + stamp.encode() + b"\n" + raw, "sha256").hex()
    if not hmac.compare_digest(signature, expected):
        raise HTTPException(403)
    try:
        value = json.loads(raw)
        if type(value) is not dict or set(value) != {"bot_id", "nonce", "version", "digest", "inventory"}:
            raise ValueError
        inventory = wire.validate_inventory(value["inventory"])
        ident, nonce, version, digest = (value[k] for k in ("bot_id", "nonce", "version", "digest"))
        if (type(ident) is not int or not 0 < ident < 2**52
                or type(version) is not int or not 0 <= version < 2**31
                or not isinstance(nonce, str) or not re.fullmatch(r"[a-f0-9]{32}", nonce)
                or not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest)):
            raise ValueError
    except (ValueError, UnicodeError, RecursionError):
        raise HTTPException(422) from None
    await run_in_threadpool(record_receipt, ident, nonce, version, digest, inventory, int(stamp), now, wire)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.get(PATH)
def read_presentation(request: Request):
    return read_control(request, PRESENTATION_WIRE)


@router.post(PATH + "/receipt")
async def confirm_presentation(request: Request):
    return await confirm_control(request, PRESENTATION_WIRE)
