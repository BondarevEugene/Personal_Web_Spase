"""HTML routes for the internal cloud registry and first-party bot cloud tab."""
from __future__ import annotations

import json
import os
from datetime import timedelta

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from api.railway_resources import authorized_connection
from automation.cloud_railway_write import stage_log_level
from automation.railway_inspection import RailwayInspectError, inspect_binding
from portal.bot_finance import finance_operator_ids
from portal.cloud_hub import (
    ALLOWED_LEVELS,
    BOT_NAMES,
    MODES,
    PURPOSES,
    CloudBotLink,
    CloudResource,
    CloudResourceAudit,
    railway_summary,
    target_signature,
    validate_settings,
    validate_target,
)
from portal.cloud_provider_catalog import PROVIDERS
from portal.db import lead_intake_configured, session_factory
from portal.models import utcnow
from portal.routes import current_customer, form_page
from portal.security import secure_request, verify_csrf
from portal.support_admin import require_operator

router = APIRouter(prefix="/admin", include_in_schema=False)
HUB = "/admin/integrations"
PRIVATE = {"Cache-Control": "private, no-store", "X-Robots-Tag": "noindex, nofollow", "Vary": "Cookie",
           "Content-Security-Policy": "default-src 'none'; style-src 'self'; img-src 'self'; "
                                     "form-action 'self'; base-uri 'none'; frame-ancestors 'none'"}
EVENTS = {"created": "Ресурс добавлен", "updated": "Настройки сохранены",
          "bound": "Привязан к боту", "unbound": "Отвязан от бота",
          "checked": "Чтение подтверждено", "unavailable": "Чтение не удалось",
          "planned": "Черновик изменения сохранён", "sending": "Запрос на изменение отправляется",
          "accepted": "Railway принял изменение без деплоя", "unknown": "Результат записи не подтверждён"}


def _write_targets() -> set[str]:
    # Optional server-side authorization independent of the user's OAuth and UI mode.
    return {part.strip().lower() for part in os.getenv("OMNI_CLOUD_RAILWAY_WRITE_RESOURCES", "").split(",")
            if part.strip()}


@router.get("/integrations", response_class=HTMLResponse)
def cloud_hub(request: Request, provider: str = "railway"):
    return _render(request, provider=provider)


@router.get("/fleet/{bot_key}/passport/cloud", response_class=HTMLResponse)
def bot_cloud(request: Request, bot_key: str):
    return _render(request, bot_key=bot_key)


def _render(request: Request, *, bot_key: str | None = None, provider: str = "railway"):
    secure_request(request)
    with session_factory()() as db:
        if bot_key is not None and bot_key not in BOT_NAMES:
            raise HTTPException(404, "Карточка своего бота не найдена")
        if current_customer(request, db) is None:
            return RedirectResponse(f"/account/login?next={request.url.path}", status_code=303, headers=PRIVATE)
        user = require_operator(request, db)
        if provider not in PROVIDERS:
            raise HTTPException(404, "Платформа не найдена")
        statement = select(CloudResource).order_by(CloudResource.provider, CloudResource.label, CloudResource.id)
        if bot_key:
            statement = statement.join(CloudBotLink).where(CloudBotLink.bot_key == bot_key)
        resources = list(db.scalars(statement.limit(101)))
        choices = []
        if bot_key:
            choices = list(db.scalars(select(CloudResource).where(
                CloudResource.enabled.is_(True),
                ~CloudResource.id.in_(select(CloudBotLink.resource_id).where(CloudBotLink.bot_key == bot_key)),
            ).order_by(CloudResource.label, CloudResource.id).limit(100)))
        links: dict[str, list[str]] = {}
        if resources:
            for link in db.scalars(select(CloudBotLink).where(
                CloudBotLink.resource_id.in_([r.id for r in resources[:100]]),
            ).order_by(CloudBotLink.bot_key)):
                links.setdefault(link.resource_id, []).append(link.bot_key)
        journal = []
        if not bot_key:
            journal = db.execute(select(CloudResourceAudit, CloudResource.label)
                                 .join(CloudResource).order_by(CloudResourceAudit.created_at.desc()).limit(20)).all()
        response = form_page(
            request, "admin_cloud_hub.html", user=user, finance_enabled=user.id.lower() in finance_operator_ids(),
            resources=resources[:100], truncated=len(resources) > 100, options=choices, bindings=links, journal=journal,
            events=EVENTS, providers=PROVIDERS, provider=provider, bot_key=bot_key, bots=BOT_NAMES,
            write_targets=_write_targets(),
            purposes=PURPOSES, modes=MODES, levels=ALLOWED_LEVELS, stale_before=utcnow() - timedelta(minutes=15),
        )
    response.headers.update(PRIVATE)
    return response


