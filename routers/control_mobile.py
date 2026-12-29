"""OmniFactory Control native app: explicit device pairing and read-only API."""
from __future__ import annotations

import json
import os
from collections import defaultdict, deque
from threading import Lock
from time import monotonic
from urllib.parse import urlencode

from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from portal import control_mobile as control
from portal import control_mobile_snapshot as read_model
from portal import control_releases as release_registry
from portal.bot_finance import finance_operator_ids
from portal.db import has_portal_postgres, session_factory
from portal.models import utcnow
from portal.nexus import is_nexus_owner
from portal.routes import current_customer, form_page
from portal.security import SESSION_COOKIE, secure_request, token_hash, verify_csrf
from portal.support_admin import require_operator

router = APIRouter(include_in_schema=False)
API = "/api/control-mobile/v1"
DEVICE = "/account/control-device"
SECURITY = DEVICE + "/security"
PRIVATE = {
    "Cache-Control": "private, no-store",
    "X-Robots-Tag": "noindex, nofollow",
    "Referrer-Policy": "no-referrer",
    "Vary": "Authorization, Cookie",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; style-src 'self'; img-src 'self'; "
                               "form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
}
MESSAGES = {
    "wrong_code": "Цифры не совпадают. Сверьте код на экране приложения.",
    "locked": "Слишком много попыток. Создайте новый запрос в приложении.",
    "expired": "Запрос истёк. Создайте новый в приложении.",
    "used": "Запрос уже использован или отозван.",
    "retry": "Состояние запроса изменилось. Обновите страницу.",
    "forbidden": "Требуется действующая сессия владельца.",
    "unavailable": "Хранилище авторизации недоступно. Повторите позже.",
}
_RATE = defaultdict(deque)
_LOCK = Lock()


def _durable():
    return not os.getenv("RAILWAY_ENVIRONMENT_ID") or has_portal_postgres()


def _rate(request, kind, maximum):
    key = (request.client.host if request.client else "unknown", kind)
    now = monotonic()
    with _LOCK:
        if len(_RATE) >= 2048:
            for item in tuple(_RATE):
                if not _RATE[item] or _RATE[item][-1] <= now - 60:
                    del _RATE[item]
            if len(_RATE) >= 2048 and key not in _RATE:
                raise control.ControlError("retry", 429)
        hits = _RATE[key]
        while hits and hits[0] <= now - 60:
            hits.popleft()
        if len(hits) >= maximum:
            raise control.ControlError("retry", 429)
        hits.append(now)


def _json(value, status=200):
    return JSONResponse(value, status_code=status, headers=PRIVATE)


def _native(request, kind, maximum):
    secure_request(request)
    if request.headers.get("X-Omni-Control") != "1" or request.query_params:
        raise control.ControlError("invalid", 400)
    if not _durable():
        raise control.ControlError("unavailable", 503)
    _rate(request, kind, maximum)


async def _body(request, keys):
    if request.headers.get("Content-Type", "").split(";", 1)[0].lower() != "application/json":
        raise control.ControlError("invalid", 415)
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 2048:
            raise control.ControlError("invalid", 413)
        raw.extend(chunk)
    try:
        parsed = json.loads(raw)
    except (ValueError, RecursionError):
        raise control.ControlError("invalid", 422) from None
    if not isinstance(parsed, dict) or set(parsed) != keys:
        raise control.ControlError("invalid", 422)
    return parsed


def _api_operation(operation, *args):
    try:
        with session_factory()() as db:
            return _json(operation(db, *args))
    except control.ControlError as exc:
        return _json({"error": exc.code}, exc.status)
    except (SQLAlchemyError, ValueError, TypeError):
        return _json({"error": "unavailable"}, 503)


@router.post(API + "/device-start")
async def device_start(request: Request):
    try:
        _native(request, "start", 8)
        data = await _body(request, {"proof_sha256"})
    except control.ControlError as exc:
        return _json({"error": exc.code}, exc.status)
    return await run_in_threadpool(_api_operation, control.start, data["proof_sha256"])


@router.post(API + "/device-redeem")
async def device_redeem(request: Request):
    try:
        _native(request, "redeem", 35)
        data = await _body(request, {"challenge", "proof"})
    except control.ControlError as exc:
        return _json({"error": exc.code}, exc.status)
    return await run_in_threadpool(_api_operation, control.redeem, data["challenge"], data["proof"])


