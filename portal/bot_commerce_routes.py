"""Operator control registry and opt-in financial policy for new Food_Porn invoices."""
from __future__ import annotations

import os
import re
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from portal import bot_commerce_contract as contract
from portal import bot_control_store as store
from portal import fleet_direct as direct
from portal import managed_bot_graphs as graphs
from portal import numerologics_monitor, numerologics_pricing
from portal.bot_channel_routes import WIRE as CHANNEL_WIRE
from portal.bot_control_routes import (
    PRESENTATION_WIRE,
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
HUB_PATH = "/admin/fleet/control"
ADMIN_PATH = "/admin/fleet/food_porn/commerce"
OWNER_ENV = "OMNI_FOOD_COMMERCE_OWNER_ID"
SPEC = store.ControlSpec("food_porn_commerce", contract.empty_content, contract.validate_content)
WIRE = ControlWire(SPEC, contract.PATH, contract.DOMAIN, contract.RECEIPT, contract.SIGNATURE_HEADER,
                   contract.empty_inventory, contract.validate_inventory, contract.MAX_RECEIPT)


def can_edit(actor):
    owner = os.getenv(OWNER_ENV, "").strip().lower()
    return bool(re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", owner)) and actor.id.lower() == owner


def publish_ready(delivery):
    return (delivery["ready"] and delivery["inventory"]["opted_in"]
            and delivery["inventory"]["gateway"] == "configured")


def _display(request, db, actor, *, draft=None, error=None, status=200, preview=False):
    state = store.state_for(db, spec=SPEC)
    delivery = control_delivery(db, int(time.time()), WIRE)
    result = form_page(
        request, "admin_bot_commerce.html", user=actor, state=state,
        draft=state["draft"] if draft is None else draft, live=store.active_payload(db, spec=SPEC)[1],
        delivery=delivery, can_edit=can_edit(actor), can_publish=publish_ready(delivery),
        page_path=ADMIN_PATH, error=error, preview=preview,
        modes={"local": "Локальная цена", "override": "Новая цена из OmniFactory", "pause": "Пауза новых счетов"},
    )
    result.status_code = status
    result.headers["Cache-Control"] = "no-store"
    result.headers["X-Robots-Tag"] = "noindex"
    return result


@router.get(HUB_PATH, response_class=HTMLResponse)
def control_hub(request: Request):
    with session_factory()() as db:
        actor = require_operator_page(request, db)
        now = int(time.time())
        packages = [
            {"title": title, "path": path, "active": store.state_for(db, spec=wire.spec)["active"],
             "delivery": control_delivery(db, now, wire)}
            for title, path, wire in (
                ("Контент Telegram", "/admin/fleet/food_porn/presentation", PRESENTATION_WIRE),
                ("Шесть каналов связи", "/admin/fleet/food_porn/channels", CHANNEL_WIRE),
                ("Коммерческая политика", ADMIN_PATH, WIRE),
            )
        ]
        scenarios = []
        for binding in (graphs.FOOD_MENU, graphs.FOOD_STOREFRONT, graphs.SUPPORT_CONFIRMATION):
            state = graphs.get_state(db, binding)
            receipt = (direct.menu_receipt(db, state["active"], now=now,
                                           storefront=binding == graphs.FOOD_STOREFRONT)
                       if binding.bot == "food_porn" else None)
            scenarios.append({"binding": binding, "active": state["active"], "receipt": receipt,
                              "routes": state.get("live_routes", {})})
        tariff, revision = numerologics_pricing.current(db)
        result = form_page(
            request, "admin_bot_control_hub.html", user=actor, packages=packages,
            scenarios=scenarios, tariff=tariff, revision=revision,
            numerology_token=numerologics_pricing.token_configured(),
            numerology_monitor=numerologics_monitor.snapshot(), commerce_edit=can_edit(actor),
        )
    result.headers["Cache-Control"] = "no-store"
    result.headers["X-Robots-Tag"] = "noindex"
    return result


@router.get(ADMIN_PATH, response_class=HTMLResponse)
def commerce(request: Request):
    with session_factory()() as db:
        return _display(request, db, require_operator_page(request, db))


def _content(data):
    if set(data) - {"csrf_token", "revision", "action", "mode", "price"}:
        raise ValueError
    mode = data["mode"]
    price = data.get("price", "").strip()
    if mode != "override" and price:
        raise ValueError("Clear price unless override")
    return contract.validate_content({"menu_wayforpay": {"mode": mode, "price_uah": price or None}})


@router.post(ADMIN_PATH, response_class=HTMLResponse)
async def edit_commerce(request: Request):
    data = await _form(request)
    verify_csrf(request, data.get("csrf_token", ""))
    with session_factory()() as db:
        actor = require_operator(request, db)
        if not can_edit(actor):
            raise HTTPException(403, "Dedicated commerce owner required")
        if not lead_intake_configured():
            raise HTTPException(503)
        content = None
        try:
            revision = int(data["revision"])
            if not 0 <= revision < 2**31 - 1:
                raise ValueError
            action = data["action"]
            if action in {"preview", "save"}:
                content = _content(data)
                if action == "preview":
                    return _display(request, db, actor, draft=content, preview=True)
                store.save(db, content, actor=actor.id, revision=revision, spec=SPEC)
            elif action in {"publish", "rollback"}:
                if (set(data) - {"csrf_token", "revision", "action", "confirm", "version"}
                        or data.get("confirm") != "1"):
                    raise ValueError
                version = int(data["version"]) if action == "rollback" else None
                if version is not None and not 0 <= version < 2**31:
                    raise ValueError
                if version != 0 and not publish_ready(control_delivery(db, int(time.time()), WIRE)):
                    return _display(request, db, actor, error="Нет свежего разрешения рабочего адаптера.", status=409)
                store.switch(db, actor=actor.id, revision=revision, version=version, spec=SPEC)
            else:
                raise ValueError
        except store.ConcurrentEdit:
            return _display(request, db, actor, draft=content,
                            error="Ревизия изменилась. Сверьте текущую версию.", status=409)
        except (ValueError, LookupError, KeyError):
            return _display(request, db, actor, draft=content,
                            error="Проверьте режим, цену в формате 100.00 и подтверждение.", status=422)
    return RedirectResponse(ADMIN_PATH, status_code=303, headers={"Cache-Control": "no-store"})


@router.get(contract.PATH)
def read_commerce(request: Request):
    return read_control(request, WIRE)


@router.post(contract.PATH + "/receipt")
async def confirm_commerce(request: Request):
    return await confirm_control(request, WIRE)