def _actor(request: Request, db, csrf: str) -> str:
    user = require_operator(request, db)
    verify_csrf(request, csrf)
    if not lead_intake_configured():
        raise HTTPException(503, "Постоянное хранилище недоступно")
    return user.id


def _resource(db, resource_id: str) -> CloudResource:
    row = db.get(CloudResource, resource_id)
    if row is None:
        raise HTTPException(404, "Ресурс не найден")
    return row


def _redirect(bot: str = "", anchor: str = "") -> RedirectResponse:
    url = f"/admin/fleet/{bot}/passport/cloud" if bot in BOT_NAMES else HUB
    return RedirectResponse(f"{url}#resource-{anchor}" if anchor else url, status_code=303, headers=PRIVATE)


def _record(db, resource_id: str, actor_id: str, action: str):
    db.add(CloudResourceAudit(resource_id=resource_id, actor_id=actor_id, action=action))


def _changed(db, row, expected: int, **values):
    updated = db.execute(update(CloudResource).where(
        CloudResource.id == row.id, CloudResource.revision == expected,
    ).values(revision=expected + 1, **values))
    if updated.rowcount != 1:
        raise HTTPException(409, "Ресурс изменился в другой вкладке. Обновите страницу.")


def _commit(db):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Такая привязка или ресурс уже существуют.") from None


@router.post("/integrations/resources")
def add_cloud_resource(
    request: Request, csrf_token: str = Form(..., max_length=200), provider: str = Form(..., max_length=15),
    label: str = Form(..., max_length=80), purpose: str = Form(..., max_length=16),
    mode: str = Form(..., max_length=16), project_id: str = Form("", max_length=100),
    environment_id: str = Form("", max_length=100), service_id: str = Form("", max_length=100),
    region: str = Form("", max_length=100), account_id: str = Form("", max_length=100),
    cluster: str = Form("", max_length=100), subscription_id: str = Form("", max_length=100),
    resource_group: str = Form("", max_length=100), workspace_id: str = Form("", max_length=100),
):
    with session_factory()() as db:
        actor = _actor(request, db, csrf_token)
        try:
            label, purpose, mode = validate_settings(label, purpose, mode)
            target = validate_target(provider, {
                "project_id": project_id, "environment_id": environment_id, "service_id": service_id,
                "region": region, "account_id": account_id, "cluster": cluster, "subscription_id": subscription_id,
                "resource_group": resource_group, "workspace_id": workspace_id,
            })
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        row = CloudResource(provider=provider, label=label, purpose=purpose, mode=mode,
                            target_json=json.dumps(target), target_digest=target_signature(provider, target))
        db.add(row)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "Ресурс с такими идентификаторами уже в реестре.") from None
        identifier = row.id
        _record(db, identifier, actor, "created")
        _commit(db)
    return _redirect(anchor=identifier)


@router.post("/integrations/resources/{resource_id}/settings")
def edit_cloud_resource(
    request: Request, resource_id: str, csrf_token: str = Form(..., max_length=200),
    revision: int = Form(..., ge=1, lt=2**31), label: str = Form(..., max_length=80),
    purpose: str = Form(..., max_length=16), mode: str = Form(..., max_length=16),
    enabled: bool = Form(False),
):
    with session_factory()() as db:
        actor = _actor(request, db, csrf_token)
        row = _resource(db, resource_id)
        try:
            label, purpose, mode = validate_settings(label, purpose, mode)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        _changed(db, row, revision, label=label, purpose=purpose, mode=mode, enabled=enabled)
        _record(db, row.id, actor, "updated")
        _commit(db)
    return _redirect(anchor=resource_id)


@router.post("/integrations/resources/link")
def cloud_link(
    request: Request, csrf_token: str = Form(..., max_length=200), resource_id: str = Form(..., max_length=36),
    bot_key: str = Form(..., max_length=40), bind: bool = Form(...), from_bot: bool = Form(False),
):
    with session_factory()() as db:
        actor = _actor(request, db, csrf_token)
        if bot_key not in BOT_NAMES:
            raise HTTPException(404, "Управление доступно только для своих ботов")
        row = _resource(db, resource_id)
        current = db.get(CloudBotLink, (row.id, bot_key))
        if bind and not row.enabled:
            raise HTTPException(409, "Сначала включите ресурс в реестре")
        if (bind and current is None) or (not bind and current is not None):
            # Coordinate with pause/check/form updates in every DB backend.
            _changed(db, row, row.revision)
            if bind:
                db.add(CloudBotLink(resource_id=row.id, bot_key=bot_key))
            else:
                db.delete(current)
            _record(db, row.id, actor, "bound" if bind else "unbound")
            _commit(db)
    return _redirect(bot=bot_key if from_bot else "", anchor=resource_id if bind or not from_bot else "")


