"""Role center and closed signup scoped to new accounts only."""
from __future__ import annotations

import re
import secrets
from datetime import timedelta
from typing import Annotated
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError

from portal import invite_mail
from portal.bot_finance import finance_operator_ids
from portal.db import lead_intake_configured, session_factory
from portal.models import (
    Customer,
    CustomerSettings,
    Organization,
    RegistrationEvent,
    Subscription,
    utcnow,
)
from portal.nexus import is_nexus_owner
from portal.platform_roles import (
    EDITABLE,
    ROLE_INFO,
    PlatformRole,
    PlatformRoleEvent,
    RegistrationInvite,
    config_ids,
    role_ids,
)
from portal.rbac import (
    OPERATIONS,
    PROFILES,
    SCOPES,
    DelegatedGrant,
    grants_for,
    valid_grant,
)
from portal.routes import _USERNAME, create_login, current_customer, form_page
from portal.security import hash_password, secure_request, token_hash, verify_csrf
from portal.support_admin import require_operator

router = APIRouter(include_in_schema=False)
CENTER = "/admin/roles"
INVITE = "/account/invite"
ORIGIN = "https://omnifactory.up.railway.app"
CODE = re.compile(r"[A-Za-z0-9_-]{43}", re.ASCII)
INVITE_EMAIL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+%-]{0,63}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", re.ASCII)
HEADERS = {
    "Cache-Control": "private, no-store", "X-Robots-Tag": "noindex, nofollow",
    "Referrer-Policy": "no-referrer", "Vary": "Cookie",
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
                               "form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
}


def _read_admin(request, db):
    user = require_operator(request, db)
    if user.id.lower() not in config_ids("role_admin"):
        raise HTTPException(403, "Роли меняет только администратор ролей")
    return user


def _changes(request, db, csrf_token):
    user = _read_admin(request, db)
    verify_csrf(request, csrf_token)
    if not lead_intake_configured():
        raise HTTPException(503, "Постоянная база недоступна")
    return user


def _commit(db):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Эта запись уже существует или изменилась в другой вкладке") from None


def _event(db, actor, subject, action, role=""):
    db.add(PlatformRoleEvent(actor_id=actor, subject=subject, action=action, role=role))


def _render(request, name, **kwargs):
    response = form_page(request, name, **kwargs)
    response.headers.update(HEADERS)
    return response


def _center_page(request, user, db, **result):
    writable = user.id.lower() in config_ids("role_admin")
    roles = {key: role_ids(key) for key in ROLE_INFO}
    assignments, invites, events, delegated, accounts = [], [], [], [], []
    if writable:
        ids = set().union(*roles.values())
        if ids:
            assignments = [(customer, [
                (key, key not in EDITABLE or customer.id.lower() in config_ids(key))
                for key in ROLE_INFO if customer.id.lower() in roles[key]
            ]) for customer in db.scalars(select(Customer).where(Customer.id.in_(ids)).order_by(Customer.username))]
        delegated = db.execute(select(DelegatedGrant, Customer.username).join(
            Customer, Customer.id == DelegatedGrant.user_id).order_by(Customer.username, DelegatedGrant.role,
            DelegatedGrant.product)).all()
        accounts = db.scalars(select(Customer.username).where(Customer.is_active.is_(True))
                              .order_by(Customer.username).limit(200)).all()
        invites = list(db.scalars(select(RegistrationInvite).order_by(RegistrationInvite.issued_at.desc()).limit(30)))
        events = list(db.scalars(select(PlatformRoleEvent).order_by(PlatformRoleEvent.occurred_at.desc()).limit(30)))
    own_delegated = grants_for(user.id)
    audit_read = any(role in {"auditor", "director"} and scope == "all" and valid_grant(role, scope, ops)
                     for role, scope, ops in own_delegated)
    if audit_read and not writable:
        events = list(db.scalars(select(PlatformRoleEvent).order_by(PlatformRoleEvent.occurred_at.desc()).limit(30)))
    actors = {person.id: person.username for person in db.scalars(
        select(Customer).where(Customer.id.in_({event.actor_id for event in events})),
    )} if events else {}
    return _render(request, "admin_platform_roles.html", user=user, writable=writable, roles=ROLE_INFO,
                   own=[key for key in roles if user.id.lower() in roles[key]], assignments=assignments,
                   invites=invites, events=events, actors=actors, now=utcnow(), editable=sorted(EDITABLE),
                   identity_admin=is_nexus_owner(user), mail_ready=invite_mail.ready(),
                   finance_enabled=user.id.lower() in finance_operator_ids(), profiles=PROFILES,
                   scopes=SCOPES, operations=OPERATIONS, delegated=delegated,
                   own_delegated=own_delegated, audit_read=audit_read, accounts=accounts, **result)


