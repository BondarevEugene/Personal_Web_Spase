"""Narrow read model: counts and fixed first-party service facts, no customer rows.

No remote network calls, provider responses, client names/messages/IDs, money,
arbitrary URLs or secret values are included. Stale observations stay stale.
"""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, or_, select

from portal import (
    control_releases,
    fleet_direct,
    managed_web,
    mobile_releases,
    numerologics_monitor,
)
from portal.cloud_hub import CloudResource, target_signature
from portal.control_mobile import utc_text
from portal.growth_admin import ACTIVE_STATUSES, _queue_today
from portal.managed_web_observation import ManagedWebObservation
from portal.models import GrowthLead, utcnow
from portal.support_admin import operator_ids
from portal.support_attention import support_reply_queue

BOT_STATES = {"fresh", "stale", "degraded", "awaiting_signal", "unconfigured", "unavailable"}
API_STATES = {"ok", "unconfigured", "unsupported", "unavailable", "unauthorized", "not_checked", "invalid", "conflict"}
DEPLOY_STATES = {"SUCCESS", "FAILED", "CRASHED", "BUILDING", "DEPLOYING", "WAITING", "SLEEPING",
                 "REMOVED", "QUEUED", "NEEDS_APPROVAL", "INITIALIZING", "SKIPPED", "REMOVING"}
RELEASE_STATES = {"candidate", "published", "withdrawn", "superseded"}


def _count(db, statement):
    return int(db.scalar(statement) or 0)


def _bots(db):
    food = fleet_direct.observation(db)
    food_state = ({
        "Сигнал получен": "fresh", "Сигнал устарел": "stale",
        "Первый сигнал ещё не получен": "awaiting_signal",
    }.get(food.status, "unavailable") if food else "unconfigured")
    num = numerologics_monitor.snapshot()
    return [
        {"id": "food_porn", "name": "Food_Porn", "state": food_state,
         "last_signal": food.heartbeat_utc or None if food else None},
        {"id": "numerologics", "name": "NumerologicsBot",
         "state": num.state if num.state in BOT_STATES else "unavailable", "last_signal": num.last_seen or None},
    ]


def _dict(value):
    return value if isinstance(value, dict) else {}


def _freshness(value, now):
    if value is None:
        return "not_checked"
    if value > now:
        return "unavailable"
    return "stale" if now - value > timedelta(minutes=15) else "recent"


def _site(db, key, label, target, now):
    row = db.get(ManagedWebObservation, key)
    payload = _dict(row.snapshot) if row else {}
    landing = _dict(payload.get("landing"))
    api = _dict(payload.get("api"))
    resource = db.scalar(select(CloudResource).where(
        CloudResource.target_digest == target_signature("railway", target),
    ))
    snapshot = _dict(resource.snapshot) if resource and resource.enabled else {}
    http = landing.get("http_status")
    if type(http) is not int or not 100 <= http <= 599 or landing.get("state") != "response":
        http = None
    duration = landing.get("duration_ms")
    if type(duration) is not int or not 0 <= duration <= 120000 or http is None:
        duration = None
    deploy = snapshot.get("deployment")
    return {
        "id": key, "name": label,
        "http_status": http, "duration_ms": duration,
        "http_state": landing.get("state") if landing.get("state") in ("response", "unavailable") else "not_checked",
        "api_state": api["state"] if isinstance(api.get("state"), str) and api["state"] in API_STATES else "not_checked",
        "checked_at": utc_text(row.checked_at if row else None),
        "freshness": _freshness(row.checked_at if row else None, now),
        "railway_state": deploy if isinstance(deploy, str) and deploy in DEPLOY_STATES else None,
        "railway_checked_at": utc_text(resource.checked_at if resource and resource.enabled else None),
        "railway_freshness": _freshness(resource.checked_at if resource and resource.enabled else None, now),
    }


def _releases(db, registry, get_offer):
    state = registry.channel(db)
    builds = db.scalars(select(registry.MobileRelease).order_by(
        registry.MobileRelease.version_code.desc(),
    ).limit(12)).all()
    active_offer = get_offer(db) if state.active_code is not None else None
    return {
        "revision": state.revision, "high_water": state.high_water,
        "active_code": state.active_code if active_offer else None,
        "candidate_count": _count(db, select(func.count()).select_from(registry.MobileRelease).where(
            registry.MobileRelease.status == "candidate",
        )),
        "signer_configured": registry.signer_pin() is not None,
        "ci_configured": registry.ingest_configured(),
        "builds": [{
            "code": b.version_code, "version": b.version_name,
            "state": b.status if b.status in RELEASE_STATES else "unavailable",
            "pinned": b.pinned, "asset_verified": b.asset_verified_at is not None,
            "created_at": utc_text(b.staged_at), "published_at": utc_text(b.published_at),
        } for b in builds],
    }


def snapshot(db, session):
    now = utcnow()
    today = _queue_today()
    bots = _bots(db)
    sites = [
        _site(db, "gen-os", "GEN-OS", managed_web.GENOS_TARGET, now),
        _site(db, "numerology", "NumerologyPortal", managed_web.NUMEROLOGY_TARGET, now),
    ]
    active = GrowthLead.status.in_(ACTIVE_STATUSES)
    overdue = _count(db, select(func.count()).select_from(GrowthLead).where(
        active, or_(GrowthLead.next_step_due < today, GrowthLead.deadline < today),
    ))
    new = _count(db, select(func.count()).select_from(GrowthLead).where(GrowthLead.status == "new"))
    pending = _count(db, select(func.count()).select_from(support_reply_queue(operator_ids())))
    # A release pin/storage mismatch is local to releases, not an outage of the entire dashboard.
    try:
        release_state = {"available": True, **_releases(db, mobile_releases, mobile_releases.public_offer)}
    except mobile_releases.ReleaseError:
        release_state = {"available": False}
    try:
        control_state = {"available": True, **_releases(db, control_releases, control_releases.private_offer)}
    except control_releases.ReleaseError:
        control_state = {"available": False}
    return {
        "schema": 1, "as_of": utc_text(now),
        "incidents": {"overdue_leads": overdue, "new_leads": new, "support_waiting": pending},
        "bots": bots, "sites": sites, "releases": release_state, "control_releases": control_state,
        "security": {"role": "owner", "scope": "read_only", "expires_at": utc_text(session.expires_at)},
    }
