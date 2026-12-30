"""No funds operations; source protection and precise observations."""
import base64
import hashlib
import hmac
import json
from datetime import UTC, datetime
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_accounting_admin import finance
from test_creative_content_studio import db_ready  # noqa: F401

from portal import reporting_stars as s
from portal.bot_finance import Source
from portal.db import session_factory
from portal.models import Customer
from portal.routes import _workspace_login_target
from server import app


def test_estimate():
    assert s.estimate("1000", "42") == Decimal("546.00")
    with pytest.raises(ValueError):
        s.estimate("NaN", "42")


def test_signed_sources():
    source = Source("food_porn", "Food", "https://example.invalid", "ab" * 32)

    def handler(req):
        assert req.method == "GET"
        assert str(req.url) == source.origin + s.STARS_PATH
        stamp = req.headers["X-Omni-Timestamp"]
        expected = hmac.new(source.read_key.encode(), f"{stamp}.GET.{s.STARS_PATH}".encode(), hashlib.sha256)
        assert hmac.compare_digest(req.headers["X-Omni-Signature"], expected.hexdigest())
        return httpx.Response(200, json={"version": 1, "bot_key": "food_porn",
            "generated_at": datetime.now(UTC).isoformat(), "balance": "25.25",
            "transactions": [{"date": 1798660000, "amount": "25.25", "direction": "in",
                "kind": "invoice_payment", "id": "redacted", "secret": "ignored"}], "truncated": False})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        report = s.read_bot(client, source)
    assert report["state"] == "ok"
    assert report["balance"] == Decimal("25.25")
    assert "secret" not in report["transactions"][0]


def test_whitebit_read_only(monkeypatch):
    monkeypatch.setenv("OMNI_WHITEBIT_READ_KEY", "key")
    monkeypatch.setenv("OMNI_WHITEBIT_READ_SECRET", "secret")
    seen = []

    def handler(req):
        assert req.url.host == "whitebit.com"
        assert req.method == "POST"
        assert req.url.path in (s.BALANCE, s.HISTORY)
        payload = req.headers["X-TXC-PAYLOAD"].encode()
        assert base64.b64decode(payload) == req.content
        assert req.headers["X-TXC-SIGNATURE"] == hmac.new(b"secret", payload, hashlib.sha512).hexdigest()
        body = json.loads(req.content)
        assert body["request"] == req.url.path
        seen.append(body["nonce"])
        if req.url.path == s.BALANCE:
            return httpx.Response(200, json={"UAH": {"main_balance": "12.34"}})
        return httpx.Response(201, json={"total": 1, "records": [
            {"createdAt": 1798660000, "ticker": body["ticker"], "method": body["transactionMethod"],
             "amount": "12.34", "fee": "0.1", "status": 3, "transaction_id": "opaque",
             "address": "private-address", "memo": "private-memo"}]})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        report = s.read_whitebit(client)
        with pytest.raises(ValueError):
            s.wb_read(client, "/api/v4/main-account/withdraw", "key", "secret")
    assert report["balances"]["UAH"] == Decimal("12.34")
    assert report["balances"]["TON"] is None
    assert len(report["history"]) == 2
    assert "private-address" not in repr(report)
    assert seen == sorted(set(seen))


def test_dashboard(db_ready, monkeypatch):  # noqa: F811
    from portal import reporting_stars_routes as routes

    called = []
    def fake_read(flag):
        called.append(flag)
        return [], {"state": "not_configured"}
    monkeypatch.setattr(routes, "read", fake_read)
    guest = TestClient(app)
    assert guest.get(routes.PATH, follow_redirects=False).status_code == 303
    client = finance(monkeypatch)
    assert client.get(routes.PATH).status_code == 403
    with session_factory()() as db:
        uid = db.scalar(select(Customer.id).where(Customer.username == 'creativeowner'))
    monkeypatch.setenv('OMNI_NEXUS_OWNER_ID', uid)
    assert client.get(routes.PATH).status_code == 200
    assert not called
    response = client.get(routes.PATH + "?refresh=1&usd_uah=42")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    assert "WhiteBIT не подключён" in response.text
    assert called == [True]
    assert client.get(routes.PATH + "?usd_uah=NaN").status_code == 422
    assert client.post(routes.PATH).status_code == 405


def test_stars_login_restores_exact_protected_page(db_ready, monkeypatch):  # noqa: F811
    finance(monkeypatch)
    with session_factory()() as db:
        uid = db.scalar(select(Customer.id).where(Customer.username == "creativeowner"))
    monkeypatch.setenv("OMNI_NEXUS_OWNER_ID", uid)
    paths = (
        "/admin/reports/stars",
        "/admin/fleet/food_porn/passport/stars",
        "/admin/fleet/numerologicsbot/passport/stars",
    )
    for path in paths:
        guest = TestClient(app)
        challenge = guest.get(path + "?refresh=1&next=https://bad.invalid", follow_redirects=False)
        assert challenge.status_code == 303
        assert challenge.headers["location"] == "/account/login?next=" + path
        form = guest.get(challenge.headers["location"])
        assert form.status_code == 200
        assert f'name="next" value="{path}"' in form.text
        result = guest.post("/account/login", follow_redirects=False, data={
            "csrf_token": guest.cookies["omni_portal_csrf"], "login": "creativeowner",
            "password": "Strong-Password-2026", "next": path,
        })
        assert result.status_code == 303
        assert result.headers["location"] == path
        assert guest.get(path).status_code == 200
        assert _workspace_login_target(path + "?next=https://bad.invalid") == ""
    assert _workspace_login_target("/admin/fleet/unknown/passport/stars") == ""
    assert _workspace_login_target("https://bad.invalid") == ""
    assert TestClient(app).post(paths[1], follow_redirects=False).status_code == 401


@pytest.mark.parametrize(("status", "code", "expected"), [
    (401, 3, "IP сервера не разрешён"),
    (412, 2, "Ключ неактивен"),
    (403, 99, "Доступ запрещён"),
    (429, 0, "nonce"),
    (500, 5, "временно недоступен"),
])
def test_whitebit_diagnostics_are_bounded(monkeypatch, status, code, expected):
    monkeypatch.setenv("OMNI_WHITEBIT_READ_KEY", "key")
    monkeypatch.setenv("OMNI_WHITEBIT_READ_SECRET", "secret")
    with httpx.Client(transport=httpx.MockTransport(
        lambda _: httpx.Response(status, json={"code": code, "message": "SENSITIVE SERVER CONTENT"})
    )) as client:
        result = s.read_whitebit(client)
    assert result["state"] == "unavailable"
    assert expected in result["diagnostic"]
    assert "SENSITIVE SERVER CONTENT" not in repr(result)
    assert f"HTTP {status}" in result["diagnostic"]


def test_whitebit_timeout_is_not_zero_balance(monkeypatch):
    monkeypatch.setenv("OMNI_WHITEBIT_READ_KEY", "key")
    monkeypatch.setenv("OMNI_WHITEBIT_READ_SECRET", "secret")
    def fail(_):
        raise httpx.ConnectTimeout("secret exception")
    with httpx.Client(transport=httpx.MockTransport(fail)) as client:
        result = s.read_whitebit(client)
    assert result["state"] == "unavailable" and "balances" not in result
    assert "Истекло время" in result["diagnostic"]
    assert "secret" not in repr(result)