@router.post(API + "/device-start-v2")
async def device_start_v2(request: Request):
    try:
        _native(request, "start", 8)
        data = await _body(request, {"proof_sha256", "device_key", "device_label"})
    except control.ControlError as exc:
        return _json({"error": exc.code}, exc.status)
    return await run_in_threadpool(_api_operation, control.start, data["proof_sha256"],
                                   data["device_key"], data["device_label"])


@router.post(API + "/device-redeem-v2")
async def device_redeem_v2(request: Request):
    try:
        _native(request, "redeem", 35)
        data = await _body(request, {"challenge", "proof", "signature"})
    except control.ControlError as exc:
        return _json({"error": exc.code}, exc.status)
    return await run_in_threadpool(_api_operation, control.redeem, data["challenge"],
                                   data["proof"], data["signature"])


@router.post(API + "/renewal-start")
async def renewal_start(request: Request):
    try:
        _native(request, "renewal-start", 20)
        data = await _body(request, {"device_id"})
    except control.ControlError as exc:
        return _json({"error": exc.code}, exc.status)
    return await run_in_threadpool(_api_operation, control.renewal_start, data["device_id"])


@router.post(API + "/renewal-finish")
async def renewal_finish(request: Request):
    try:
        _native(request, "renewal-finish", 30)
        data = await _body(request, {"device_id", "challenge", "signature"})
    except control.ControlError as exc:
        return _json({"error": exc.code}, exc.status)
    return await run_in_threadpool(_api_operation, control.renewal_finish, data["device_id"],
                                   data["challenge"], data["signature"])


@router.get(API + "/snapshot")
def snapshot(request: Request):
    try:
        _native(request, "snapshot", 40)
    except control.ControlError as exc:
        return _json({"error": exc.code}, exc.status)

    def read(db):
        session = control.authorize(db, request.headers.get("Authorization", ""))
        return read_model.snapshot(db, session)

    return _api_operation(read)


@router.get(API + "/release")
def release_check(request: Request):
    try:
        _native(request, "release", 30)
    except control.ControlError as exc:
        return _json({"error": exc.code}, exc.status)

    def read(db):
        control.authorize(db, request.headers.get("Authorization", ""))
        try:
            offer = release_registry.private_offer(db)
        except release_registry.ReleaseError:
            raise control.ControlError("unavailable", 503) from None
        if offer is None:
            raise control.ControlError("no_release", 404)
        return offer

    return _api_operation(read)


@router.post(API + "/logout")
def logout(request: Request):
    try:
        _native(request, "logout", 15)
    except control.ControlError as exc:
        return _json({"error": exc.code}, exc.status)

    def close(db):
        session = control.authorize(db, request.headers.get("Authorization", ""))
        control.revoke(db, session)
        return {"revoked": True}

    return _api_operation(close)


def _owner(request, db, destination):
    secure_request(request)
    if current_customer(request, db) is None:
        return RedirectResponse("/account/login?" + urlencode({"next": destination}), status_code=303, headers=PRIVATE)
    owner = require_operator(request, db)
    if not is_nexus_owner(owner):
        raise HTTPException(403, "Только владелец OmniFactory")
    return owner


def _page(request, user, **context):
    response = form_page(
        request, "control_mobile_device.html", user=user, is_owner=True,
        finance_enabled=user.id.lower() in finance_operator_ids(), **context,
    )
    response.headers.update(PRIVATE)
    return response


def _device_read(request, user, db, challenge, result=""):
    error = MESSAGES.get(result, "")
    state = "expired"
    available = False
    persistent = False
    device_label = ""
    if not _durable():
        error = MESSAGES["unavailable"]
    else:
        try:
            row = control.get_challenge(db, challenge)
            state = row.state
            persistent = bool(row.device_key)
            device_label = row.device_label or ""
            available = row.state == "pending" and row.attempts < control.MAX_ATTEMPTS
            if row.state == "pending" and row.attempts >= control.MAX_ATTEMPTS:
                error = MESSAGES["locked"]
        except control.ControlError as exc:
            error = MESSAGES.get(exc.code, MESSAGES["expired"])
        except SQLAlchemyError:
            error = MESSAGES["unavailable"]
    return _page(request, user, security=False, available=available, challenge=challenge, state=state,
                 error=error, persistent=persistent, device_label=device_label)