@router.get(CENTER, response_class=HTMLResponse)
def roles_center(request: Request):
    secure_request(request)
    with session_factory()() as db:
        if current_customer(request, db) is None:
            return RedirectResponse("/account/login?next=/admin/roles", status_code=303, headers=HEADERS)
        return _center_page(request, require_operator(request, db), db)


@router.post(CENTER + "/assignment")
def change_role(
    request: Request, csrf_token: str = Form(..., max_length=200), username: str = Form(..., max_length=32),
    role: str = Form(..., max_length=24), action: str = Form(..., max_length=8),
):
    with session_factory()() as db:
        actor = _changes(request, db, csrf_token)
        if role not in EDITABLE or action not in {"grant", "revoke"}:
            raise HTTPException(422, "Выберите доступную роль и действие")
        target = db.scalar(select(Customer).where(Customer.username == username.strip().lower()).with_for_update())
        if not target or not target.is_active:
            return _assignment_error(request, db, actor,
                "Аккаунт ещё не зарегистрирован или отключён. Сначала создайте приглашение и дождитесь регистрации.", 404)
        if role == "support" and target.id.lower() in config_ids("role_admin") and action == "revoke":
            raise HTTPException(409, "Нельзя снять базовый доступ у закреплённого администратора ролей")
        if action == "grant" and role == "support" and db.scalar(select(DelegatedGrant.user_id).where(
            DelegatedGrant.user_id == target.id, DelegatedGrant.role == "director")):
            return _assignment_error(request, db, actor,
                "Операционный директор работает только на просмотр. Сначала отзовите эту роль.", 409)
        stored = db.get(PlatformRole, (target.id, role))
        configured = target.id.lower() in config_ids(role)
        if action == "revoke" and configured:
            raise HTTPException(409, "Эта роль задана конфигурацией, а не через панель")
        if action == "grant" and stored is None and not configured:
            db.add(PlatformRole(user_id=target.id, role=role))
            _event(db, actor.id, target.username, "grant", role)
        elif action == "revoke" and stored is not None:
            db.delete(stored)
            _event(db, actor.id, target.username, "revoke", role)
        _commit(db)
    return RedirectResponse(CENTER, status_code=303, headers=HEADERS)


def _assignment_error(request, db, actor, message, status):
    # Preserve API status and show the correction in the actual admin page.
    response = _center_page(request, actor, db, assignment_error=message)
    response.status_code = status
    return response


