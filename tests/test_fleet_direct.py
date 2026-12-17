"""The existing Food_Porn wire contract against the real portal HTTP routes."""
import hashlib
import hmac
import json
import time
from datetime import UTC, datetime

from fastapi.testclient import TestClient
from test_creative_content_studio import db_ready, operator, registered  # noqa: F401

import server
from portal import fleet_direct as direct
from portal.db import session_factory

SECRET = "a" * 64
PATH = "/api/v1/events"


def signed_raw(raw, *, stamp=None, key=direct.BOT_KEY, secret=SECRET):
    stamp = str(int(time.time()) if stamp is None else stamp)
    return {
        "X-Bot-Key": key, "X-Timestamp": stamp,
        "X-Signature": hmac.new(secret.encode(), stamp.encode() + b"." + raw, hashlib.sha256).hexdigest(),
        "Content-Type": "application/json",
    }


def heartbeat(ident=456, username=direct.USERNAME, kind="bot.fleet_heartbeat"):
    event = {"type": kind, "event_id": "9" * 32,
             "data": {"telegram_bot_id": ident, "telegram_username": username}}
    return json.dumps(event, separators=(",", ":")).encode()


def test_disabled_private_and_waiting(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.delenv(direct.SECRET_ENV, raising=False)
    client = operator(monkeypatch)
    body = heartbeat()
    assert client.post(PATH, content=body, headers=signed_raw(body)).status_code == 404
    assert direct.USERNAME not in client.get("/admin/fleet").text
    monkeypatch.setenv(direct.SECRET_ENV, SECRET)
    page = client.get("/admin/fleet")
    assert page.status_code == 200
    assert "Первый сигнал ещё не получен" in page.text
    assert "?start=fleet_crm" not in page.text
    assert registered("fleetvisitor").get("/admin/fleet").status_code == 403


def test_genuine_signal_is_visible_only_to_operator(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.setenv(direct.SECRET_ENV, SECRET)
    client = operator(monkeypatch)
    blob = heartbeat(username=direct.USERNAME.lower())
    stamp = int(time.time()) - 5
    sender = TestClient(server.app)
    receipt = sender.post(PATH, content=blob, headers=signed_raw(blob, stamp=stamp))
    assert receipt.json() == {"ok": True}
    assert receipt.status_code == 200
    page = client.get("/admin/fleet")
    assert page.status_code == 200
    assert "Сигнал получен" in page.text
    assert "OmniBotCRM gateway is not connected" not in page.text
    assert "Telegram ID: 456" in page.text
    assert f"https://t.me/{direct.USERNAME}?start=fleet_crm" in page.text
    assert SECRET not in page.text
    assert page.headers["Cache-Control"] == "no-store"
    for replay_stamp in (stamp, stamp - 1):
        assert sender.post(PATH, content=blob, headers=signed_raw(blob, stamp=replay_stamp)).status_code == 200
    with session_factory()() as db:
        result = direct.observation(db, now=datetime.fromtimestamp(stamp + 301, UTC))
        assert result and result.status == "Сигнал устарел"
        assert datetime.fromtimestamp(stamp, UTC).strftime("%Y-%m-%d %H:%M:%S UTC") == result.heartbeat_utc
    other = heartbeat(ident=457)
    assert sender.post(PATH, content=other, headers=signed_raw(other)).status_code == 409
    assert "Telegram ID: 456" in client.get("/admin/fleet").text


def test_everything_but_the_signed_small_heartbeat_is_rejected(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.setenv(direct.SECRET_ENV, SECRET)
    client = TestClient(server.app)
    body = heartbeat()
    for headers in (signed_raw(body, stamp=int(time.time()) - 91),
                    signed_raw(body, stamp=int(time.time()) + 91),
                    signed_raw(body, key="other"), signed_raw(body, secret="c" * 64)):
        assert client.post(PATH, content=body, headers=headers).status_code == 403
    assert client.post(PATH, content=body + b" ", headers=signed_raw(body)).status_code == 403
    for blob in (heartbeat(username="OtherBot"), heartbeat(ident=True), heartbeat(kind="order.created")):
        assert client.post(PATH, content=blob, headers=signed_raw(blob)).status_code == 422
    large = b"x" * (direct.MAX_BODY + 1)
    assert client.post(PATH, content=large, headers=signed_raw(large)).status_code == 413


def test_no_ephemeral_production_storage(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.setenv(direct.SECRET_ENV, SECRET)
    monkeypatch.setenv("RAILWAY_ENVIRONMENT_ID", "prod")
    monkeypatch.delenv("OMNI_PORTAL_DATABASE_URL", raising=False)
    body = heartbeat()
    assert TestClient(server.app).post(PATH, content=body, headers=signed_raw(body)).status_code == 404