@router.get(DEVICE, response_class=HTMLResponse)
def device(request: Request, challenge: str = Query(..., alias="request", min_length=32, max_length=32),
           result: str = Query("", max_length=24)):
    if not control.CHALLENGE_RE.fullmatch(challenge):
        raise HTTPException(404)
    with session_factory()() as db:
        owner = _owner(request, db, DEVICE + "?request=" + challenge)
        if isinstance(owner, RedirectResponse):
            return owner
        return _device_read(request, owner, db, challenge, result)


@router.post(DEVICE)
def confirm_device(
    request: Request, csrf_token: str = Form(..., max_length=200),
    challenge: str = Form(..., min_length=32, max_length=32),
    code: str = Form(..., max_length=6), confirm: str = Form(..., max_length=16),
):
    if not control.CHALLENGE_RE.fullmatch(challenge):
        raise HTTPException(404)
    if confirm != "approve":
        raise HTTPException(422, "Подтвердите доступ устройства")
    with session_factory()() as db:
        owner = _owner(request, db, DEVICE + "?request=" + challenge)
        if isinstance(owner, RedirectResponse):
            return owner
        verify_csrf(request, csrf_token)
        if not _durable():
            result = "unavailable"
        else:
            try:
                control.approve(db, challenge, code, owner.id, token_hash(request.cookies[SESSION_COOKIE]))
                result = ""
            except control.ControlError as exc:
                result = exc.code
            except SQLAlchemyError:
                result = "unavailable"
    return RedirectResponse(DEVICE + "?" + urlencode({"request": challenge, "result": result}), status_code=303, headers=PRIVATE)


@router.get(SECURITY, response_class=HTMLResponse)
def security(request: Request, revoked: bool = False):
    with session_factory()() as db:
        owner = _owner(request, db, SECURITY)
        if isinstance(owner, RedirectResponse):
            return owner
        count = None
        devices = []
        try:
            if _durable():
                count = db.scalar(select(func.count()).select_from(control.MobileControlSession).where(
                    control.MobileControlSession.owner_id == owner.id,
                    control.MobileControlSession.expires_at > utcnow(),
                ))
                devices = list(db.scalars(select(control.MobileControlDevice).where(
                    control.MobileControlDevice.owner_id == owner.id,
                ).order_by(control.MobileControlDevice.last_seen.desc())))

        except SQLAlchemyError:
            pass
        return _page(request, owner, security=True, count=count, devices=devices, revoked=revoked)


@router.post(SECURITY)
def revoke_all(request: Request, csrf_token: str = Form(..., max_length=200), confirm: str = Form(..., max_length=16)):
    if confirm != "revoke":
        raise HTTPException(422, "Подтвердите отзыв мобильных доступов")
    with session_factory()() as db:
        owner = _owner(request, db, SECURITY)
        if isinstance(owner, RedirectResponse):
            return owner
        verify_csrf(request, csrf_token)
        if not _durable():
            raise HTTPException(503, MESSAGES["unavailable"])
        control.revoke_all(db, owner.id)
    return RedirectResponse(SECURITY + "?revoked=true", status_code=303, headers=PRIVATE)


@router.post(SECURITY + "/revoke-device")
def revoke_device(request: Request, csrf_token: str = Form(..., max_length=200),
                  device_id: str = Form(..., min_length=64, max_length=64),
                  confirm: str = Form(..., max_length=16)):
    if confirm != "revoke":
        raise HTTPException(422, "Подтвердите отзыв устройства")
    with session_factory()() as db:
        owner = _owner(request, db, SECURITY)
        if isinstance(owner, RedirectResponse):
            return owner
        verify_csrf(request, csrf_token)
        if not _durable():
            raise HTTPException(503, MESSAGES["unavailable"])
        try:
            control.revoke_device(db, owner.id, device_id)
            db.commit()
        except control.ControlError as exc:
            raise HTTPException(exc.status, exc.code) from None
    return RedirectResponse(SECURITY, status_code=303, headers=PRIVATE)
