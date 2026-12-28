"""Control Plane for the existing six Food_Porn messaging adapters."""
from __future__ import annotations

import time
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from portal import bot_channels_contract as contract
from portal import bot_control_store as store
from portal.bot_control_routes import (
    ControlWire,
    _form,
    confirm_control,
    control_delivery,
    read_control,
)
from portal.db import lead_intake_configured, session_factory
from portal.routes import form_page
from portal.security import verify_csrf
from portal.support_admin import require_operator, require_operator_page

router = APIRouter(include_in_schema=False)
ADMIN_PATH = "/admin/fleet/food_porn/channels"
SPEC = store.ControlSpec("food_porn_channels", contract.empty_content, contract.validate_content)
WIRE = ControlWire(
    SPEC, contract.PATH, contract.DOMAIN, contract.RECEIPT, contract.SIGNATURE_HEADER,
    contract.empty_inventory, contract.validate_inventory, contract.MAX_RECEIPT,
)
CHANNEL_NAMES = {
    "whatsapp": "WhatsApp", "messenger": "Messenger", "instagram": "Instagram",
    "viber": "Viber", "slack": "Slack", "discord": "Discord",
}
CHECK_NAMES = {
    "meta_verify": "Токен регистрации webhook",
    "meta_signature": "Ключ проверки подписи Meta",
    "meta_version": "Формат версии Graph API",
    "delivery_token": "Токен отправки",
    "destination": "ID ресурса отправителя API",
    "signed_link": "HTTPS Mini App и ключ подписи",
    "shared_token": "Токен Viber API / подписи",
    "sender_name": "Имя отправителя",
    "signing_secret": "Ключ проверки подписи Slack",
    "interaction_key": "Публичный ключ Discord (формат)",
}
ENDPOINTS = {
    "whatsapp": "/channels/meta/webhook", "messenger": "/channels/meta/webhook",
    "instagram": "/channels/meta/webhook", "viber": "/channels/viber/webhook",
    "slack": "/channels/slack/events", "discord": "/channels/discord/interactions",
}
CONFIG_KEYS = {
    "whatsapp": {
        "meta_verify": "META_VERIFY_TOKEN", "meta_signature": "META_APP_SECRET",
        "meta_version": "META_GRAPH_API_VERSION", "delivery_token": "WHATSAPP_ACCESS_TOKEN",
        "destination": "WHATSAPP_PHONE_NUMBER_ID",
    },
    "messenger": {
        "meta_verify": "META_VERIFY_TOKEN", "meta_signature": "META_APP_SECRET",
        "meta_version": "META_GRAPH_API_VERSION", "delivery_token": "MESSENGER_PAGE_ACCESS_TOKEN",
    },
    "instagram": {
        "meta_verify": "META_VERIFY_TOKEN", "meta_signature": "META_APP_SECRET",
        "meta_version": "META_GRAPH_API_VERSION", "delivery_token": "INSTAGRAM_ACCESS_TOKEN",
        "destination": "INSTAGRAM_BUSINESS_ACCOUNT_ID",
    },
    "viber": {"shared_token": "VIBER_AUTH_TOKEN", "sender_name": "VIBER_BOT_NAME"},
    "slack": {"signing_secret": "SLACK_SIGNING_SECRET", "delivery_token": "SLACK_BOT_TOKEN"},
    "discord": {"interaction_key": "DISCORD_PUBLIC_KEY"},
}
for config in CONFIG_KEYS.values():
    config["signed_link"] = "MINIAPP_URL, CHANNEL_LINK_SECRET"
LANG_NAMES = {"uk": "Українська", "ru": "Русский", "en": "English"}
ACTIVITY_NAMES = {
    "unknown": "Не наблюдалось в текущем процессе",
    "accepted": "Входящее событие принято",
    "handled": "Локальная обработка завершена",
    "error": "Ошибка локальной обработки",
}


