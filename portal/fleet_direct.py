"""Read and receive the Food_Porn operational heartbeat without a separate registry."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import time
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import BigInteger, Column, Integer, String, Table, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from portal.db import Base, lead_intake_configured, session_factory
from portal.fleet_gateway import STALE_AFTER, Observation
from portal.managed_bot_graphs import (
    active_flexible_food_routes,
    active_food_release,
    active_food_routes,
    active_storefront,
)

BOT_KEY = "food_porn"
USERNAME = "MenuDishesForLove_bot"
SECRET_ENV = "OMNI_FLEET_DIRECT_FOOD_PORN_SECRET"
MAX_BODY = 1024
MAX_AGE = 90
GRAPH_PATH = "/internal/owned-bots/food-porn/menu-steps/v1"
GRAPH_PATH_EXTENDED = "/internal/owned-bots/food-porn/menu-steps/v2"
GRAPH_PATH_FLEX = "/internal/owned-bots/food-porn/menu-steps/v4"
GRAPH_PATH_ROUTES = "/internal/owned-bots/food-porn/menu-steps/v3"
RECEIPT_PATH = GRAPH_PATH_ROUTES + "/receipt"
RECEIPT_DOMAIN = b"MENU-RECEIPT-V1\n"
STOREFRONT_PATH = "/internal/owned-bots/food-porn/storefront/v1"
STOREFRONT_RECEIPT = STOREFRONT_PATH + "/receipt"
STOREFRONT_DOMAIN = b"STOREFRONT-V1\n"
STOREFRONT_RECEIPT_DOMAIN = b"STOREFRONT-RECEIPT-V1\n"
RECEIPT_MAX_AGE = 180  # Same lifetime as Food_Porn's verified plan.
router = APIRouter()

signals = Table(
    "fleet_direct_signals", Base.metadata,
    Column("bot_key", String(64), primary_key=True),
    Column("telegram_bot_id", BigInteger, nullable=False),
    Column("observed_epoch", BigInteger, nullable=False),
    Column("menu_graph_epoch", BigInteger, nullable=True),
    Column("menu_graph_v2_epoch", BigInteger, nullable=True),
    Column("menu_graph_v3_epoch", BigInteger, nullable=True),
    Column("menu_graph_v4_epoch", BigInteger, nullable=True),
    Column("menu_receipt_epoch", BigInteger, nullable=True),
    Column("menu_receipt_version", Integer, nullable=True),
    Column("storefront_graph_epoch", BigInteger, nullable=True),
    Column("storefront_receipt_epoch", BigInteger, nullable=True),
    Column("storefront_receipt_version", Integer, nullable=True),
)


def configured_secret() -> str:
    value = os.getenv(SECRET_ENV, "").strip()
    return value if re.fullmatch(r"[a-f0-9]{64}", value) else ""


def parse_identity(raw: bytes) -> int:
    try:
        event = json.loads(raw)
        if not isinstance(event, dict) or set(event) != {"type", "event_id", "data"}:
            raise ValueError
        event_id, data = event["event_id"], event["data"]
        if (
            event["type"] != "bot.fleet_heartbeat"
            or not isinstance(event_id, str) or not re.fullmatch(r"[a-f0-9]{32}", event_id)
            or not isinstance(data, dict) or set(data) != {"telegram_bot_id", "telegram_username"}
        ):
            raise ValueError
        ident, username = data["telegram_bot_id"], data["telegram_username"]
        if (
            type(ident) is not int or not 0 < ident < 2**52
            or not isinstance(username, str) or username.casefold() != USERNAME.casefold()
        ):
            raise ValueError
        return ident
    except (ValueError, UnicodeError, RecursionError):
        raise HTTPException(422, "Invalid heartbeat") from None


def record_signal(ident: int, stamp: int, now: int) -> None:
    # Freshness is capped at receipt time, never calculated from a future client clock.
    seen = min(stamp, now)
    try:
        with session_factory()() as db:
            dialect = db.get_bind().dialect.name
            insert = {"postgresql": pg_insert, "sqlite": sqlite_insert}.get(dialect)
            if insert is None:
                raise HTTPException(503, "Heartbeat storage unavailable")
            stmt = insert(signals).values(bot_key=BOT_KEY, telegram_bot_id=ident, observed_epoch=seen)
            db.execute(stmt.on_conflict_do_update(
                index_elements=[signals.c.bot_key],
                set_={"observed_epoch": stmt.excluded.observed_epoch},
                where=(signals.c.telegram_bot_id == ident) & (signals.c.observed_epoch < seen),
            ))
            pinned = db.scalar(select(signals.c.telegram_bot_id).where(signals.c.bot_key == BOT_KEY))
            if pinned != ident:
                raise HTTPException(409, "Bot identity changed")
            db.commit()
    except SQLAlchemyError:
        raise HTTPException(503, "Heartbeat storage unavailable") from None


@router.post("/api/v1/events")
async def receive_heartbeat(request: Request):
    secret = configured_secret()
    if not secret or not lead_intake_configured():
        raise HTTPException(404, "Not found")
    stamp = request.headers.get("X-Timestamp", "")
    signature = request.headers.get("X-Signature", "")
    now = int(time.time())
    if (
        request.headers.get("X-Bot-Key") != BOT_KEY
        or not re.fullmatch(r"[0-9]{1,12}", stamp)
        or not re.fullmatch(r"[a-f0-9]{64}", signature)
        or abs(now - int(stamp)) > MAX_AGE
    ):
        raise HTTPException(403, "Invalid heartbeat signature")
    raw = bytearray()
    try:
        async for chunk in request.stream():
            if len(raw) + len(chunk) > MAX_BODY:
                raise HTTPException(413, "Heartbeat too large")
            raw.extend(chunk)
    except ClientDisconnect:
        raise HTTPException(400, "Incomplete heartbeat") from None
    body = bytes(raw)
    expected = hmac.new(secret.encode(), stamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        raise HTTPException(403, "Invalid heartbeat signature")
    await run_in_threadpool(record_signal, parse_identity(body), int(stamp), now)
    return {"ok": True}


def observation(db, *, now: datetime | None = None) -> Observation | None:
    if not configured_secret():
        return None
    if not lead_intake_configured():
        return Observation(BOT_KEY, USERNAME, "Хранилище сигнала недоступно")
    try:
        row = db.execute(select(signals).where(signals.c.bot_key == BOT_KEY)).one_or_none()
    except SQLAlchemyError:
        return Observation(BOT_KEY, USERNAME, "Хранилище сигнала недоступно")
    if row is None:
        return Observation(BOT_KEY, USERNAME, "Первый сигнал ещё не получен")
    seen = datetime.fromtimestamp(row.observed_epoch, UTC)
    now = now or datetime.now(UTC)
    if seen > now:
        return Observation(BOT_KEY, USERNAME, "Время сигнала некорректно")
    status = "Сигнал устарел" if now - seen > STALE_AFTER else "Сигнал получен"
    return Observation(
        BOT_KEY, USERNAME, status, telegram_id=row.telegram_bot_id,
        heartbeat_utc=seen.strftime("%Y-%m-%d %H:%M:%S UTC"),
        mini_crm_url=f"https://t.me/{USERNAME}?start=fleet_crm",
    )


def menu_graph_ready(db, *, extended: bool = False, routes: bool = False, flexible: bool = False) -> bool:
    if not configured_secret() or not lead_intake_configured():
        return False
    field = (signals.c.menu_graph_v4_epoch if flexible else signals.c.menu_graph_v3_epoch if routes else
             signals.c.menu_graph_v2_epoch if extended else signals.c.menu_graph_epoch)
    last = db.scalar(select(field).where(signals.c.bot_key == BOT_KEY))
    return last is not None and 0 <= int(time.time()) - last <= int(STALE_AFTER.total_seconds())


@router.get(GRAPH_PATH, include_in_schema=False)
@router.get(GRAPH_PATH_EXTENDED, include_in_schema=False)
@router.get(GRAPH_PATH_ROUTES, include_in_schema=False)
@router.get(GRAPH_PATH_FLEX, include_in_schema=False)
@router.get(STOREFRONT_PATH, include_in_schema=False)
def pull_food_menu_steps(request: Request):
    path = request.url.path
    storefront = path == STOREFRONT_PATH
    protocol = 0 if storefront else (GRAPH_PATH, GRAPH_PATH_EXTENDED, GRAPH_PATH_ROUTES, GRAPH_PATH_FLEX).index(path) + 1
    domain = STOREFRONT_DOMAIN if storefront else f"MENU-V{protocol}\n".encode()
    secret = configured_secret()
    if not secret or not lead_intake_configured():
        raise HTTPException(404)
    stamp, nonce = (request.headers.get(name, "") for name in ("X-Timestamp", "X-Nonce"))
    ident = request.headers.get("X-Bot-Id", "")
    signature = request.headers.get("X-Signature", "")
    now = int(time.time())
    if (not re.fullmatch(r"[0-9]{1,12}", stamp) or abs(now - int(stamp)) > MAX_AGE
            or not re.fullmatch(r"[a-f0-9]{32}", nonce) or not re.fullmatch(r"[1-9][0-9]{0,15}", ident)
            or not re.fullmatch(r"[a-f0-9]{64}", signature)):
        raise HTTPException(403)
    intent = f"GET\n{path}\n{stamp}\n{nonce}\n{ident}".encode()
    if not hmac.compare_digest(signature, hmac.digest(secret.encode(), intent, "sha256").hex()):
        raise HTTPException(403)
    try:
        with session_factory()() as db:
            clocks = {"storefront_graph_epoch" if storefront else "menu_graph_epoch": now}
            if protocol >= 2:
                clocks["menu_graph_v2_epoch"] = now
            if protocol >= 3:
                clocks["menu_graph_v3_epoch"] = now
            if protocol == 4:
                clocks["menu_graph_v4_epoch"] = now
            result = db.execute(update(signals).where(
                signals.c.bot_key == BOT_KEY, signals.c.telegram_bot_id == int(ident),
                signals.c.observed_epoch >= now - int(STALE_AFTER.total_seconds()),
            ).values(**clocks))
            if result.rowcount != 1:
                raise HTTPException(409, "Direct trusted heartbeat required")
            if storefront:
                version, order = active_storefront(db)
                payload = {"version": version, "order": order}
            elif protocol == 4:
                version, routes, intros = active_flexible_food_routes(db)
                payload = {"version": version, "routes": routes, "intros": intros}
            elif protocol == 3:
                version, routes = active_food_routes(db)
                payload = {"version": version, "routes": routes}
            else:
                version, steps = active_food_release(db)
                payload = {"version": version, "steps": steps if protocol == 2 else steps[:3]}
            db.commit()
    except (ValueError, SQLAlchemyError):
        raise HTTPException(503, "Graph unavailable") from None
    raw = json.dumps(payload, separators=(",", ":")).encode()
    return Response(raw, media_type="application/json", headers={
        "Cache-Control": "no-store",
        "X-Graph-Signature": hmac.digest(secret.encode(), domain + nonce.encode() + b"\n" + raw,
                                        "sha256").hex(),
    })


def menu_receipt(db, active: int, *, now: int | None = None, storefront: bool = False) -> dict:
    result = {"state": "unreported", "version": None, "seen": None}
    if not configured_secret() or not lead_intake_configured():
        return result
    now = int(time.time()) if now is None else now
    prefix = "storefront" if storefront else "menu"
    row = db.execute(select(signals.c[f"{prefix}_receipt_version"], signals.c[f"{prefix}_receipt_epoch"])
                     .where(signals.c.bot_key == BOT_KEY)).one_or_none()
    if row and row[0] is not None and row[1] is not None:
        version, seen = row
        state = ("stale" if not 0 <= now - seen < RECEIPT_MAX_AGE
                 else "confirmed" if version == active else "different")
        result = {"state": state, "version": version, "seen": seen}
    return result


def _record_menu_receipt(ident: int, stamp: int, now: int, version: int, storefront: bool = False) -> None:
    seen = stamp
    prefix = "storefront" if storefront else "menu"
    received = signals.c[f"{prefix}_receipt_epoch"]
    delivery = signals.c.storefront_graph_epoch if storefront else signals.c.menu_graph_v3_epoch
    try:
        with session_factory()() as db:
            # An older or repeated receipt must not renew the proof. A receipt
            # for a prior release is allowed: it explains a rollout mismatch.
            trusted = (
                (signals.c.bot_key == BOT_KEY) & (signals.c.telegram_bot_id == ident)
                & (signals.c.observed_epoch >= now - int(STALE_AFTER.total_seconds()))
                & (delivery >= now - MAX_AGE)
            )
            changed = db.execute(update(signals).where(
                trusted, received.is_(None) | (received < seen),
            ).values({received: seen, signals.c[f"{prefix}_receipt_version"]: version}))
            if changed.rowcount != 1 and db.scalar(select(signals.c.bot_key).where(trusted)) is None:
                raise HTTPException(409, "Direct trusted graph read required")
            db.commit()
    except SQLAlchemyError:
        raise HTTPException(503, "Receipt storage unavailable") from None


@router.post(RECEIPT_PATH, include_in_schema=False)
@router.post(STOREFRONT_RECEIPT, include_in_schema=False)
async def receive_menu_receipt(request: Request):
    storefront = request.url.path == STOREFRONT_RECEIPT
    domain = STOREFRONT_RECEIPT_DOMAIN if storefront else RECEIPT_DOMAIN
    secret = configured_secret()
    if not secret or not lead_intake_configured():
        raise HTTPException(404)
    stamp = request.headers.get("X-Timestamp", "")
    signature = request.headers.get("X-Signature", "")
    now = int(time.time())
    if (not re.fullmatch(r"[0-9]{1,12}", stamp) or not -5 <= now - int(stamp) <= MAX_AGE
            or not re.fullmatch(r"[a-f0-9]{64}", signature)):
        raise HTTPException(403)
    raw = bytearray()
    try:
        async for chunk in request.stream():
            if len(raw) + len(chunk) > MAX_BODY:
                raise HTTPException(413, "Receipt too large")
            raw.extend(chunk)
    except ClientDisconnect:
        raise HTTPException(400, "Incomplete receipt") from None
    expected = hmac.digest(secret.encode(), domain + stamp.encode() + b"\n" + raw, "sha256").hex()
    if not hmac.compare_digest(signature, expected):
        raise HTTPException(403)
    try:
        payload = json.loads(raw)
        if not isinstance(payload, dict) or set(payload) != {"bot_id", "version"}:
            raise ValueError
        ident, version = payload["bot_id"], payload["version"]
        if type(ident) is not int or not 0 < ident < 2**52 or type(version) is not int or not 0 <= version < 2**31:
            raise ValueError
    except (ValueError, UnicodeError, RecursionError):
        raise HTTPException(422, "Invalid receipt") from None
    await run_in_threadpool(_record_menu_receipt, ident, int(stamp), now, version, storefront)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
