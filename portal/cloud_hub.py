"""Operator-managed first-party cloud inventory, independent from customer BYOC."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from portal.cloud_provider_catalog import PROVIDERS
from portal.db import Base
from portal.models import utcnow

BOT_NAMES = {"food_porn": "Food_Porn", "web_factory": "@Web_FactoryBot"}
PURPOSES = {"app": "Веб-приложение", "worker": "Фоновый процесс", "gateway": "Шлюз / webhook",
            "staging": "Тестовый контур"}
MODES = {"monitor": "Только наблюдение", "prepare": "Наблюдение и план изменений"}
ALLOWED_LEVELS = ("INFO", "WARNING", "ERROR")
IDENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,99}$", re.ASCII)
DISPLAY = re.compile(r"^[\w][\w .@·()–/-]{0,79}$")


def new_id() -> str:
    return str(uuid4())


def target_signature(provider: str, target: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps([provider, target], sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def validate_target(provider: str, raw: dict[str, str]) -> dict[str, str]:
    if provider not in PROVIDERS:
        raise ValueError("Неизвестная платформа.")
    target = {}
    for field in PROVIDERS[provider]["fields"]:
        code = field["code"]
        value = raw.get(code, "").strip()
        if not IDENT.fullmatch(value):
            raise ValueError(f'Введите идентификатор «{field["label"]}», а не URL или секрет.')
        target[code] = value
    if provider == "aws" and not re.fullmatch(r"[0-9]{12}", target["account_id"]):
        raise ValueError("ID аккаунта AWS состоит из 12 цифр.")
    if provider == "render" and not target["service_id"].startswith("srv-"):
        raise ValueError("Укажите ID сервиса Render, начинающийся с srv-.")
    if provider in {"railway", "azure"}:
        uuid_fields = list(target) if provider == "railway" else ["subscription_id"]
        for field in uuid_fields:
            if not re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", target[field]):
                raise ValueError("Идентификатор проекта, среды, сервиса Railway или подписки Azure должен быть UUID.")
            target[field] = target[field].lower()
    return target


def validate_settings(label: str, purpose: str, mode: str) -> tuple[str, str, str]:
    label = label.strip()
    if not DISPLAY.fullmatch(label) or purpose not in PURPOSES or mode not in MODES:
        raise ValueError("Проверьте название, назначение и режим доступа.")
    return label, purpose, mode


class CloudResource(Base):
    __tablename__ = "portal_ops_cloud_resources"
    __table_args__ = (UniqueConstraint("target_digest", name="uq_ops_cloud_target"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    provider: Mapped[str] = mapped_column(String(15), nullable=False)
    label: Mapped[str] = mapped_column(String(80), nullable=False)
    target_json: Mapped[str] = mapped_column(Text, nullable=False)
    target_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    purpose: Mapped[str] = mapped_column(String(16), nullable=False, default="app")
    mode: Mapped[str] = mapped_column(String(16), nullable=False, default="monitor")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    snapshot_json: Mapped[str | None] = mapped_column(Text)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime)
    planned_level: Mapped[str | None] = mapped_column(String(10))
    sent_level: Mapped[str | None] = mapped_column(String(10))
    write_state: Mapped[str | None] = mapped_column(String(16))

    @property
    def target(self) -> dict[str, str]:
        return json.loads(self.target_json)

    @property
    def snapshot(self) -> dict:
        return json.loads(self.snapshot_json) if self.snapshot_json else {}


class CloudBotLink(Base):
    __tablename__ = "portal_ops_cloud_bot_links"
    resource_id: Mapped[str] = mapped_column(
        ForeignKey("portal_ops_cloud_resources.id", ondelete="CASCADE"), primary_key=True,
    )
    bot_key: Mapped[str] = mapped_column(String(40), primary_key=True)


class CloudResourceAudit(Base):
    __tablename__ = "portal_ops_cloud_audit"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    resource_id: Mapped[str] = mapped_column(
        ForeignKey("portal_ops_cloud_resources.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    actor_id: Mapped[str] = mapped_column(String(36), nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


def railway_summary(data: dict) -> dict:
    """Persist explicitly approved fields only; never the upstream payload."""
    source = data.get("instance") or {}
    deployment = data.get("deployment") or {}
    state = deployment.get("status")
    return {
        "service": str((data.get("service") or {}).get("name") or "")[:120],
        "region": str(source.get("region") or "")[:40],
        "replicas": source.get("replicas") if type(source.get("replicas")) is int else None,
        "healthcheck": source.get("healthcheck_configured") is True,
        "deployment": state if isinstance(state, str) and re.fullmatch(r"[A-Z_]{1,40}", state) else "",
        "deployed_at": str(deployment.get("created_at") or "")[:40],
    }
