"""Support customer-owned Telegram deployments without transferring credentials."""
from __future__ import annotations

import json
from datetime import timedelta
from uuid import UUID

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from api.railway_resources import authorized_connection
from automation.cloud_railway_write import stage_log_level
from automation.railway_inspection import RailwayInspectError, inspect_binding
from portal.bot_finance import finance_operator_ids
from portal.bot_lab_runtime_signal import signal_info
from portal.client_cloud_access import (
    ClientCloudEvent,
    ClientCloudGrant,
    all_grants,
    binding_digest,
    binding_target,
    connection_for,
    connection_ready,
    eligible_for_team,
    event,
    oauth_matches,
    support_team_ids,
    telegram_manifest,
)
from portal.cloud_hub import ALLOWED_LEVELS, railway_summary
from portal.db import lead_intake_configured, session_factory
from portal.models import (
    CloudDeployment,
    CloudRailwayBinding,
    CloudRuntimeSignal,
    utcnow,
)
from portal.routes import current_customer, form_page
from portal.security import secure_request, verify_csrf
from portal.support_admin import require_operator
from routers.cloud_hub import PRIVATE

router = APIRouter(include_in_schema=False)
OWNER = "/bots/lab/cloud-access"
TEAM = "/admin/integrations/clients"
LABELS = {
    "granted": "Владелец выдал доступ", "revoked": "Владелец отозвал доступ",
    "checked": "Команда прочитала состояние", "check_failed": "Не удалось прочитать состояние",
    "proposed": "Команда подготовила изменение", "declined": "Владелец отклонил изменение",
    "sending": "Владелец подтвердил отправку", "accepted": "Railway принял значение без запуска деплоя",
    "unknown": "Результат записи не подтверждён", "cancelled": "Запись не запускалась: проверка не прошла",
    "reconciled": "Владелец сверил результат в Railway",
}
RUNTIMES = {
    "disabled": "Сигнал приложения не настроен", "waiting": "Ожидается первый сигнал",
    "ready": "Получен сигнал готовности", "degraded": "Приложение сообщает о сбое",
    "stale": "Сигнал приложения устарел",
}


def _owner(request, db):
    secure_request(request)
    user = current_customer(request, db)
    if user is None:
        raise HTTPException(401, "Войдите в кабинет")
    if user.role != "owner":
        raise HTTPException(403, "Решение принимает владелец плана")
    return user


def _team(request, db):
    user = require_operator(request, db)
    if user.id.lower() not in support_team_ids():
        raise HTTPException(403, "Нет роли обслуживания клиентских ботов")
    return user


def _form_auth(request, db, token, *, actor):
    user = actor(request, db)
    verify_csrf(request, token)
    if not lead_intake_configured():
        raise HTTPException(503, "Постоянное хранилище недоступно")
    return user.id


def _local_redirect(path: str):
    return RedirectResponse(path, status_code=303, headers=PRIVATE)


def _entry(db, target, *, locked=False, owner_id="", active=True):
    now = utcnow()
    q = eligible_for_team(now) if active else all_grants()
    q = q.where(ClientCloudGrant.id == str(target))
    if owner_id:
        q = q.where(CloudRailwayBinding.customer_id == owner_id)
    row = db.execute(q.with_for_update(of=ClientCloudGrant) if locked else q).one_or_none()
    if not row or (active and (row[0].target_digest != binding_digest(row[1]) or not telegram_manifest(row[2]))):
        raise HTTPException(404, "Доступ к этому ресурсу не найден")
    return row


def _set(db, grant, revision, **kwargs):
    row = db.execute(update(ClientCloudGrant).where(
        ClientCloudGrant.id == grant.id, ClientCloudGrant.revision == revision,
    ).values(revision=revision + 1, **kwargs))
    if row.rowcount != 1:
        raise HTTPException(409, "Состояние изменилось. Обновите страницу.")


def _render(request, user, **kwargs):
    response = form_page(request, "client_cloud_access.html", user=user, labels=LABELS, runtimes=RUNTIMES,
                         levels=ALLOWED_LEVELS, finance_enabled=user.id.lower() in finance_operator_ids(), **kwargs)
    response.headers.update(PRIVATE)
    return response


