"""Platform roles, additive to trusted legacy allowlists. Tenant roles are separate."""
from __future__ import annotations

import os
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Mapped, mapped_column

from portal.db import Base, session_factory
from portal.models import utcnow, uuid

ROLE_INFO = {
    "support": ("Оператор", "Панель управления, Growth CRM, поддержка и Bot Fleet."),
    "finance": ("Финансы", "Финансовые отчёты. Дополнительно требуется роль оператора."),
    "client_cloud": ("Обслуживание ботов", "Облако клиентских ботов, если владелец выдал доступ. Требуется оператор."),
    "role_admin": ("Администратор ролей", "Назначает роли и приглашает новых пользователей. Только через конфигурацию."),
}
ROLE_VARS = {"support": "OMNI_SUPPORT_OPERATOR_IDS", "finance": "OMNI_FINANCE_OPERATOR_IDS",
             "client_cloud": "OMNI_CLIENT_CLOUD_OPERATOR_IDS", "role_admin": "OMNI_ROLE_ADMIN_IDS"}
EDITABLE = frozenset({"support", "finance", "client_cloud"})


def config_ids(role: str) -> set[str]:
    return {item.strip().lower() for item in os.getenv(ROLE_VARS[role], "").split(",") if item.strip()}


def role_ids(role: str) -> set[str]:
    baseline = config_ids(role)
    if role not in EDITABLE:
        return baseline
    try:
        with session_factory()() as db:
            return baseline | set(db.scalars(select(PlatformRole.user_id).where(PlatformRole.role == role)))
    except SQLAlchemyError:
        # Older/migrating DBs keep existing allowlists, but grant nothing new.
        return baseline


class PlatformRole(Base):
    __tablename__ = "portal_platform_roles"
    user_id: Mapped[str] = mapped_column(ForeignKey("portal_customers.id", ondelete="CASCADE"), primary_key=True)
    role: Mapped[str] = mapped_column(String(24), primary_key=True)
    assigned_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class PlatformRoleEvent(Base):
    __tablename__ = "portal_platform_role_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid)
    actor_id: Mapped[str] = mapped_column(String(36), nullable=False)
    subject: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    role: Mapped[str] = mapped_column(String(24), nullable=False, default="")
    occurred_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class RegistrationInvite(Base):
    __tablename__ = "portal_registration_invites"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid)
    username: Mapped[str] = mapped_column(String(32), nullable=False)
    email: Mapped[str] = mapped_column(String(254), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    organization: Mapped[str] = mapped_column(String(160), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    pending_login: Mapped[str | None] = mapped_column(String(32), unique=True)
    pending_email: Mapped[str | None] = mapped_column(String(254), unique=True)
    issued_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)
