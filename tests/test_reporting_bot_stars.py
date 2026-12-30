"""Independent per-bot settings and no WhiteBIT account data exposure."""
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import select
from test_accounting_admin import finance
from test_creative_content_studio import csrf, db_ready  # noqa: F401

from portal import reporting_bot_stars_routes as routes
from portal.bot_finance import Source
from portal.db import session_factory
from portal.models import Customer
from portal.stars_settings import StarsScenario, defaults, quote
from server import app

FOOD = "/admin/fleet/food_porn/passport/stars"
NUM = "/admin/fleet/numerologicsbot/passport/stars"


def test_quote():
    settings = defaults()
    assert quote(Decimal(1000), settings) is None
    settings.usd_uah = Decimal(42)
    assert quote(Decimal(1000), settings) == {
        "gross": Decimal("546.00"), "fee": None, "net": None}
    settings.fee_pct = Decimal(1)
    settings.fixed_uah = Decimal(5)
    assert quote(Decimal(1000), settings) == {
        "gross": Decimal("546.00"), "fee": Decimal("10.46"), "net": Decimal("535.54")}


def test_isolated_profiles(db_ready, monkeypatch):  # noqa: F811
    guest = TestClient(app)
    assert guest.get(FOOD, follow_redirects=False).status_code in (401, 303)
    client = finance(monkeypatch)
    assert client.get(FOOD).status_code == 403
    with session_factory()() as db:
        uid = db.scalar(select(Customer.id).where(Customer.username == "creativeowner"))
    monkeypatch.setenv("OMNI_NEXUS_OWNER_ID", uid)
    assert client.get(FOOD).status_code == 200
    assert client.get(NUM).status_code == 200
    assert client.get("/admin/fleet/unknown/passport/stars").status_code == 404
    payload = {"reward_usd": "0.013", "usd_uah": "42", "fee_pct": "1",
               "fixed_uah": "5", "target_stars": "1000"}
    assert client.post(FOOD, data=payload).status_code == 403
    response = client.post(FOOD, data={**payload, "csrf_token": csrf(client, FOOD)}, follow_redirects=False)
    assert response.status_code == 303, response.text
    with session_factory()() as db:
        assert db.get(StarsScenario, "food_porn").usd_uah == Decimal(42)
        assert db.get(StarsScenario, "numerologicsbot") is None
    assert "535.54" in client.get(FOOD + "?amount=1000").text
    assert "535.54" not in client.get(NUM + "?amount=1000").text
    calls = []
    monkeypatch.setattr(routes, "source_configuration", lambda: (
        Source("food_porn", "Food", "https://food.invalid", "a"*64),
        Source("numerologicsbot", "Num", "https://num.invalid", "b"*64),
    ))
    def read(client, source):
        calls.append(source.bot_key)
        return {"state": "unavailable"}
    monkeypatch.setattr(routes, "read_bot", read)
    assert client.get(NUM + "?refresh=1").status_code == 200
    assert calls == ["numerologicsbot"]
    assert client.get(FOOD + "?refresh=1").status_code == 200
    assert calls == ["numerologicsbot", "food_porn"]
    assert client.post(FOOD, data={**payload, "fee_pct": "101", "csrf_token": csrf(client, FOOD)}).status_code == 422