@router.get(OWNER, response_class=HTMLResponse)
def owner_cloud_access(request: Request):
    secure_request(request)
    with session_factory()() as db:
        if current_customer(request, db) is None:
            return _local_redirect("/account/login?next=" + OWNER)
        user = _owner(request, db)
        now = utcnow()
        connection = connection_for(user.id, db)
        bound = db.execute(select(CloudRailwayBinding, CloudDeployment).join(
            CloudDeployment, (CloudDeployment.id == CloudRailwayBinding.deployment_id)
            & (CloudDeployment.customer_id == CloudRailwayBinding.customer_id),
        ).where(CloudRailwayBinding.customer_id == user.id)
            .order_by(CloudRailwayBinding.created_at.desc()).limit(50)).all()
        cards = []
        for binding, plan in bound:
            if not telegram_manifest(plan):
                continue
            grant = db.scalar(select(ClientCloudGrant).where(
                ClientCloudGrant.binding_id == binding.id,
                ClientCloudGrant.active_binding == binding.id,
            ))
            history = db.execute(select(ClientCloudEvent, ClientCloudGrant).join(ClientCloudGrant).where(
                ClientCloudGrant.binding_id == binding.id,
            ).order_by(ClientCloudEvent.occurred_at.desc(), ClientCloudEvent.id.desc()).limit(8)).all()
            active = bool(grant and grant.expires_at > now and oauth_matches(grant, connection)
                          and grant.target_digest == binding_digest(binding))
            unresolved = list(db.scalars(select(ClientCloudGrant).where(
                ClientCloudGrant.binding_id == binding.id, ClientCloudGrant.change_state.in_(["sending", "unknown"]),
            )))
            cards.append({"binding": binding, "plan": plan, "grant": grant, "active": active,
                          "events": [row[0] for row in history], "unresolved": [
                              attempt for attempt in unresolved if attempt.change_state == "unknown"
                              or attempt.sent_at and now - attempt.sent_at > timedelta(minutes=5)
                          ]})
        return _render(request, user, owner_view=True, cards=cards, now=now,
                       connector_ready=connection_ready(connection, now), team_configured=bool(support_team_ids()))


@router.post(OWNER + "/grant/{binding_id}")
def grant_support(
    request: Request, binding_id: UUID, csrf_token: str = Form(..., max_length=200),
    days: int = Form(...), consent: bool = Form(False), proposals: bool = Form(False),
):
    with session_factory()() as db:
        actor = _form_auth(request, db, csrf_token, actor=_owner)
        if not consent or days not in {7, 30}:
            raise HTTPException(422, "Подтвердите наблюдение и выберите срок 7 или 30 дней")
        if not support_team_ids():
            raise HTTPException(409, "Команда обслуживания ещё не настроена")
        binding = db.scalar(select(CloudRailwayBinding).where(
            CloudRailwayBinding.id == str(binding_id), CloudRailwayBinding.customer_id == actor,
        ).with_for_update())
        plan = db.get(CloudDeployment, binding.deployment_id) if binding else None
        if not binding or not plan or plan.customer_id != actor or not telegram_manifest(plan):
            raise HTTPException(404, "Подтверждённый Railway-сервис вашего Telegram-плана не найден")
        now = utcnow()
        conn = connection_for(actor, db)
        if not connection_ready(conn, now):
            raise HTTPException(409, "Подключите или обновите Railway OAuth в Bot Lab")
        old = db.scalar(select(ClientCloudGrant).where(ClientCloudGrant.active_binding == binding.id))
        if old:
            if old.expires_at > now and oauth_matches(old, conn):
                raise HTTPException(409, "Доступ уже выдан. Чтобы изменить срок или режим, сначала отзовите.")
            _set(db, old, old.revision, active_binding=None, revoked_at=now)
            event(db, old.id, actor, "revoked")
        grant = ClientCloudGrant(binding_id=binding.id, active_binding=binding.id, connection_id=conn.id,
                                 connection_subject=conn.remote_subject, target_digest=binding_digest(binding),
                                 granted_at=now, expires_at=now + timedelta(days=days), proposals_allowed=proposals)
        db.add(grant)
        try:
            db.flush()
            event(db, grant.id, actor, "granted")
            db.commit()
        except IntegrityError:
            raise HTTPException(409, "Доступ изменился в другой вкладке. Обновите страницу.") from None
    return _local_redirect(OWNER)


