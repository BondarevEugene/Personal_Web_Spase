"""Read model for operator-only bot passports. No runtime writes or credentials."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime

from portal import fleet_direct
from portal.fleet_gateway import KEY
from portal.managed_bot_graphs import (
    FOOD_MENU,
    SUPPORT_CONFIRMATION,
    ManagedBotGraph,
    active_storefront,
)
from portal.operator_attention import (
    FOOD_LABELS,
    FOOD_ORIGIN,
    FOOD_RECOVERY,
    fetch_food_report,
)

FOOD_REPO = "https://github.com/BondarevEugene/Food_Porn"
FOOD_RAILWAY = ("https://railway.com/project/2bfc3b91-9f9d-411b-ae91-97ad062b77bc"
                "/service/98e015e2-408f-4dd8-af5c-1e082fb4cb7a"
                "?environmentId=28f96361-d5ce-41c2-8e7b-0e7151d3a160")
SUPPORT_REPO = "https://github.com/BondarevEugene/Personal_Web_Spase"


@dataclass(frozen=True)
class DeploymentSummary:
    sha: str | None = None
    deployment_id: str | None = None


def is_observed_key(key: str) -> bool:
    return KEY.fullmatch(key) is not None


def food_telemetry(secret: str | None = None):
    if secret is None:
        secret = fleet_direct.configured_secret()
    if not secret:
        return {"state": "unconfigured"}
    report = fetch_food_report(secret, timeout=4)
    if report is None:
        return {"state": "unavailable"}
    passport = report["passport"]
    menus, build = None, DeploymentSummary()
    if isinstance(passport, dict):
        data = passport.get("menus_7d")
        if isinstance(data, dict) and set(data) == {"created", "ready"}:
            created, ready = data["created"], data["ready"]
            if type(created) is int and type(ready) is int and 0 <= ready <= created <= 1_000_000:
                menus = {"created": created, "ready": ready}
        data = passport.get("build")
        if isinstance(data, dict):
            sha, deployment = data.get("git_sha"), data.get("deployment_id")
            build = DeploymentSummary(
                sha if isinstance(sha, str) and re.fullmatch(r"[a-f0-9]{40}", sha) else None,
                deployment if isinstance(deployment, str) and re.fullmatch(
                    r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", deployment
                ) else None,
            )
    return {
        "state": "known", "seen": report["generated_at"].astimezone(UTC).strftime("%d.%m.%Y %H:%M:%S UTC"),
        "menus": menus, "build": build,
        "incidents": [
            {"title": labels[0], "details": labels[1], "severity": labels[2], "count": report["counts"][key],
             "recovery_url": FOOD_RECOVERY.get(key)}
            for key, labels in FOOD_LABELS.items()
        ],
    }


def owned_identity(db, *, food: bool):
    binding = FOOD_MENU if food else SUPPORT_CONFIRMATION
    state = db.get(ManagedBotGraph, binding.key)
    active = state.active if state else 0
    observation = fleet_direct.observation(db) if food else None
    # The passport also runs on portals that have not rolled out signed menu receipts yet.
    receipt_source = getattr(fleet_direct, "menu_receipt", None)
    receipt = receipt_source(db, active) if food and receipt_source else None
    seen = receipt.get("seen") if receipt else None
    storefront = None
    if food:
        version, _ = active_storefront(db)
        storefront = {"active": version, **fleet_direct.menu_receipt(db, version, storefront=True)}
    return {
        "binding": binding, "active": active, "observation": observation,
        "receipt": receipt, "storefront": storefront,
        "receipt_seen": datetime.fromtimestamp(seen, UTC).strftime("%d.%m.%Y %H:%M:%S UTC") if seen else "",
        "origin": FOOD_ORIGIN if food else None,
        "repo": FOOD_REPO if food else SUPPORT_REPO,
        "railway": FOOD_RAILWAY if food else None,
        "channel": "Telegram · опрос API (polling)" if food else "Telegram · входящий webhook",
    }