@router.post("/integrations/resources/{resource_id}/check")
def check_cloud_resource(
    request: Request, resource_id: str, csrf_token: str = Form(..., max_length=200),
    revision: int = Form(..., ge=1, lt=2**31), bot_key: str = Form("", max_length=40),
):
    with session_factory()() as db:
        actor = _actor(request, db, csrf_token)
        row = _resource(db, resource_id)
        if row.provider != "railway" or not row.enabled:
            raise HTTPException(409, "Облачная проверка доступна только для включённого Railway")
        if row.revision != revision:
            raise HTTPException(409, "Ресурс изменился. Обновите страницу.")
        if bot_key and db.get(CloudBotLink, (row.id, bot_key)) is None:
            raise HTTPException(404, "Ресурс не привязан к этому боту")
        try:
            token = authorized_connection(db, actor)
        except HTTPException as exc:
            raise HTTPException(exc.status_code, "Подключите Railway OAuth в Bot Lab и повторите проверку.") from None
        target = row.target
    try:
        data = inspect_binding(token, target["project_id"], target["service_id"], target["environment_id"])
    except RailwayInspectError:
        data = None
    with session_factory()() as db:
        row = _resource(db, resource_id)
        checked = utcnow()
        changes = {
            "snapshot_json": json.dumps(railway_summary(data), ensure_ascii=False) if data is not None else None,
            "checked_at": checked,
        }
        _changed(db, row, revision, **changes)
        _record(db, row.id, actor, "checked" if data is not None else "unavailable")
        _commit(db)
    return _redirect(bot=bot_key, anchor=resource_id)


@router.post("/integrations/resources/{resource_id}/prepare")
def prepare_railway_change(
    request: Request, resource_id: str, csrf_token: str = Form(..., max_length=200),
    revision: int = Form(..., ge=1, lt=2**31), level: str = Form(..., max_length=10),
    bot_key: str = Form("", max_length=40),
):
    with session_factory()() as db:
        actor = _actor(request, db, csrf_token)
        row = _resource(db, resource_id)
        if not row.enabled or row.provider != "railway" or row.mode != "prepare":
            raise HTTPException(409, "Включите режим планирования для этого ресурса.")
        if bot_key and db.get(CloudBotLink, (row.id, bot_key)) is None:
            raise HTTPException(404, "Ресурс не привязан к этому боту")
        if row.write_state in {"sending", "unknown"}:
            raise HTTPException(409, "Сверьте состояние предыдущей операции в Railway.")
        if level not in ALLOWED_LEVELS:
            raise HTTPException(422, "Недопустимый уровень журналирования")
        _changed(db, row, revision, planned_level=level)
        _record(db, row.id, actor, "planned")
        _commit(db)
    return _redirect(bot=bot_key, anchor=resource_id)


@router.post("/integrations/resources/{resource_id}/submit")
def submit_railway_change(
    request: Request, resource_id: str, csrf_token: str = Form(..., max_length=200),
    revision: int = Form(..., ge=1, lt=2**31), confirm: str = Form(..., max_length=24),
    bot_key: str = Form("", max_length=40),
):
    with session_factory()() as db:
        actor = _actor(request, db, csrf_token)
        row = _resource(db, resource_id)
        if (row.id not in _write_targets() or row.provider != "railway" or row.mode != "prepare"
                or not row.enabled):
            raise HTTPException(403, "Запись в Railway не разрешена для этого ресурса")
        if confirm != "ПОДТВЕРЖДАЮ":
            raise HTTPException(422, "Введите ПОДТВЕРЖДАЮ для отправки изменения.")
        if bot_key and db.get(CloudBotLink, (row.id, bot_key)) is None:
            raise HTTPException(404, "Ресурс не привязан к этому боту")
        level = row.planned_level
        if row.write_state in {"sending", "unknown"} or level not in ALLOWED_LEVELS:
            raise HTTPException(409, "Нет готового черновика или результат предыдущей записи неизвестен.")
        if not row.snapshot or not row.checked_at or utcnow() - row.checked_at > timedelta(minutes=15):
            raise HTTPException(409, "Сначала прочитайте актуальное состояние Railway.")
        token = authorized_connection(db, actor)
        target = row.target
        _changed(db, row, revision, write_state="sending", sent_level=level, planned_level=None)
        _record(db, row.id, actor, "sending")
        _commit(db)

    # Never retry: a timeout can happen after Railway has accepted the write.
    outcome = "unknown"
    try:
        inspect_binding(token, target["project_id"], target["service_id"], target["environment_id"])
        stage_log_level(token, target, level)
        outcome = "accepted"
    except RailwayInspectError:
        pass

    with session_factory()() as db:
        result = db.execute(update(CloudResource).where(
            CloudResource.id == resource_id, CloudResource.write_state == "sending",
        ).values(write_state=outcome, revision=CloudResource.revision + 1))
        if result.rowcount == 1:
            _record(db, resource_id, actor, outcome)
            _commit(db)
    return _redirect(bot=bot_key, anchor=resource_id)
