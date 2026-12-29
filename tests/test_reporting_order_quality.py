import io
import json
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select
from test_creative_content_studio import db_ready, operator  # noqa: F401

from portal import reporting_order_quality as quality
from portal.db import session_factory
from portal.models import Customer
from server import app

PATH = "/admin/reports/order-quality"


def order(i, **changes):
    return {"reference": f"{i:024x}", "created_day": "2026-01-10", "product": "menu", "payment": "uah",
            "ready_evidence": True, "delivery": "confirmed", "problem": "none", "retries": 0,
            "paid_age_seconds": 36000, "payment_to_delivery_seconds": 600} | changes


def evidence(rows, signals=None, registration=None):
    return quality.Evidence.model_validate_json(json.dumps({
        "version": 1, "product": "food_porn", "from_day": "2026-01-01", "through_day": "2026-01-31",
        "generated_at": datetime.now(UTC).isoformat(), "rows": rows, "signals": signals or [],
        "registration": registration or {"new": 4, "with_order": 3, "paid": 2, "delivered": 1},
    }))


def test_funnel_is_nested_and_unknowns_stay_unknown():
    payload = evidence([
        order(1),
        order(2, delivery="no_evidence", payment_to_delivery_seconds=None, retries=1),
        order(3, product="legacy_gift", delivery="no_evidence", payment_to_delivery_seconds=None,
              ready_evidence=False, retries=None),
        order(4, payment="unverified", paid_age_seconds=None, payment_to_delivery_seconds=None,
              ready_evidence=False, delivery="no_evidence", problem="production_failure"),
    ], [{"day": "2026-01-10", "event": "start", "count": 19}])
    tables, cards, funnel = quality.summarize(payload)
    assert [count for _, count in funnel] == [4, 3, 2, 1]
    assert tables[1].rows[0][1:3] == (19, 1) and tables[1].rows[1][1] is None
    assert cards[0]["orders"] == 3 and cards[0]["paid"] == 2
    assert cards[0]["ready"] == 2 and cards[0]["delivered"] == 1
    assert cards[0]["late"] == 1 and cards[0]["sample"] == 1 and cards[0]["p50"] == Decimal("0.17")
    assert next(c for c in cards if "старые" in c["name"])["late"] == 0
    assert len(tables[3].rows) == 2
    assert quality.quantile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 90) == 9


def test_invalid_receipts_and_duplicate_signals_rejected():
    with pytest.raises(ValueError):
        evidence([order(1, delivery="no_evidence")])
    with pytest.raises(ValueError):
        evidence([order(1), order(1)])
    with pytest.raises(ValueError):
        evidence([], [{"day": "2026-01-10", "event": "start", "count": 1}] * 2)
    with pytest.raises(ValueError):
        evidence([], registration={"new": 1, "with_order": 2, "paid": 1, "delivered": 1})


def test_private_route_and_export(db_ready, monkeypatch):  # noqa: F811
    guest = TestClient(app)
    assert guest.get(PATH, follow_redirects=False).status_code == 303
    client = operator(monkeypatch)
    assert client.get(PATH).status_code == 403
    with session_factory()() as db:
        user_id = db.scalar(select(Customer.id).where(Customer.username == "creativeowner"))
    monkeypatch.setenv("OMNI_FINANCE_OPERATOR_IDS", user_id)
    calls = []
    def read(period):
        calls.append(period)
        return evidence([order(1)])
    monkeypatch.setattr("portal.reporting_order_quality_routes.read", read)
    assert client.get(PATH).status_code == 200 and not calls
    query = "?first=2026-01-01&last=2026-01-31&run=1"
    resp = client.get(PATH + query)
    assert resp.status_code == 200 and resp.headers["cache-control"] == "private, no-store"
    assert "От регистрации до отправки" in resp.text and "Очередь внимания" in resp.text
    xlsx = client.get(PATH + query + "&format=xlsx")
    assert xlsx.status_code == 200 and len(calls) == 2
    assert any(c.value == 0.17 for sheet in load_workbook(io.BytesIO(xlsx.content)) for row in sheet for c in row)
    assert client.get(PATH + "?first=2026-01-01&last=2026-12-01&run=1").status_code == 422
    assert len(calls) == 2


def test_quality_browser(db_ready, monkeypatch):  # noqa: F811
    import os
    import socket
    import time
    from threading import Thread

    import uvicorn

    chrome = os.getenv("OMNI_TEST_CHROMIUM")
    if not chrome and os.getenv("OMNI_REQUIRE_WEB_BROWSER") != "1":
        pytest.skip("Browser not requested")
    browser_api = pytest.importorskip("playwright.sync_api")
    client = operator(monkeypatch)
    with session_factory()() as db:
        user_id = db.scalar(select(Customer.id).where(Customer.username == "creativeowner"))
    monkeypatch.setenv("OMNI_FINANCE_OPERATOR_IDS", user_id)
    monkeypatch.setattr("portal.reporting_order_quality_routes.read",
                        lambda _: evidence([order(1), order(2, delivery="no_evidence", payment_to_delivery_seconds=None)]))
    with socket.socket() as listener, browser_api.sync_playwright() as playwright:
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="warning"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and time.monotonic() < deadline:
                time.sleep(.02)
            assert server.started
            with playwright.chromium.launch(executable_path=chrome or playwright.chromium.executable_path) as browser:
                page = browser.new_page(viewport={"width": 360, "height": 780})
                page.context.add_cookies([{"name": k, "value": v, "url": origin} for k, v in client.cookies.items()])
                page.goto(origin + PATH)
                assert page.get_by_role("heading", name="Качество заказов").is_visible()
                page.locator('input[name="first"]').fill("2026-01-01")
                page.locator('input[name="last"]').fill("2026-01-31")
                page.get_by_role("button", name="Проверить качество").click()
                page.get_by_text("Очередь внимания", exact=True).wait_for(state="visible", timeout=10000)
                assert page.get_by_text("Очередь внимания", exact=True).is_visible()
                assert page.locator(".rc-quality-funnel progress").count() == 4
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.set_viewport_size({"width": 1440, "height": 900})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        finally:
            server.should_exit = True
            thread.join(5)