@router.post(CENTER + "/delegated")
def delegated_assignment(
    request: Request, csrf_token: str = Form(..., max_length=200),
    username: str = Form(..., max_length=32), role: str = Form(..., max_length=24),
    product: str = Form(..., max_length=24), operations: Annotated[list[str] | None, Form()] = None,
    action: str = Form(..., max_length=8),
):
    with session_factory()() as db:
        actor = _changes(request, db, csrf_token)
        operations = operations or []
        if (role not in PROFILES or product not in SCOPES or action not in {"grant", "revoke"}
                or len(operations) > 5 or (action == "grant" and not valid_grant(role, product, operations))):
            return _assignment_error(request, db, actor, "Недопустимая роль, область или набор операций.", 422)
        target = db.scalar(select(Customer).where(Customer.username == username.strip().lower()).with_for_update())
        if not target or not target.is_active:
            return _assignment_error(request, db, actor,
                "Аккаунт ещё не зарегистрирован или отключён. Сначала создайте приглашение.", 404)
        if action == "grant" and role == "director":
            if target.id.lower() in role_ids("support") or target.id.lower() in config_ids("role_admin"):
                return _assignment_error(request, db, actor,
                    "У аккаунта уже есть широкие права. Сначала отзовите прежнюю роль оператора, иначе режим только просмотра невозможен.", 409)
            other = list(db.scalars(select(DelegatedGrant).where(DelegatedGrant.user_id == target.id)))
            if any(set(grant.operations.split(",")) - {"read"} for grant in other):
                return _assignment_error(request, db, actor,
                    "У аккаунта есть права изменения или выгрузки. Сначала отзовите эти назначения.", 409)
        if (action == "grant" and set(operations) - {"read"} and db.scalar(select(DelegatedGrant.user_id).where(
                DelegatedGrant.user_id == target.id, DelegatedGrant.role == "director"))):
            return _assignment_error(request, db, actor,
                    "Операционный директор назначен в режиме только чтения. Сначала отзовите эту роль.", 409)
        current = db.get(DelegatedGrant, (target.id, role, product))
        # Directed changes are independent of legacy roles and cannot elevate
        # a user to owner, role administrator or technical credential holder.
        audit_base = f"{role}:{dict(all='all', food_porn='food', numerologicsbot='num', web_factory='web', **{'gen-os': 'gen'})[product]}"
        audit_ops = {"read": "r", "create": "c", "edit": "e", "remove": "d", "export": "x"}
        if action == "grant":
            value = ",".join(sorted(set(operations)))
            audit_role = audit_base + ":" + "".join(audit_ops[op] for op in sorted(set(operations)))
            if current is None:
                db.add(DelegatedGrant(user_id=target.id, role=role, product=product, operations=value))
            elif current.operations != value:
                current.operations = value
            else:
                return RedirectResponse(CENTER + "#delegated", status_code=303, headers=HEADERS)
            _event(db, actor.id, target.username, "rbac_grant", audit_role)
        elif current is not None:
            audit_role = audit_base + ":" + "".join(audit_ops[op] for op in current.operations.split(",")
                                                      if op in audit_ops)
            db.delete(current)
            _event(db, actor.id, target.username, "rbac_revoke", audit_role)
        _commit(db)
    return RedirectResponse(CENTER + "#delegated", status_code=303, headers=HEADERS)


@router.post(CENTER + "/invites")
def create_invite(
    request: Request, csrf_token: str = Form(..., max_length=200), username: str = Form(..., max_length=32),
    email: str = Form(..., max_length=254), name: str = Form(..., max_length=120),
    organization: str = Form(..., max_length=160), send_email: bool = Form(False),
):
    with session_factory()() as db:
        user = _changes(request, db, csrf_token)
        login, email, name, company = username.strip().lower(), email.strip().lower(), name.strip(), organization.strip()
        if not _USERNAME.fullmatch(login) or not INVITE_EMAIL.fullmatch(email) or min(len(name), len(company)) < 2:
            return _assignment_error(request, db, user, "Проверьте логин, email, имя и компанию.", 422)
        if db.scalar(select(Customer.id).where(or_(Customer.email == email, Customer.username == login))):
            return _assignment_error(request, db, user, "Такой логин или email уже принадлежит существующему аккаунту. Назначьте роль существующему пользователю.", 409)
        now = utcnow()
        db.execute(update(RegistrationInvite).where(
            or_(RegistrationInvite.pending_login == login, RegistrationInvite.pending_email == email),
            RegistrationInvite.expires_at <= now,
        ).values(pending_login=None, pending_email=None))
        code = secrets.token_urlsafe(32)
        db.add(RegistrationInvite(username=login, email=email, name=name, organization=company, issued_at=now,
                                  expires_at=now + timedelta(hours=24), token_hash=token_hash(code),
                                  pending_login=login, pending_email=email))
        _event(db, user.id, login, "invite")
        _commit(db)
        identifier = user.id
    # Fragment is not sent in URLs to the proxy or access logs.
    link = ORIGIN + INVITE + "#" + code
    sent = send_email and invite_mail.send_invite(email, login, link)
    mailto = "mailto:" + email + "?" + urlencode({
        "subject": "Приглашение в OmniFactory",
        "body": f"Ваш логин: {login}. Задайте пароль по одноразовой ссылке (24 часа):\n{link}",
    })
    with session_factory()() as db:
        user = _read_admin(request, db)
        if identifier != user.id:
            raise HTTPException(403, "Сеанс изменился")
        if sent:
            _event(db, identifier, login, "mail")
            _commit(db)
        status = ("Почтовый сервер принял приглашение."
                  if sent else "Письмо не отправлено. Откройте черновик или передайте ссылку.")
        return _center_page(request, user, db, invite_link=link, invite_mailto=mailto, invite_status=status)