@router.post(OWNER + "/revoke/{grant_id}")
def revoke_support(request: Request, grant_id: UUID, csrf_token: str = Form(..., max_length=200)):
    with session_factory()() as db:
        actor = _form_auth(request, db, csrf_token, actor=_owner)
        grant, *_ = _entry(db, grant_id, owner_id=actor, active=False, locked=True)
        if grant.active_binding:
            _set(db, grant, grant.revision, active_binding=None, revoked_at=utcnow(),
                 snapshot_json=None, last_success_at=None)
            event(db, grant.id, actor, "revoked")
            db.commit()
    return _local_redirect(OWNER)


@router.get(TEAM, response_class=HTMLResponse)
def managed_clients(request: Request):
    secure_request(request)
    with session_factory()() as db:
        if current_customer(request, db) is None:
            return _local_redirect("/account/login?next=" + TEAM)
        operator = _team(request, db)
        candidates = db.execute(eligible_for_team(utcnow()).order_by(
            ClientCloudGrant.granted_at.desc(), ClientCloudGrant.id,
        ).limit(150)).all()
        cards = [(g, b, p) for g, b, p, _ in candidates
                 if g.target_digest == binding_digest(b) and telegram_manifest(p)]
        return _render(request, operator, owner_view=False, cards=cards)


@router.get(TEAM + "/{grant_id}", response_class=HTMLResponse)
def managed_client_detail(request: Request, grant_id: UUID):
    with session_factory()() as db:
        operator = _team(request, db)
        grant, binding, plan, customer = _entry(db, grant_id)
        now = utcnow()
        events = list(db.scalars(select(ClientCloudEvent).where(ClientCloudEvent.grant_id == grant.id)
                                 .order_by(ClientCloudEvent.occurred_at.desc()).limit(20)))
        conn = connection_for(customer.id, db)
        return _render(request, operator, owner_view=False, grant=grant, binding=binding, plan=plan,
                       now=now, events=events, snapshot=json.loads(grant.snapshot_json or "{}"),
                       stale=grant.last_success_at is None or now - grant.last_success_at > timedelta(minutes=15),
                       connector_ready=connection_ready(conn, now),
                       signal=signal_info(db.get(CloudRuntimeSignal, binding.id), now))


@router.post(TEAM + "/{grant_id}/check")
def read_client_railway(
    request: Request, grant_id: UUID, csrf_token: str = Form(..., max_length=200),
    revision: int = Form(..., ge=1, lt=2**31),
):
    with session_factory()() as db:
        operator = _form_auth(request, db, csrf_token, actor=_team)
        grant, binding, _, customer = _entry(db, grant_id, locked=True)
        now = utcnow()
        if grant.last_check_at and now - grant.last_check_at < timedelta(seconds=30):
            raise HTTPException(429, "Следующая проверка доступна через 30 секунд")
        token = authorized_connection(db, customer.id)
        target = binding_target(binding)
        _set(db, grant, revision, last_check_at=now)
        db.commit()
    try:
        data = inspect_binding(token, target["project_id"], target["service_id"], target["environment_id"])
    except RailwayInspectError:
        data = None
    with session_factory()() as db:
        # Recheck consent after I/O before retaining or returning provider data.
        _team(request, db)
        grant, *_ = _entry(db, grant_id, locked=True)
        if grant.last_check_at != now:
            raise HTTPException(409, "Уже запущена более свежая проверка")
        values = {"check_ok": False} if data is None else {
            "check_ok": True, "last_success_at": utcnow(), "snapshot_json": json.dumps(railway_summary(data)),
        }
        _set(db, grant, grant.revision, **values)
        event(db, grant.id, operator, "check_failed" if data is None else "checked")
        db.commit()
    return _local_redirect(f"{TEAM}/{grant_id}")


def _pending_write(db, binding_id) -> bool:
    return db.scalar(select(ClientCloudGrant.id).where(
        ClientCloudGrant.binding_id == binding_id, ClientCloudGrant.change_state.in_(["sending", "unknown"]),
    ).limit(1)) is not None


