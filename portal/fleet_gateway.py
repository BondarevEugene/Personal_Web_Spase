"""Read-only bridge from operator Bot Fleet to the existing OmniBotCRM registry."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import httpx

KEY = re.compile(r"[a-z0-9_-]{1,64}")
USERNAME = re.compile(r"[A-Za-z0-9_]{5,32}")
READ_KEY = re.compile(r"[a-f0-9]{64}")
STALE_AFTER = timedelta(minutes=5)


@dataclass(frozen=True)
class Connection:
    key: str
    username: str
    expected_id: int
    read_key: str = field(repr=False)


@dataclass(frozen=True)
class Observation:
    key: str
    username: str
    status: str
    telegram_id: int | None = None
    heartbeat_utc: str = ""
    swarm: str = ""
    mini_crm_url: str = ""


def configuration() -> tuple[str, tuple[Connection, ...]]:
    origin = os.getenv("OMNI_FLEET_CRM_ORIGIN", "").strip().rstrip("/")
    raw = os.getenv("OMNI_FLEET_CONNECTIONS", "")
    if not origin and not raw:
        return "", ()
    if not origin or not raw or len(raw) > 12_000:
        raise ValueError("Invalid fleet configuration")
    url = urlsplit(origin)
    if (
        url.scheme != "https" or not url.hostname or url.username or url.password
        or url.path or url.query or url.fragment or url.port not in (None, 443)
    ):
        raise ValueError("Invalid fleet origin")
    rows = json.loads(raw)
    if not isinstance(rows, list) or not 1 <= len(rows) <= 12:
        raise ValueError("Invalid fleet bindings")
    connections = []
    keys, ids, names = set(), set(), set()
    for row in rows:
        if not isinstance(row, dict):
            raise TypeError("Invalid fleet binding")
        key, name, expected, secret = (row.get(k) for k in ("bot_key", "username", "telegram_id", "read_key"))
        if (
            not isinstance(key, str) or not KEY.fullmatch(key) or key in keys
            or not isinstance(name, str) or not USERNAME.fullmatch(name) or name.casefold() in names
            or type(expected) is not int or not 0 < expected < 2**63 or expected in ids
            or not isinstance(secret, str) or not READ_KEY.fullmatch(secret)
        ):
            raise ValueError("Invalid fleet binding")
        connections.append(Connection(key, name, expected, secret))
        keys.add(key)
        ids.add(expected)
        names.add(name.casefold())
    return origin, tuple(connections)


def fetch_observation(
    client: httpx.Client, origin: str, bot: Connection, *, now: datetime | None = None,
) -> Observation:
    now = now or datetime.now(UTC)
    path = f"/api/v1/bots/{bot.key}/fleet-status"
    stamp = str(int(time.time()))
    signature = hmac.new(bot.read_key.encode(), f"{stamp}.GET.{path}".encode(), hashlib.sha256).hexdigest()
    try:
        response = client.get(origin + path, headers={
            "X-Bot-Key": bot.key, "X-Timestamp": stamp, "X-Signature": signature,
        })
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict) or data.get("bot_key") != bot.key:
            return Observation(bot.key, bot.username, "Identity mismatch")
        observed_id = data.get("telegram_bot_id")
        if observed_id is None:
            return Observation(bot.key, bot.username, "Not registered")
        if type(observed_id) is not int or observed_id != bot.expected_id:
            return Observation(bot.key, bot.username, "Identity mismatch")
        stamp_raw = data.get("last_heartbeat_at")
        if not stamp_raw:
            return Observation(bot.key, bot.username, "Waiting for first verified signal")
        username = data.get("telegram_username")
        if not isinstance(username, str) or username.casefold() != bot.username.casefold():
            return Observation(bot.key, bot.username, "Identity mismatch")
        stamp_dt = datetime.fromisoformat(stamp_raw)
        if stamp_dt.tzinfo is None or stamp_dt > now + timedelta(seconds=30):
            raise ValueError("Invalid heartbeat timestamp")
    except (httpx.HTTPError, ValueError, TypeError):
        return Observation(bot.key, bot.username, "OmniBotCRM unavailable")
    group = data.get("swarm_name")
    return Observation(
        bot.key, bot.username, "Signal stale" if now - stamp_dt > STALE_AFTER else "Signal received",
        telegram_id=observed_id,
        heartbeat_utc=stamp_dt.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC"),
        swarm=group[:120] if isinstance(group, str) else "",
        mini_crm_url=f"https://t.me/{bot.username}?start=fleet_crm",
    )


def fleet_observations() -> tuple[list[Observation], str]:
    try:
        origin, connections = configuration()
    except (TypeError, ValueError):
        return [], "Fleet gateway configuration is invalid."
    if not connections:
        return [], "OmniBotCRM gateway is not connected."
    with (
        httpx.Client(timeout=3, follow_redirects=False, trust_env=False) as client,
        ThreadPoolExecutor(max_workers=6) as pool,
    ):
        result = list(pool.map(lambda bot: fetch_observation(client, origin, bot), connections))
    return result, ""