@router.post(CENTER + "/invites/{invite_id}/revoke")
def revoke_invite(request: Request, invite_id: UUID, csrf_token: str = Form(..., max_length=200)):
    with session_factory()() as db:
        actor = _changes(request, db, csrf_token)
        row = db.get(RegistrationInvite, str(invite_id), with_for_update=True)
        if not row:
            raise HTTPException(404, "Приглашение не найдено")
        now = utcnow()
        result = db.execute(update(RegistrationInvite).where(
            RegistrationInvite.id == row.id, RegistrationInvite.used_at.is_(None), RegistrationInvite.revoked_at.is_(None),
        ).values(revoked_at=now, pending_login=None, pending_email=None))
        if result.rowcount == 1:
            _event(db, actor.id, row.username, "cancel")
            _commit(db)
    return RedirectResponse(CENTER, status_code=303, headers=HEADERS)


def _candidate(db, code):
    if not CODE.fullmatch(code):
        return None
    return db.scalar(select(RegistrationInvite).where(
        RegistrationInvite.token_hash == token_hash(code), RegistrationInvite.expires_at > utcnow(),
        RegistrationInvite.used_at.is_(None), RegistrationInvite.revoked_at.is_(None),
    ))


@router.get(INVITE, response_class=HTMLResponse)
def open_invitation(request: Request):
    secure_request(request)
    return _render(request, "private_signup.html", step="open")


@router.post(INVITE + "/open", response_class=HTMLResponse)
def verify_invitation(request: Request, csrf_token: str = Form(..., max_length=200),
                      code: str = Form(..., max_length=43)):
    secure_request(request)
    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        invite = _candidate(db, code)
        if not invite:
            return _render(request, "private_signup.html", step="unavailable")
        return _render(request, "private_signup.html", step="password", invite_login=invite.username, code=code)


@router.post(INVITE + "/accept")
def accept_invitation(
    request: Request, csrf_token: str = Form(..., max_length=200), code: str = Form(..., max_length=43),
    password: str = Form(..., max_length=128), password_repeat: str = Form(..., max_length=128),
):
    secure_request(request)
    verify_csrf(request, csrf_token)
    if not lead_intake_configured():
        raise HTTPException(503, "Постоянная база недоступна")
    with session_factory()() as db:
        invite = _candidate(db, code)
        if not invite:
            return _render(request, "private_signup.html", step="unavailable")
        if not 12 <= len(password) <= 128 or password != password_repeat:
            return _render(request, "private_signup.html", step="password", invite_login=invite.username,
                           code=code, error="Введите 12–128 символов и повторите тот же пароль.")
        if db.scalar(select(Customer.id).where(or_(
            Customer.email == invite.email, Customer.username == invite.username,
        ))):
            return _render(request, "private_signup.html", step="unavailable")
        now = utcnow()
        taken = db.execute(update(RegistrationInvite).where(
            RegistrationInvite.id == invite.id, RegistrationInvite.expires_at > now,
            RegistrationInvite.used_at.is_(None), RegistrationInvite.revoked_at.is_(None),
        ).values(used_at=now, pending_login=None, pending_email=None))
        if taken.rowcount != 1:
            return _render(request, "private_signup.html", step="unavailable")
        company = Organization(name=invite.organization)
        db.add(company)
        db.flush()
        user = Customer(org_id=company.id, username=invite.username, email=invite.email, display_name=invite.name,
                        role="owner", email_verified=False, password_hash=hash_password(password))
        try:
            db.add(user)
            db.flush()
            db.add(CustomerSettings(customer_id=user.id, language="ru"))
            db.add(Subscription(org_id=company.id, plan_code="free", status="active", price_minor=0, currency="UAH"))
            db.add(RegistrationEvent(customer_id=user.id, org_id=company.id, source="invitation"))
            _event(db, user.id, invite.username, "accepted")
            db.commit()
        except IntegrityError:
            db.rollback()
            return _render(request, "private_signup.html", step="unavailable")
        response = create_login(request, db, user)
        response.headers.update(HEADERS)
        return response
