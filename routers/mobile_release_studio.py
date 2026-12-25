"""Owner-only Mobile Release Studio; read-only public update metadata."""
from __future__ import annotations

import os
from typing import Literal

from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from portal import mobile_releases as releases
from portal.bot_finance import finance_operator_ids
from portal.db import has_portal_postgres, session_factory
from portal.nexus import is_nexus_owner
from portal.routes import current_customer, form_page
from portal.security import secure_request, verify_csrf
from portal.support_admin import require_operator
from routers.managed_web import PRIVATE

router = APIRouter(include_in_schema=False)
ROOT = "/admin/sites/mobile"
STATUS = {
    "published": "Предложение обновления опубликовано.",
    "withdrawn": "Предложение обновления отозвано. Установленные версии не меняются.",
    "discarded": "Кандидат архивирован.",
    "conflict": "Состояние уже изменилось. Сверьте версии перед повторным действием.",
    "signer_mismatch": "Нет настроенной постоянной подписи CI либо отпечатки не совпадают.",
    "source_mismatch": "Неизменяемый тег GitHub не совпадает с коммитом CI.",
    "asset_mutable": "GitHub Release должен быть неизменяемым (Immutable releases).",
    "asset_mismatch": "Скачанные байты или SHA-256 не совпадают с аттестацией CI.",
    "asset_unavailable": "Не удалось подтвердить GitHub Release и прочитать APK целиком.",
    "repo_token_missing": "Не настроен отдельный доступ только для чтения закрытых GEN-OS Release.",
    "downgrade": "Понижение кода версии запрещено. Выпустите исправление с новым кодом.",
    "invalid": "Операция неприменима к этому релизу.",
    "unavailable": "Хранилище релизов недоступно. Публичное предложение не изменено.",
}


def durable():
    return not os.getenv("RAILWAY_ENVIRONMENT_ID") or has_portal_postgres()


@router.get(ROOT, response_class=HTMLResponse)
@router.get(ROOT + "/", response_class=HTMLResponse)
def dashboard(request: Request, result: str = Query("", max_length=24), page: int = Query(1, ge=1, le=50000)):
    secure_request(request)
    with session_factory()() as db:
        if current_customer(request, db) is None:
            return RedirectResponse("/account/login?next=" + ROOT, status_code=303, headers=PRIVATE)
        user = require_operator(request, db)
        if not is_nexus_owner(user):
            raise HTTPException(403, "Управление мобильными релизами доступно только владельцу")
        state = active = None
        records, audit = [], []
        has_next = False
        error = ""
        try:
            if not durable():
                raise releases.ReleaseError("unavailable")
            state = releases.channel(db)
            active = db.get(releases.MobileRelease, state.active_code) if state.active_code is not None else None
            records = list(db.scalars(select(releases.MobileRelease).order_by(
                releases.MobileRelease.version_code.desc(),
            ).offset((page - 1) * 30).limit(31)))
            has_next = len(records) > 30
            audit = list(db.scalars(select(releases.MobileReleaseAudit).order_by(
                releases.MobileReleaseAudit.id.desc(),
            ).limit(releases.MAX_ACTIONS)))
        except (releases.ReleaseError, SQLAlchemyError):
            state = active = None
            records, audit = [], []
            error = STATUS["unavailable"]
        response = form_page(
            request, "admin_mobile_release.html", user=user,
            finance_enabled=user.id.lower() in finance_operator_ids(),
            is_owner=True, current=state, active=active, releases=records[:30], audit=audit,
            pinned=releases.signer_pin() is not None,
            configured=releases.ingest_configured(), repo_read=releases.repo_read_configured(),
            manifest_path=releases.MANIFEST_PATH, ingest_path=releases.INGEST_PATH,
            repo_url=releases.REPO_URL, package_id=releases.PACKAGE,
            message=STATUS.get(result, ""), error=error, page=page, has_next=has_next,
        )
    response.headers.update(PRIVATE)
    return response


def _owner(request, csrf_token):
    with session_factory()() as db:
        user = require_operator(request, db)
        if not is_nexus_owner(user):
            raise HTTPException(403, "Только владелец платформы")
        verify_csrf(request, csrf_token)
        return user.id


def _result(code):
    return RedirectResponse(ROOT + "?result=" + (code if code in STATUS else "unavailable"), status_code=303, headers=PRIVATE)