def _badges(delivery, now):
    badges = {}
    for channel, item in delivery["inventory"].items():
        checks = item["checks"]
        if any(value is None for value in checks.values()):
            state = "Нет свежих данных"
        elif all(checks.values()):
            state = "Локальные параметры заполнены"
        else:
            state = "Настройка не завершена"
        activity = item["activity"]
        at = activity["at"]
        observed = ACTIVITY_NAMES[activity["state"]]
        if at is not None and not 0 <= now - at <= 31 * 86400:
            observed = "Нет свежего наблюдения"
            at = None
        badges[channel] = {
            "state": state, "checks": checks, "activity": observed,
            "observed": datetime.fromtimestamp(at, UTC).strftime("%d.%m.%Y %H:%M UTC") if at else None,
        }
    return badges


def _display(request, db, actor, *, draft=None, error=None, status=200, preview=False):
    state = store.state_for(db, spec=SPEC)
    now = int(time.time())
    delivery = control_delivery(db, now, WIRE)
    result = form_page(
        request, "admin_bot_channels.html", user=actor, state=state,
        draft=state["draft"] if draft is None else draft,
        live=store.active_payload(db, spec=SPEC)[1],
        channels=CHANNEL_NAMES, checks=CHECK_NAMES, endpoints=ENDPOINTS, config_keys=CONFIG_KEYS,
        langs=LANG_NAMES, fields=contract.FIELDS, defaults=contract.DEFAULT_CTA,
        delivery=delivery, badges=_badges(delivery, now),
        page_path=ADMIN_PATH, error=error, preview=preview,
    )
    result.status_code = status
    return result


@router.get(ADMIN_PATH, response_class=HTMLResponse)
def channels(request: Request):
    with session_factory()() as db:
        return _display(request, db, require_operator_page(request, db))


def _content(data):
    allowed = {"revision", "csrf_token", "action", "suppress_whatsapp_preview"} | {
        f"{channel}_fallback" for channel in contract.CHANNELS
    } | {
        f"{channel}_{lang}_{field}"
        for channel in contract.CHANNELS for lang in contract.LANGUAGES for field in contract.FIELDS
    }
    if set(data) - allowed or data.get("suppress_whatsapp_preview", "") not in ("", "1"):
        raise ValueError("Unexpected fields")
    return contract.validate_content({
        "channels": {
            channel: {
                "fallback": data[f"{channel}_fallback"],
                "locales": {
                    lang: {field: data[f"{channel}_{lang}_{field}"].strip() for field in contract.FIELDS}
                    for lang in contract.LANGUAGES
                },
            }
            for channel in contract.CHANNELS
        },
        "suppress_whatsapp_preview": data.get("suppress_whatsapp_preview") == "1",
    })


@router.post(ADMIN_PATH, response_class=HTMLResponse)
async def edit_channels(request: Request):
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
            if action in ("save", "preview"):
                content = _content(data)
                if action == "preview":
                    return _display(request, db, actor, draft=content, preview=True)
                store.save(db, content, actor=actor.id, revision=rev, spec=SPEC)
            elif action in ("publish", "rollback"):
                if set(data) - {"revision", "csrf_token", "action", "confirm", "version"}:
                    raise ValueError
                if data.get("confirm") != "1":
                    raise ValueError
                version = int(data["version"]) if action == "rollback" else None
                if version is not None and not 0 <= version < 2**31:
                    raise ValueError
                if version != 0 and not control_delivery(db, int(time.time()), WIRE)["ready"]:
                    return _display(request, db, actor, error="Нет свежей квитанции омниканального адаптера.",
                                    status=409)
                store.switch(db, actor=actor.id, revision=rev, version=version, spec=SPEC)
            else:
                raise ValueError
        except store.ConcurrentEdit:
            return _display(request, db, actor, draft=content, error="Параллельное изменение. Проверьте ревизию.",
                            status=409)
        except (ValueError, LookupError, KeyError):
            return _display(request, db, actor, draft=content,
                            error="Проверьте поля, лимиты и подтверждение. Ссылки, логины, упоминания и HTML запрещены.",
                            status=422)
    return RedirectResponse(ADMIN_PATH, status_code=303, headers={"Cache-Control": "no-store"})


@router.get(contract.PATH)
def read_channels(request: Request):
    return read_control(request, WIRE)


@router.post(contract.PATH + "/receipt")
async def confirm_channels(request: Request):
    return await confirm_control(request, WIRE)