@router.post(TEAM + "/{grant_id}/propose")
def propose_client_level(
    request: Request, grant_id: UUID, csrf_token: str = Form(..., max_length=200),
    revision: int = Form(..., ge=1, lt=2**31), level: str = Form(..., max_length=10),
):
    with session_factory()() as db:
        actor = _form_auth(request, db, csrf_token, actor=_team)
        grant, binding, *_ = _entry(db, grant_id, locked=True)
        if not grant.proposals_allowed or _pending_write(db, binding.id):
            raise HTTPException(409, "Предложения не разрешены или нужна сверка предыдущей записи")
        if level not in ALLOWED_LEVELS:
            raise HTTPException(422, "Недопустимый уровень")
        _set(db, grant, revision, proposed_level=level, change_state="proposed")
        event(db, grant.id, actor, "proposed")
        db.commit()
    return _local_redirect(f"{TEAM}/{grant_id}")


@router.post(OWNER + "/decision/{grant_id}")
def owner_level_decision(
    request: Request, grant_id: UUID, csrf_token: str = Form(..., max_length=200),
    revision: int = Form(..., ge=1, lt=2**31), decision: str = Form(..., max_length=12),
    confirm: str = Form("", max_length=24),
):
    with session_factory()() as db:
        actor = _form_auth(request, db, csrf_token, actor=_owner)
        grant, binding, _, customer = _entry(db, grant_id, owner_id=actor, locked=True)
        if not grant.proposals_allowed or grant.change_state != "proposed":
            raise HTTPException(409, "Нет предложения, которое можно подтвердить")
        if decision == "decline":
            _set(db, grant, revision, change_state="declined")
            event(db, grant.id, actor, "declined")
            db.commit()
            return _local_redirect(OWNER)
        if decision != "apply" or confirm != "ПОДТВЕРЖДАЮ":
            raise HTTPException(422, "Введите ПОДТВЕРЖДАЮ для отправки в Railway")
        level = grant.proposed_level
        if level not in ALLOWED_LEVELS or _pending_write(db, binding.id):
            raise HTTPException(409, "Запись не разрешена или требует сверки")
        token = authorized_connection(db, customer.id)
        target = binding_target(binding)
        _set(db, grant, revision, change_state="sending", sent_at=utcnow())
        event(db, grant.id, actor, "sending")
        db.commit()
    outcome = "cancelled"
    try:
        inspect_binding(token, target["project_id"], target["service_id"], target["environment_id"])
        # Recheck direct owner authorization and scope after provider inspection.
        with session_factory()() as db:
            _owner(request, db)
            current, *_ = _entry(db, grant_id, owner_id=actor)
            if current.change_state != "sending" or current.revision != revision + 1:
                raise HTTPException(409, "Доступ изменился")
        outcome = "unknown"
        stage_log_level(token, target, level)
        outcome = "accepted"
    except (RailwayInspectError, HTTPException):
        pass
    with session_factory()() as db:
        result = db.execute(update(ClientCloudGrant).where(
            ClientCloudGrant.id == str(grant_id), ClientCloudGrant.change_state == "sending",
        ).values(change_state=outcome, revision=ClientCloudGrant.revision + 1))
        if result.rowcount == 1:
            event(db, str(grant_id), actor, outcome)
            db.commit()
    return _local_redirect(OWNER)


@router.post(OWNER + "/reconcile/{grant_id}")
def reconcile_level(
    request: Request, grant_id: UUID, csrf_token: str = Form(..., max_length=200),
    revision: int = Form(..., ge=1, lt=2**31), verified: bool = Form(False),
):
    with session_factory()() as db:
        actor = _form_auth(request, db, csrf_token, actor=_owner)
        grant, *_ = _entry(db, grant_id, owner_id=actor, active=False, locked=True)
        if not verified or (grant.change_state != "unknown" and not (
            grant.change_state == "sending" and grant.sent_at and utcnow() - grant.sent_at > timedelta(minutes=5)
        )):
            raise HTTPException(409, "Подтвердите ручную сверку после завершения запроса")
        _set(db, grant, revision, change_state="reconciled")
        event(db, grant.id, actor, "reconciled")
        db.commit()
    return _local_redirect(OWNER)
