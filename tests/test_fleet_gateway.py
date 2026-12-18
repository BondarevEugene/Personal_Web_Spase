"""Portal-side operator permissions and trustworthy runtime status display."""

import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from test_creative_content_studio import db_ready, operator, registered  # noqa: F401

from portal.fleet_gateway import Connection, configuration, fetch_observation
from server import app

BOT = Connection("food_porn", "TestKitchen_bot", 123456789, "f" * 64)
ORIGIN = "https://registry.example"
NOW = datetime(2026, 12, 15, 2, 0, tzinfo=UTC)


def response(**updates):
    return {"bot_key": BOT.key, "telegram_bot_id": BOT.expected_id,
            "telegram_username": BOT.username.lower(), "last_heartbeat_at": NOW.isoformat(),
            "swarm_name": "Kitchen", **updates}


def test_fleet_view_only_uses_pinned_identity_and_signed_serialized_path():
    def mock(req):
        stamp = req.headers["X-Timestamp"]
        path = "/api/v1/bots/food_porn/fleet-status"
        assert req.url.path == path
        expected = hmac.new(BOT.read_key.encode(), f"{stamp}.GET.{path}".encode(), hashlib.sha256).hexdigest()
        assert req.headers["X-Signature"] == expected
        return httpx.Response(200, json=response(mini_crm_url="https://wrong.example"))

    with httpx.Client(transport=httpx.MockTransport(mock)) as client:
        view = fetch_observation(client, ORIGIN, BOT, now=NOW)
        stale = fetch_observation(client, ORIGIN, BOT, now=NOW + timedelta(minutes=6))
    assert view.status == "Signal received" and view.swarm == "Kitchen"
    assert view.mini_crm_url == "https://t.me/TestKitchen_bot?start=fleet_crm"
    assert stale.status == "Signal stale"


def test_fleet_view_fails_closed_for_mismatched_or_unsigned_identity():
    cases = [
        (response(telegram_bot_id=99), "Identity mismatch"),
        (response(telegram_username="Other_bot"), "Identity mismatch"),
        (response(last_heartbeat_at=None), "Waiting for first verified signal"),
        (response(last_heartbeat_at="invalid"), "OmniBotCRM unavailable"),
    ]
    for data, expected in cases:
        with httpx.Client(transport=httpx.MockTransport(lambda req, body=data: httpx.Response(200, json=body))) as client:
            result = fetch_observation(client, ORIGIN, BOT, now=NOW)
            assert result.status == expected and not result.mini_crm_url


@pytest.mark.usefixtures("db_ready")
def test_fleet_operator_page_keeps_existing_access_boundary(monkeypatch):
    from portal.fleet_gateway import Observation
    from routers import admin

    def observed():
        return [Observation(BOT.key, BOT.username, "Signal received", BOT.expected_id,
                            "2026-12-15 02:00:00 UTC", "Kitchen", "https://t.me/TestKitchen_bot?start=fleet_crm")], ""

    monkeypatch.setattr(admin, "fleet_observations", observed)
    user = registered("fleetvisitor")
    assert user.get("/admin/fleet").status_code == 403
    result = operator(monkeypatch).get("/admin/fleet")
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    for needle in ("123456789", "Kitchen", "Signal received", "Только наблюдение"):
        assert needle in result.text
    assert "start=fleet_crm" not in result.text


def test_config_is_opt_in_and_contains_no_user_supplied_origins(monkeypatch):
    monkeypatch.delenv("OMNI_FLEET_CRM_ORIGIN", raising=False)
    monkeypatch.delenv("OMNI_FLEET_CONNECTIONS", raising=False)
    assert configuration() == ("", ())
    monkeypatch.setenv("OMNI_FLEET_CRM_ORIGIN", ORIGIN)
    monkeypatch.setenv("OMNI_FLEET_CONNECTIONS", json.dumps([{
        "bot_key": BOT.key, "username": BOT.username, "telegram_id": BOT.expected_id, "read_key": BOT.read_key,
    }]))
    assert configuration() == (ORIGIN, (BOT,))


@pytest.mark.usefixtures("db_ready")
def test_admin_center_groups_existing_actions_without_broadening_access(monkeypatch):
    assert TestClient(app).get("/admin").status_code == 401
    visitor = registered("adminvisitor")
    assert visitor.get("/admin").status_code == 403
    result = operator(monkeypatch).get("/admin")
    assert result.status_code == 200
    assert result.headers["cache-control"] == "no-store"
    assert result.headers["x-robots-tag"] == "noindex"
    for label in ("Требует внимания", "Сигналы ботов", "Данные платформы", "Инструменты"):
        assert label in result.text
    for href in ("/support/growth", "/support/creative", "/admin/fleet", "/dashboard"):
        assert f'href="{href}"' in result.text
