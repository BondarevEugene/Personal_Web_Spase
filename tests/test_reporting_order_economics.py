import io
import json
from datetime import UTC, datetime
from decimal import Decimal

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select
from test_creative_content_studio import db_ready, operator  # noqa: F401

from portal import reporting_order_economics as econ
from portal.db import session_factory
from portal.models import Customer
from portal.reporting_schema import parse_period
from server import app

PATH = "/admin/reports/order-economics"


def order(i, **changes):
    return {"reference": f"{i:024x}", "created_day": "2026-01-10", "product": "menu", "state": "completed",
                "payment": "uah", "gross_uah": "120.00", "stars": None, "estimated_usd": "1.25", "estimated_uah": "50.00",
                "confirmed_usd": None, "operations": 3, "duplicate_logs": 0, "unidentified_logs": 0,
                "writer_retries": None, "unreconciled_jobs": None} | changes


def evidence(rows):
    return econ.Evidence.model_validate_json(json.dumps({"version": 1, "product": "food_porn", "from_day": "2026-01-01",
        "through_day": "2026-01-31", "generated_at": datetime.now(UTC).isoformat(), "rows": rows}))


def test_contribution_and_pessimistic_price_scenario():
    rows = [order(i, estimated_uah=str(50+i)) for i in range(1, 6)]
    rows.append(order(6, state="failed", payment="unverified", gross_uah=None))
    rows.append(order(7, product="little_legend", confirmed_usd="6.50", estimated_usd=None,
                      estimated_uah=None, writer_retries=1, unreconciled_jobs=2))
    rows.append(order(8, payment="stars", gross_uah=None, stars=20))
    tables = econ.result_tables(evidence(rows), econ.price_scenario("5", "10", "30"))
    product, *rest = tables[0].rows[0]
    assert product == "Меню" and rest[:3] == [7, 6, 7]
    assert rest[7] == Decimal("50.00")
    assert tables[0].rows[-1][7] == Decimal("6.50")
    assert tables[-1].rows[0][-1] == Decimal("100.00")
    assert tables[-1].rows[-1][-1] is None
    assert econ.direct_contribution(evidence(rows).rows[6]) is None
    assert econ.direct_contribution(evidence(rows).rows[7]) is None


def test_missing_cost_invalid_scenario_and_duplicate_order():
    import pytest
    with pytest.raises(ValueError):
        econ.price_scenario("10", "", "30")
    with pytest.raises(ValueError):
        econ.price_scenario("50", "10", "50")
    with pytest.raises(ValueError):
        evidence([order(1), order(1)])
    with pytest.raises(ValueError):
        evidence([order(1, gross_uah="NaN")])
    result = econ.result_tables(evidence([order(1, estimated_usd=None, estimated_uah=None)]), None)
    assert result[2].rows[0][-2:] == (None, None)


def test_route_finance_role_export_and_no_fetch_until_requested(db_ready, monkeypatch):  # noqa: F811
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
    monkeypatch.setattr("portal.reporting_order_economics_routes.read", read)
    assert client.get(PATH).status_code == 200 and not calls
    query = "?first=2026-01-01&last=2026-01-31&run=1"
    result = client.get(PATH + query)
    assert result.status_code == 200
    assert "Экономика продуктов" in result.text and "Вклад до комиссий" in result.text
    assert result.headers["cache-control"] == "private, no-store"
    assert len(calls) == 1 and calls[0].first == parse_period("2026-01-01", "2026-01-31").first
    xlsx = client.get(PATH + query + "&format=xlsx")
    assert xlsx.status_code == 200
    workbook = load_workbook(io.BytesIO(xlsx.content))
    assert any(c.value == 120 for sheet in workbook for row in sheet for c in row)
    assert client.get(PATH + query + "&fee=100&other=0&margin=0").status_code == 422
    assert len(calls) == 2


def test_order_economics_browser(db_ready, monkeypatch):  # noqa: F811
    import os
    import socket
    import time
    from threading import Thread

    import pytest
    import uvicorn

    chrome = os.getenv("OMNI_TEST_CHROMIUM")
    if not chrome and os.getenv("OMNI_REQUIRE_WEB_BROWSER") != "1":
        pytest.skip("Browser not requested")
    browser_api = pytest.importorskip("playwright.sync_api")
    client = operator(monkeypatch)
    with session_factory()() as db:
        user_id = db.scalar(select(Customer.id).where(Customer.username == "creativeowner"))
    monkeypatch.setenv("OMNI_FINANCE_OPERATOR_IDS", user_id)
    monkeypatch.setattr("portal.reporting_order_economics_routes.read", lambda _: evidence([order(i) for i in range(1, 6)]))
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
                assert page.get_by_role("heading", name="Экономика заказов").is_visible()
                page.locator('input[name="first"]').fill("2026-01-01")
                page.locator('input[name="last"]').fill("2026-01-31")
                page.locator('input[name="fee"]').fill("5")
                page.locator('input[name="other"]').fill("10")
                page.locator('input[name="margin"]').fill("30")
                page.get_by_role("button", name="Рассчитать").click()
                assert page.get_by_text("Сценарная нижняя цена", exact=True).is_visible()
                assert page.locator(".rc-economics-card progress").count() == 1
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.set_viewport_size({"width": 1440, "height": 900})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        finally:
            server.should_exit = True
            thread.join(5)
