"""One dashboard prioritizes real sources, with explicit unknown states."""
import hashlib
import hmac
from datetime import UTC, datetime, timedelta

import httpx
from fastapi.testclient import TestClient
from test_admin_attention import support_fixture
from test_creative_content_studio import db_ready, operator, registered  # noqa: F401
from test_growth_board import add_lead
from test_growth_next_step import plan

from portal import operator_attention as ops
from portal.fleet_gateway import Observation
from portal.growth_admin import _queue_today
from server import app

LINK = "/admin/attention"
COUNTS = {"wayforpay_overdue": 3, "menu_failed_7d": 1, "gift_delivery_error": 0, "book_delivery_review": 2}


def test_combined_attention_queue_and_filters(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.setattr(ops, "configured_secret", lambda: "a" * 64)
    monkeypatch.setattr(ops, "direct_observation", lambda db: Observation(
        "food_porn", "MenuDishesForLove_bot", "Сигнал устарел",
        mini_crm_url="https://t.me/MenuDishesForLove_bot?start=fleet_crm",
    ))
    monkeypatch.setattr(ops, "fleet_observations", lambda: ([], "OmniBotCRM gateway is not connected."))
    calls = []
    monkeypatch.setattr(ops, "fetch_food_attention", lambda s: calls.append(s) or COUNTS)
    assert TestClient(app).get(LINK).status_code == 401
    visitor = registered("attentionvisitor")
    assert visitor.get(LINK).status_code == 403
    assert not calls
    client = operator(monkeypatch)
    tickets = support_fixture()
    lead = add_lead("Нужна смета")
    plan(lead, _queue_today() - timedelta(days=1), "Смета")
    response = client.get(LINK)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert "Требует внимания" in response.text and "Сигнал устарел" in response.text
    assert "Оплачено, но файлы не выданы · 3" in response.text and "Нужно сверить выдачу книги · 2" in response.text
    assert "https://t.me/MenuDishesForLove_bot?start=fleet_recovery_payments" in response.text
    assert "https://t.me/MenuDishesForLove_bot?start=fleet_recovery_menu" in response.text
    assert "Не удалось выдать подарок" not in response.text
    assert f"/support/desk/{tickets['new']}" in response.text
    assert f"/support/desk/{tickets['closed']}" not in response.text
    assert f"/support/growth?lead={lead}#lead-{lead}" in response.text
    assert "Private thread body" not in response.text and "a" * 64 not in response.text
    assert "/admin/attention" in client.get("/admin").text
    assert len(calls) == 1
    lead_page = client.get(LINK, params={"area": "leads"})
    assert f"/support/growth?lead={lead}#lead-{lead}" in lead_page.text and "выдачу книги" not in lead_page.text
    assert len(calls) == 1
    assert client.get(LINK, params={"area": "other"}).status_code == 422


def test_food_transport_signs_request_and_rejects_stale_or_unrecognized_envelopes():
    now = datetime(2026, 12, 17, 18, 0, tzinfo=UTC)
    secret = "a" * 64
    packet = {"version": 1, "bot_key": "food_porn", "generated_at": now.isoformat(), "counts": COUNTS}
    calls = []

    def fake(request):
        calls.append(str(request.url))
        assert request.method == "GET" and request.headers["X-Omni-Timestamp"] == str(int(now.timestamp()))
        material = f"{ops.DOMAIN}.{int(now.timestamp())}.GET.{ops.FOOD_PATH}".encode()
        expected = hmac.new(secret.encode(), material, hashlib.sha256).hexdigest()
        assert request.headers["X-Omni-Signature"] == expected
        return httpx.Response(200, json=packet)

    with httpx.Client(transport=httpx.MockTransport(fake)) as client:
        assert ops.fetch_food_attention(secret, now=now, client=client) == COUNTS
        packet["counts"] = {**COUNTS, "wayforpay_overdue": True}
        assert ops.fetch_food_attention(secret, now=now, client=client) is None
        packet.update(counts=COUNTS, generated_at=(now - timedelta(minutes=4)).isoformat())
        assert ops.fetch_food_attention(secret, now=now, client=client) is None
    assert set(calls) == {ops.FOOD_ORIGIN + ops.FOOD_PATH}


def test_unavailable_food_is_not_a_clean_queue(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.setattr(ops, "configured_secret", lambda: "a" * 64)
    monkeypatch.setattr(ops, "fetch_food_attention", lambda secret: None)
    response = operator(monkeypatch).get(LINK, params={"area": "delivery"})
    assert response.status_code == 200
    assert "Food_Porn: состояние выдачи неизвестно" in response.text
    assert "Нет задач" not in response.text
