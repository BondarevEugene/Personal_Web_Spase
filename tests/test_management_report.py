"""Operator-only dashboard: operations and finance stay independently scoped."""

import hmac
import os
import socket
import time
from datetime import UTC, datetime
from pathlib import Path
from threading import Thread

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from test_admin_attention import support_fixture
from test_creative_content_studio import db_ready, operator, registered  # noqa: F401
from test_growth_board import add_lead

from portal import bot_finance_view
from portal import management_report as report
from portal.bot_finance import Period
from routers import admin
from server import app

URL = "/admin/management"
SECRET = "a" * 64


def fixture_data(now):
    menu = dict.fromkeys(report.FIELDS, 0)
    menu.update(created=12, draft=2, commercial=10, converted=3, paid_cash=2, paid_stars=1)
    gift = dict.fromkeys(report.FIELDS, 0)
    gift.update(created=4, commercial=4, converted=3, paid_cash=4)
    return {
        "seen": now, "current": {"menu": menu, "gift": gift},
        "previous": {"menu": {**menu, "converted": 4}, "gift": gift},
        "backlog": {"wait_payment": 9, "production": 3, "print": 0, "failed": 1},
        "incidents": dict(zip(report.FOOD_LABELS, (2, 0, 0, 1), strict=True)),
    }


def test_transport_preserves_cohort_and_rejects_invalid_packet():
    now = datetime.now(UTC)
    data = fixture_data(now)
    data = {k: v for k, v in data.items() if k != "seen"}
    packet = {**data, "generated_at": now.isoformat(), "bot_key": "food_porn", "version": 1, "days": 7}

    def respond(request):
        assert str(request.url) == report.FOOD_ORIGIN + report.PATH + "/7"
        stamp = str(int(now.timestamp()))
        expected = hmac.digest(SECRET.encode(), f"{report.DOMAIN}.{stamp}.GET.{report.PATH}/7".encode(), "sha256").hex()
        assert request.headers["X-Omni-Signature"] == expected
        return httpx.Response(200, json=packet)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = report.fetch_operations(SECRET, 7, now=now, client=client)
        assert report.totals(result)["current"]["converted"] == 6
        assert report.conversion(report.totals(result)["current"]) == 42.9
        assert report.conversion({"commercial": 0, "converted": 0}) is None
        packet["days"] = 30
        assert report.fetch_operations(SECRET, 7, now=now, client=client) is None
        packet["days"] = 7
        packet["current"]["menu"]["converted"] = 100
        assert report.fetch_operations(SECRET, 7, now=now, client=client) is None


def report_setup(monkeypatch):
    monkeypatch.setattr(admin.attention, "configured_secret", lambda: SECRET)
    monkeypatch.setattr(report, "fetch_operations", lambda _, days, *, now: fixture_data(now))
    owner = operator(monkeypatch)
    monkeypatch.setattr(admin, "finance_operator_ids", set)
    return owner


def test_dashboard_requires_operator_and_finance_permission(db_ready, monkeypatch):  # noqa: F811
    owner = report_setup(monkeypatch)
    calls = []
    statement = bot_finance_view.Statement((("Выручка", "77 000", "main"),), "", "35", (("USD", "21"),), None)
    monkeypatch.setattr(report, "finance_summary", lambda d: (
        calls.append(d) or statement, "Проверено", Period(kind="month", index=d.month, year=d.year),
    ))
    assert TestClient(app).get(URL).status_code == 401
    assert registered("attentionvisitor").get(URL).status_code == 403
    support_fixture()
    add_lead("Приватная тема заявки")
    result = owner.get(URL + "?days=7")
    assert result.status_code == 200, result.text
    assert result.headers["cache-control"] == "private, no-store"
    assert "Заказы, оплаты и конверсия" in result.text and "42.9%" in result.text
    assert "Без ответа более 24 ч" in result.text and "Приватная тема заявки" not in result.text
    assert not calls and "77 000" not in result.text
    assert owner.get(URL + "?days=10").status_code == 422

    # This override stands in for a separate existing finance operator allowlist.
    original = admin.require_operator
    monkeypatch.setattr(admin, "finance_operator_ids", lambda: allowed)
    allowed = set()

    def operator_and_grant(request, db):
        principal = original(request, db)
        allowed.add(principal.id.lower())
        return principal

    monkeypatch.setattr(admin, "require_operator", operator_and_grant)
    result = owner.get(URL)
    assert result.status_code == 200 and "77 000 грн" in result.text and "35 Stars" in result.text
    assert len(calls) == 1


def test_unknown_source_preserves_support_and_never_reports_zero(db_ready, monkeypatch):  # noqa: F811
    owner = report_setup(monkeypatch)
    monkeypatch.setattr(report, "fetch_operations", lambda *_, **__: None)
    response = owner.get(URL)
    assert response.status_code == 200
    assert "не вернул свежие данные" in response.text
    assert "Обращения и заявки" in response.text
    assert "Показатели временно недоступны" in response.text


def test_dashboard_mobile_width_and_period_filter(db_ready, monkeypatch):  # noqa: F811
    owner = report_setup(monkeypatch)
    registered("attentionvisitor")
    support_fixture()
    browser_api = pytest.importorskip("playwright.sync_api")
    with socket.socket() as listener, browser_api.sync_playwright() as playwright:
        chromium = os.getenv("OMNI_TEST_CHROMIUM") or playwright.chromium.executable_path
        if not Path(chromium).exists():
            if os.getenv("OMNI_REQUIRE_WEB_BROWSER"):
                pytest.fail("Chromium required")
            pytest.skip("Chromium unavailable")
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="warning"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 6
            while not server.started and time.monotonic() < deadline:
                time.sleep(.02)
            assert server.started
            with playwright.chromium.launch(executable_path=chromium) as browser:
                page = browser.new_page(viewport={"width": 360, "height": 780})
                page.context.add_cookies([{"name": k, "value": v, "url": origin} for k, v in owner.cookies.items()])
                page.goto(origin + "/admin")
                page.get_by_role("link", name="Управленческий отчёт").click()
                page.get_by_role("link", name="7 дней", exact=True).click()
                page.wait_for_url("**/admin/management?days=7")
                browser_api.expect(page.get_by_role("heading", name="Короткая сводка")).to_be_visible()
                browser_api.expect(page.get_by_role("link", name="7 дней", exact=True)).to_have_attribute("aria-current", "page")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                if path := os.environ.get("OMNI_MANAGEMENT_SCREENSHOT"):
                    page.screenshot(path=path, full_page=True)
        finally:
            server.should_exit = True
            thread.join(5)
