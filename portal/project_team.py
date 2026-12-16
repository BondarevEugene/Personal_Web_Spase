"""Operator-owned project contact cards with explicit client disclosure."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    case,
    func,
    select,
)
from sqlalchemy.orm import Mapped, mapped_column

from portal.db import Base, session_factory
from portal.models import utcnow, uuid
from portal.security import verify_csrf
from portal.support_admin import require_operator

router = APIRouter()
MAX_MEMBERS = 50
_EMAIL = re.compile(r"[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+\Z")
_PHONE = re.compile(r"\+?[0-9 ()-]+\Z")
_HANDLE = re.compile(r"@?[a-zA-Z][a-zA-Z0-9_]{4,31}\Z")


class ProjectTeamMember(Base):
    __tablename__ = "portal_project_team_members"
    __table_args__ = (
        CheckConstraint(
            "NOT share_contacts OR (share_profile AND shared_by_id IS NOT NULL AND shared_at IS NOT NULL)",
            name="ck_project_team_shared_contacts",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("portal_client_projects.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    role: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str] = mapped_column(String(254), nullable=False, default="")
    phone: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    telegram: Mapped[str] = mapped_column(String(33), nullable=False, default="")
    share_profile: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    share_contacts: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    shared_by_id: Mapped[str | None] = mapped_column(ForeignKey("portal_customers.id"))
    shared_at: Mapped[datetime | None] = mapped_column(DateTime())
    updated_at: Mapped[datetime] = mapped_column(DateTime(), nullable=False, default=utcnow)


@dataclass(frozen=True)
class PublicTeamMember:
    full_name: str
    role: str
    email: str | None
    phone: str | None
    telegram: str | None


def operator_team_context(db, project_id):
    members = db.scalars(select(ProjectTeamMember).where(
        ProjectTeamMember.project_id == project_id,
    ).order_by(ProjectTeamMember.full_name, ProjectTeamMember.id).limit(MAX_MEMBERS)).all()
    return {"operator_team": members, "team_max": MAX_MEMBERS}


def client_team_context(db, project_id):
    m = ProjectTeamMember
    rows = db.execute(select(
        m.full_name, m.role,
        case((m.share_contacts.is_(True), m.email)),
        case((m.share_contacts.is_(True), m.phone)),
        case((m.share_contacts.is_(True), m.telegram)),
    ).where(m.project_id == project_id, m.share_profile.is_(True))
        .order_by(m.full_name, m.id).limit(MAX_MEMBERS)).all()
    return {"client_team": [PublicTeamMember(*row) for row in rows]}


def _member(db, project_id, member_id):
    from portal.client_projects import project_key

    member = db.get(ProjectTeamMember, project_key(member_id))
    if member is None or member.project_id != project_id:
        raise HTTPException(404, "Участник не найден")
    return member


def _check_current(member, expected_update):
    if member.updated_at.isoformat() != expected_update:
        raise HTTPException(409, "Карточка уже изменилась. Обновите страницу.")


def _clean(full_name, role, email, phone, telegram):
    full_name, role, email, phone, telegram = (v.strip() for v in (full_name, role, email, phone, telegram))
    if not 2 <= len(full_name) <= 120 or not 2 <= len(role) <= 120:
        raise HTTPException(422, "Укажите имя и роль (от 2 до 120 символов)")
    if any(ord(c) < 32 or ord(c) == 127 for value in (full_name, role, email, phone, telegram) for c in value):
        raise HTTPException(422, "Поля не должны содержать управляющих символов")
    if email and not _EMAIL.fullmatch(email):
        raise HTTPException(422, "Проверьте email")
    if phone and (not _PHONE.fullmatch(phone) or not 5 <= sum(c.isdigit() for c in phone) <= 15):
        raise HTTPException(422, "Проверьте телефон")
    if telegram and not _HANDLE.fullmatch(telegram):
        raise HTTPException(422, "Укажите имя пользователя Telegram без ссылки")
    return full_name, role, email, phone, ("@" + telegram.lstrip("@")) if telegram else ""


@router.post("/{id}/team")
def save_member(
    request: Request, id: str, csrf_token: str = Form(""),
    member_id: str = Form("", max_length=36), expected_update: str = Form("", max_length=32),
    full_name: str = Form("", max_length=120), role: str = Form("", max_length=120),
    email: str = Form("", max_length=254), phone: str = Form("", max_length=40),
    telegram: str = Form("", max_length=33), visibility: str = Form("private", max_length=12),
    confirm_contacts: str = Form("", max_length=3),
):
    from portal.client_projects import operator_project

    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        actor = require_operator(request, db)
        project = operator_project(db, id)
        db.refresh(project, with_for_update=True)
        full_name, role, email, phone, telegram = _clean(full_name, role, email, phone, telegram)
        if visibility not in {"private", "profile", "contacts"}:
            raise HTTPException(422, "Выберите допустимую видимость")
        share = visibility == "contacts"
        if share and (confirm_contacts != "yes" or not any((email, phone, telegram))):
            raise HTTPException(422, "Укажите контакт и подтвердите право показать его клиенту")
        if member_id:
            member = _member(db, project.id, member_id)
            _check_current(member, expected_update)
        else:
            count = db.scalar(select(func.count()).where(ProjectTeamMember.project_id == project.id))
            if count >= MAX_MEMBERS:
                raise HTTPException(409, "Достигнут лимит участников проекта")
            member = ProjectTeamMember(project_id=project.id)
            db.add(member)
        member.full_name, member.role = full_name, role
        member.email, member.phone, member.telegram = email, phone, telegram
        member.share_profile = visibility != "private"
        member.share_contacts = share
        now = utcnow()
        member.shared_by_id, member.shared_at = (actor.id, now) if share else (None, None)
        member.updated_at = now
        db.commit()
    return RedirectResponse(f"/support/projects/{id}#project-team", status_code=303)


@router.post("/{id}/team/{member_id}/remove")
def remove_member(
    request: Request, id: str, member_id: str, csrf_token: str = Form(""),
    expected_update: str = Form("", max_length=32), confirm_remove: str = Form("", max_length=3),
):
    from portal.client_projects import operator_project

    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        require_operator(request, db)
        project = operator_project(db, id)
        db.refresh(project, with_for_update=True)
        member = _member(db, project.id, member_id)
        _check_current(member, expected_update)
        if confirm_remove != "yes":
            raise HTTPException(422, "Подтвердите удаление карточки")
        db.delete(member)
        db.commit()
    return RedirectResponse(f"/support/projects/{id}#project-team", status_code=303)
