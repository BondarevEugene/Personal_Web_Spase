"""Scoped customer consent for a single verified Railway Telegram plan."""
from __future__ import annotations

import os
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, select
from sqlalchemy.orm import Mapped, mapped_column

from portal.cloud_hub import target_signature
from portal.db import Base
from portal.models import (
    CloudDeployment,
    CloudOAuthConnection,
    CloudRailwayBinding,
    Customer,
    utcnow,
    uuid,
)


class ClientCloudGrant(Base):
    __tablename__ = "portal_client_cloud_grants"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid)
    binding_id: Mapped[str] = mapped_column(
        ForeignKey("portal_cloud_railway_bindings.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    active_binding: Mapped[str | None] = mapped_column(String(36), unique=True)
    # Pin the OAuth record id AND provider subject. A reconnect as another account
    # cannot silently move the grant; the connection can still be disconnected.
    connection_id: Mapped[str] = mapped_column(String(36), nullable=False)
    connection_subject: Mapped[str] = mapped_column(String(200), nullable=False)
    target_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    granted_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)
    proposals_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    snapshot_json: Mapped[str | None] = mapped_column(Text)
    last_check_at: Mapped[datetime | None] = mapped_column(DateTime)
    check_ok: Mapped[bool | None] = mapped_column(Boolean)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime)
    proposed_level: Mapped[str | None] = mapped_column(String(10))
    change_state: Mapped[str | None] = mapped_column(String(15))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime)


class ClientCloudEvent(Base):
    __tablename__ = "portal_client_cloud_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid)
    grant_id: Mapped[str] = mapped_column(
        ForeignKey("portal_client_cloud_grants.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    actor_id: Mapped[str] = mapped_column(String(36), nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


def support_team_ids() -> set[str]:
    return {part.strip().lower() for part in os.getenv("OMNI_CLIENT_CLOUD_OPERATOR_IDS", "").split(",") if part.strip()}


def binding_target(binding) -> dict[str, str]:
    return {key: getattr(binding, key) for key in ("project_id", "environment_id", "service_id")}


def binding_digest(binding) -> str:
    return target_signature("railway", binding_target(binding))


def connection_for(customer_id: str, db):
    return db.scalar(select(CloudOAuthConnection).where(
        CloudOAuthConnection.customer_id == customer_id, CloudOAuthConnection.provider == "railway",
    ))


def oauth_matches(grant, connection) -> bool:
    return bool(connection and connection.id == grant.connection_id
                and connection.remote_subject == grant.connection_subject)


def connection_ready(connection, now) -> bool:
    return bool(connection and connection.expires_at > now)


def telegram_manifest(plan) -> bool:
    # Do not create a bot card from a generic automation plan.
    from automation.deployment import DeploymentSpec, build_plan

    if plan.provider != "railway" or plan.mode != "byoc":
        return False
    try:
        manifest = DeploymentSpec.model_validate_json(plan.manifest_json)
        return (manifest.provider == "railway" and manifest.mode == "byoc"
                and manifest.runtime == "telegram_aiogram"
                and build_plan(manifest).manifest_sha256 == plan.manifest_sha256)
    except ValueError:
        return False


def all_grants():
    return (select(ClientCloudGrant, CloudRailwayBinding, CloudDeployment, Customer)
            .join(CloudRailwayBinding, ClientCloudGrant.binding_id == CloudRailwayBinding.id)
            .join(CloudDeployment, (CloudDeployment.id == CloudRailwayBinding.deployment_id)
                  & (CloudDeployment.customer_id == CloudRailwayBinding.customer_id))
            .join(Customer, Customer.id == CloudRailwayBinding.customer_id))


def eligible_for_team(now):
    return (all_grants().join(CloudOAuthConnection, (CloudOAuthConnection.id == ClientCloudGrant.connection_id)
                             & (CloudOAuthConnection.customer_id == Customer.id)
                             & (CloudOAuthConnection.remote_subject == ClientCloudGrant.connection_subject)
                             & (CloudOAuthConnection.provider == "railway"))
            .where(ClientCloudGrant.active_binding == CloudRailwayBinding.id,
                   ClientCloudGrant.revoked_at.is_(None), ClientCloudGrant.expires_at > now,
                   Customer.is_active.is_(True), Customer.role == "owner",
                   CloudDeployment.provider == "railway", CloudDeployment.mode == "byoc"))


def event(db, grant_id, actor_id, action):
    db.add(ClientCloudEvent(grant_id=grant_id, actor_id=actor_id, action=action))


def revoke_connection_grants(db, connection_id: str, actor_id: str):
    """Invalidate on account replacement or OAuth disconnect, with no resurrection."""
    now = utcnow()
    for grant in db.scalars(select(ClientCloudGrant).where(
        ClientCloudGrant.connection_id == connection_id, ClientCloudGrant.active_binding.is_not(None),
    ).with_for_update()):
        grant.active_binding = None
        grant.revoked_at = now
        grant.snapshot_json = None
        grant.last_success_at = None
        grant.revision += 1
        event(db, grant.id, actor_id, "revoked")
