"""Link an existing Railway BYOC service to a customer's deployment plan.

The customer selects an existing service from their authorized Railway account.
Every binding is checked live against provider project membership before
being stored. No cloud mutation, secret exposure or billable action.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from automation.deployment import DeploymentSpec, build_plan
from automation.railway_inspection import RailwayInspectError, inspect_binding
from automation.railway_oauth import OAuthConfigurationError, decrypt
from portal.bot_lab_diagnostics import HISTORY_LIMIT, check_info, classify
from portal.bot_lab_runtime_signal import MIN_INTERVAL, signal_info
from portal.db import session_factory
from portal.models import (
    CloudDeployment,
    CloudOAuthConnection,
    CloudRailwayBinding,
    CloudRailwayCheck,
    CloudRuntimeSignal,
    utcnow,
)
from portal.routes import current_customer
from portal.security import secure_request, verify_csrf

router = APIRouter(prefix="/api/v1/cloud/resources", tags=["Railway Resource Binding"])


class ConnectService(BaseModel):
    plan_id: UUID
    project_id: str = Field(min_length=5, max_length=100)
    environment_id: str = Field(min_length=5, max_length=100)
    service_id: str = Field(min_length=5, max_length=100)


def owner(request: Request, db):
    secure_request(request)
    user = current_customer(request, db)
    if user is None:
        raise HTTPException(401, "Log in to manage Railway resources")
    return user


def csrf(request: Request):
    verify_csrf(request, request.headers.get("X-Omni-CSRF", ""))


def plan_for(db, customer_id: str, plan_id: str):
    row = db.scalar(select(CloudDeployment).where(
        CloudDeployment.id == plan_id, CloudDeployment.customer_id == customer_id))
    if row is None:
        raise HTTPException(404, "Cloud plan not found")
    spec = DeploymentSpec.model_validate_json(row.manifest_json)
    if spec.mode != "byoc" or spec.provider != "railway":
        raise HTTPException(409, "Only Railway BYOC plans can be bound to customer services")
    if build_plan(spec).manifest_sha256 != row.manifest_sha256:
        raise HTTPException(409, "Cloud plan integrity mismatch")
    return row


def authorized_connection(db, customer_id: str):
    row = db.scalar(select(CloudOAuthConnection).where(
        CloudOAuthConnection.customer_id == customer_id,
        CloudOAuthConnection.provider == "railway"))
    if not row:
        raise HTTPException(409, "Connect Railway first")
    if row.expires_at <= utcnow():
        raise HTTPException(409, "Railway OAuth token has expired; refresh authorization")
    try:
        return decrypt(row.access_ciphertext)
    except OAuthConfigurationError:
        raise HTTPException(503, "Encrypted connection cannot be read")


def binding_info(row):
    return {
        "id": row.id, "plan_id": row.deployment_id,
        "project_id": row.project_id, "service_id": row.service_id,
        "environment_id": row.environment_id,
        "verified_at": row.verified_at.isoformat() + "Z",
        "last_provider_status": row.last_provider_status,
        "last_checked_at": row.last_checked_at.isoformat() + "Z" if row.last_checked_at else None,
    }


@router.post("/bindings")
def create_binding(request: Request, data: ConnectService):
    with session_factory()() as db:
        user = owner(request, db)
        csrf(request)
        plan = plan_for(db, user.id, str(data.plan_id))
        token = authorized_connection(db, user.id)
        try:
            provider = inspect_binding(token, data.project_id, data.service_id,
                                       data.environment_id)
        except RailwayInspectError as exc:
            raise HTTPException(422, str(exc))
        existing = db.scalar(select(CloudRailwayBinding).where(
            CloudRailwayBinding.deployment_id == plan.id,
            CloudRailwayBinding.customer_id == user.id))
        if existing:
            if (existing.project_id, existing.service_id, existing.environment_id) != (
                data.project_id, data.service_id, data.environment_id
            ):
                raise HTTPException(409, "Disconnect the existing service before linking another")
            row = existing
        else:
            row = CloudRailwayBinding(deployment_id=plan.id, customer_id=user.id,
                                     created_at=utcnow())
            db.add(row)
        row.project_id = data.project_id
        row.service_id = data.service_id
        row.environment_id = data.environment_id
        row.verified_at = utcnow()
        row.last_checked_at = utcnow()
        row.last_provider_status = (provider["deployment"]["status"]
                                    if provider["deployment"] else "NO_DEPLOYMENT")
        row.updated_at = utcnow()
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "Another request already linked this plan")
        return {"binding": binding_info(row), "provider": provider,
                "note": "Existing Railway service linked; no resources were created"}


@router.get("/bindings/{plan_id}")
def get_binding(plan_id: UUID, request: Request):
    with session_factory()() as db:
        user = owner(request, db)
        plan_for(db, user.id, str(plan_id))
        row = db.scalar(select(CloudRailwayBinding).where(
            CloudRailwayBinding.deployment_id == str(plan_id),
            CloudRailwayBinding.customer_id == user.id))
        return {"binding": binding_info(row) if row else None}


@router.get("/bindings/{plan_id}/inspect")
def inspect_saved(plan_id: UUID, request: Request):
    with session_factory()() as db:
        user = owner(request, db)
        plan_for(db, user.id, str(plan_id))
        row = db.scalar(select(CloudRailwayBinding).where(
            CloudRailwayBinding.deployment_id == str(plan_id),
            CloudRailwayBinding.customer_id == user.id))
        if not row:
            raise HTTPException(404, "Railway service binding not found")
        token = authorized_connection(db, user.id)
        try:
            data = inspect_binding(token, row.project_id, row.service_id, row.environment_id)
        except RailwayInspectError as exc:
            raise HTTPException(502, str(exc))
        row.last_checked_at = utcnow()
        row.last_provider_status = (data["deployment"]["status"]
                                    if data["deployment"] else "NO_DEPLOYMENT")
        row.updated_at = utcnow()
        db.commit()
        return {"binding": binding_info(row), "provider": data,
                "deployment_is_bot_healthy": False,
                "reason": "A Railway deployment status is not an application healthcheck"}


def _owned_binding_query(customer_id: str, plan_id: UUID):
    return select(CloudRailwayBinding).where(
        CloudRailwayBinding.deployment_id == str(plan_id),
        CloudRailwayBinding.customer_id == customer_id,
    )


def _journal_query(binding_id: str):
    return (
        select(CloudRailwayCheck)
        .where(CloudRailwayCheck.binding_id == binding_id)
        .order_by(CloudRailwayCheck.checked_at.desc(), CloudRailwayCheck.id.desc())
    )


@router.get("/bindings/{plan_id}/diagnostics")
def read_diagnostics(plan_id: UUID, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    with session_factory()() as db:
        user = owner(request, db)
        plan_for(db, user.id, str(plan_id))
        binding = db.scalar(_owned_binding_query(user.id, plan_id))
        if binding is None:
            raise HTTPException(404, "Railway service binding not found")
        return {
            "binding_id": binding.id,
            "checks": [check_info(row) for row in db.scalars(_journal_query(binding.id).limit(HISTORY_LIMIT))],
        }


@router.post("/bindings/{plan_id}/diagnostics")
def run_diagnostics(plan_id: UUID, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    with session_factory()() as db:
        user = owner(request, db)
        csrf(request)
        plan_for(db, user.id, str(plan_id))
        binding = db.scalar(_owned_binding_query(user.id, plan_id))
        if binding is None:
            raise HTTPException(404, "Railway service binding not found")
        customer_id, binding_id = user.id, binding.id
        target = binding.project_id, binding.service_id, binding.environment_id
        token = authorized_connection(db, customer_id)
    # Never hold a DB connection or row lock during a provider request.
    checked_at = utcnow()
    try:
        provider = inspect_binding(token, *target)
    except RailwayInspectError:
        provider = None
    code = classify(provider) if provider is not None else "provider_unavailable"
    with session_factory()() as db:
        query = _owned_binding_query(customer_id, plan_id).with_for_update()
        binding = db.scalar(query)
        if binding is None or binding.id != binding_id:
            raise HTTPException(409, "Railway binding changed; check again")
        entry = CloudRailwayCheck(binding_id=binding.id, checked_at=checked_at, code=code)
        db.add(entry)
        if provider is not None and (binding.last_checked_at is None or checked_at >= binding.last_checked_at):
            deployment = provider.get("deployment")
            binding.last_provider_status = deployment["status"] if deployment else "NO_DEPLOYMENT"
            binding.last_checked_at = checked_at
            binding.updated_at = checked_at
        db.flush()
        stale_ids = _journal_query(binding.id).with_only_columns(CloudRailwayCheck.id).offset(HISTORY_LIMIT)
        db.execute(delete(CloudRailwayCheck).where(CloudRailwayCheck.id.in_(stale_ids)))
        result = {"binding": binding_info(binding), "provider": provider, "check": check_info(entry)}
        db.commit()
    return result


SIGNAL_PATH = "/api/v1/cloud/resources/runtime-signal/"
SIGNAL_TOKEN = re.compile(r"Bearer ([0-9a-f]{64})", re.ASCII)


class RuntimeSignalPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: Literal["ready", "degraded"]


def _binding_for_signal(db, request, plan_id, *, write=False):
    user = owner(request, db)
    if write:
        csrf(request)
    plan_for(db, user.id, str(plan_id))
    query = _owned_binding_query(user.id, plan_id)
    binding = db.scalar(query.with_for_update() if write else query)
    if binding is None:
        raise HTTPException(404, "Railway service binding not found")
    return binding


@router.get("/bindings/{plan_id}/runtime-signal")
def read_runtime_signal(plan_id: UUID, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    with session_factory()() as db:
        binding = _binding_for_signal(db, request, plan_id)
        row = db.get(CloudRuntimeSignal, binding.id)
        return {"binding_id": binding.id, **signal_info(row, utcnow())}


@router.post("/bindings/{plan_id}/runtime-signal")
def issue_runtime_signal_key(plan_id: UUID, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    with session_factory()() as db:
        binding = _binding_for_signal(db, request, plan_id, write=True)
        row = db.get(CloudRuntimeSignal, binding.id)
        token = secrets.token_hex(32)
        now = utcnow()
        if row is None:
            row = CloudRuntimeSignal(binding_id=binding.id)
            db.add(row)
        row.token_digest = hashlib.sha256(token.encode("ascii")).hexdigest()
        row.issued_at = now
        row.last_seen_at = row.reported_state = None
        result = {"binding_id": binding.id, "path": SIGNAL_PATH + binding.id, "key": token,
                  **signal_info(row, now)}
        db.commit()
        return result


@router.delete("/bindings/{plan_id}/runtime-signal", status_code=204)
def revoke_runtime_signal_key(plan_id: UUID, request: Request):
    with session_factory()() as db:
        binding = _binding_for_signal(db, request, plan_id, write=True)
        db.execute(delete(CloudRuntimeSignal).where(CloudRuntimeSignal.binding_id == binding.id))
        db.commit()
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.post("/runtime-signal/{binding_id}", status_code=204)
def receive_runtime_signal(binding_id: UUID, body: RuntimeSignalPayload, request: Request):
    secure_request(request)
    token = SIGNAL_TOKEN.fullmatch(request.headers.get("Authorization", ""))
    if token is None:
        raise HTTPException(404, "Signal endpoint not found")
    digest = hashlib.sha256(token[1].encode("ascii")).hexdigest()
    with session_factory()() as db:
        row = db.get(CloudRuntimeSignal, str(binding_id), with_for_update=True)
        if row is None or not hmac.compare_digest(row.token_digest, digest):
            raise HTTPException(404, "Signal endpoint not found")
        now = utcnow()
        if row.last_seen_at is not None and now - row.last_seen_at < MIN_INTERVAL:
            raise HTTPException(429, "Signal arrived too soon", headers={"Retry-After": "15"})
        row.last_seen_at, row.reported_state = now, body.state
        db.commit()
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.delete("/bindings/{plan_id}", status_code=204)
def disconnect_binding(plan_id: UUID, request: Request):
    with session_factory()() as db:
        user = owner(request, db)
        csrf(request)
        plan_for(db, user.id, str(plan_id))
        row = db.scalar(_owned_binding_query(user.id, plan_id).with_for_update())
        if row:
            db.execute(delete(CloudRailwayCheck).where(CloudRailwayCheck.binding_id == row.id))
            db.execute(delete(CloudRuntimeSignal).where(CloudRuntimeSignal.binding_id == row.id))
            db.delete(row)
            db.commit()
    return Response(status_code=204)