@router.post(ROOT + "/publish")
def publish(
    request: Request, csrf_token: str = Form(..., max_length=200),
    revision: int = Form(..., ge=0, le=releases.MAX_REVISION),
    version_code: int = Form(..., ge=1, le=releases.MAX_VERSION),
    visibility: Literal["public", "repository"] = Form(...),
    confirm: str = Form(..., max_length=24),
):
    actor = _owner(request, csrf_token)
    if confirm != "publish":
        raise HTTPException(422, "Подтвердите публикацию метаданных обновления")
    try:
        if not durable():
            raise releases.ReleaseError("unavailable")
        with session_factory()() as db:
            row = releases.prepare_publish(db, revision, version_code)
        # No DB locks or session during download. Immutable CI record and CAS are
        # rechecked in a fresh transaction before the active pointer changes.
        releases.verify_asset(row, visibility)
        with session_factory()() as db:
            releases.publish(db, revision, version_code, actor, visibility)
    except releases.ReleaseError as exc:
        # Failed verification never activates an offer. Record bounded code only.
        if exc.code not in {"conflict", "invalid", "unavailable"} and durable():
            try:
                with session_factory()() as db:
                    releases.audit(db, "publish", version_code, revision, actor, exc.code)
                    db.commit()
            except SQLAlchemyError:
                pass
        return _result(exc.code)
    except SQLAlchemyError:
        return _result("unavailable")
    return _result("published")


@router.post(ROOT + "/withdraw")
def withdraw(
    request: Request, csrf_token: str = Form(..., max_length=200),
    revision: int = Form(..., ge=0, le=releases.MAX_REVISION),
    version_code: int = Form(..., ge=1, le=releases.MAX_VERSION),
    confirm: str = Form(..., max_length=24),
):
    actor = _owner(request, csrf_token)
    if confirm != "withdraw":
        raise HTTPException(422, "Подтвердите отзыв предложения")
    try:
        if not durable():
            raise releases.ReleaseError("unavailable")
        with session_factory()() as db:
            releases.withdraw(db, revision, version_code, actor)
    except releases.ReleaseError as exc:
        return _result(exc.code)
    except SQLAlchemyError:
        return _result("unavailable")
    return _result("withdrawn")


@router.post(ROOT + "/discard")
def discard(
    request: Request, csrf_token: str = Form(..., max_length=200),
    revision: int = Form(..., ge=0, le=releases.MAX_REVISION),
    version_code: int = Form(..., ge=1, le=releases.MAX_VERSION),
    confirm: str = Form(..., max_length=24),
):
    actor = _owner(request, csrf_token)
    if confirm != "discard":
        raise HTTPException(422, "Подтвердите архивирование кандидата")
    try:
        if not durable():
            raise releases.ReleaseError("unavailable")
        with session_factory()() as db:
            releases.abandon(db, revision, version_code, actor)
    except releases.ReleaseError as exc:
        return _result(exc.code)
    except SQLAlchemyError:
        return _result("unavailable")
    return _result("discarded")


@router.post(releases.INGEST_PATH)
async def candidate(request: Request):
    secure_request(request)
    if not releases.ingest_configured() or not durable():
        return JSONResponse({"error": "unconfigured"}, status_code=503, headers=PRIVATE)
    if not releases.authorize_ingest(request.headers.get("Authorization", "")):
        return JSONResponse({"error": "unauthorized"}, status_code=401, headers=PRIVATE)
    if request.headers.get("Content-Type", "").split(";", 1)[0].lower() != "application/json":
        return JSONResponse({"error": "invalid"}, status_code=415, headers=PRIVATE)
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > releases.MAX_BODY:
            return JSONResponse({"error": "too_large"}, status_code=413, headers=PRIVATE)
        data.extend(chunk)
    try:
        receipt = releases.Candidate.model_validate_json(data)
    except (ValueError, ValidationError):
        return JSONResponse({"error": "invalid"}, status_code=422, headers=PRIVATE)
    return await run_in_threadpool(_store_receipt, receipt)


def _store_receipt(receipt):
    try:
        with session_factory()() as db:
            row, created = releases.stage(db, receipt)
            result = {"status": row.status, "version_code": row.version_code, "created": created}
    except releases.ReleaseError as exc:
        code = 409 if exc.code in {"conflict", "immutable", "downgrade", "capacity"} else 422
        return JSONResponse({"error": exc.code}, status_code=code, headers=PRIVATE)
    except SQLAlchemyError:
        return JSONResponse({"error": "unavailable"}, status_code=503, headers=PRIVATE)
    return JSONResponse(result, status_code=201 if created else 200, headers=PRIVATE)


@router.get(releases.MANIFEST_PATH)
def manifest(request: Request):
    secure_request(request)
    headers = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow", "X-Content-Type-Options": "nosniff"}
    try:
        if not durable():
            raise releases.ReleaseError("unavailable")
        with session_factory()() as db:
            offer = releases.public_offer(db)
        if offer is None:
            return JSONResponse({"error": "no_release"}, status_code=404, headers=headers)
        return JSONResponse(offer, headers=headers)
    except (releases.ReleaseError, SQLAlchemyError):
        return JSONResponse({"error": "unavailable"}, status_code=503, headers=headers)
