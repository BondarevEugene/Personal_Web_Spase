"""Classify Railway observations without storing provider messages or logs."""
from datetime import UTC, datetime

HISTORY_LIMIT = 30
DEPLOYMENT_STATES = {
    "SUCCESS": "deployed",
    "FAILED": "failed",
    "CRASHED": "crashed",
    "BUILDING": "in_progress",
    "DEPLOYING": "in_progress",
    "QUEUED": "in_progress",
    "WAITING": "in_progress",
    "INITIALIZING": "in_progress",
    "NEEDS_APPROVAL": "approval_needed",
    "REMOVED": "removed",
    "REMOVING": "in_progress",
    "SLEEPING": "sleeping",
    "SKIPPED": "skipped",
}
INCIDENT_CODES = frozenset({"failed", "crashed", "provider_unavailable", "unknown"})


def classify(provider: dict) -> str:
    deployment = provider.get("deployment")
    if not isinstance(deployment, dict):
        return "no_deployment"
    status = deployment.get("status")
    if not isinstance(status, str):
        return "unknown"
    return DEPLOYMENT_STATES.get(status, "unknown")


def check_info(row) -> dict:
    checked_at: datetime = row.checked_at
    checked_at = (
        checked_at.replace(tzinfo=UTC) if checked_at.tzinfo is None else checked_at.astimezone(UTC)
    )
    return {
        "id": row.id,
        "checked_at": checked_at.isoformat(),
        "code": row.code,
        "incident": row.code in INCIDENT_CODES,
    }
