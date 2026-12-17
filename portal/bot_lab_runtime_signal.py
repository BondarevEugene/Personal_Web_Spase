"""Display freshness independently from Railway deploys."""
from datetime import UTC, timedelta

FRESH_FOR = timedelta(minutes=5)
MIN_INTERVAL = timedelta(seconds=15)


def signal_info(row, now) -> dict:
    state = "disabled"
    last_seen_at = None
    expires_in = 0
    if row is not None:
        state = "waiting"
        if row.last_seen_at is not None:
            if now - row.last_seen_at >= FRESH_FOR:
                state = "stale"
            else:
                state = row.reported_state
                expires_in = max(1, int((FRESH_FOR - (now - row.last_seen_at)).total_seconds()))
            last_seen_at = row.last_seen_at.replace(tzinfo=UTC).isoformat()
    return {
        "state": state, "last_seen_at": last_seen_at,
        "fresh_for_seconds": int(FRESH_FOR.total_seconds()),
        "source": "application_signal", "expires_in_seconds": expires_in,
    }
