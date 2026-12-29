"""Cash forecasting preserves source boundaries, authorization and exact cents."""

import io
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import func, select
from test_accounting_admin import book, finance
from test_creative_content_studio import csrf, db_ready, operator  # noqa: F401

from portal.accounting_register import AccountingOperation, local_today
from portal.db import session_factory
from portal.models import uuid
from portal.reporting_treasury import CashAccount, CashPlan, CashSnapshot, forecast
from server import app

PATH = "/admin/reports/treasury"


def plan(today, direction, minor, offset=0, state="open", actual=None, actual_offset=0):
    return CashPlan(
        direction=direction,
        amount_minor=minor,
        due=today + timedelta(days=offset),
        state=state,
        actual_minor=actual,
        actual_day=today + timedelta(days=actual_offset)
        if actual is not None
        else None,
    )


@pytest.mark.parametrize("horizon", [30, 60, 90])
def test_forecast(horizon):
    today = date(2026, 12, 29)
    snap = CashSnapshot(day=today - timedelta(days=2), amount_minor=10000)
    records = [
        plan(today, "in", 99999, -1),  # overdue receipt excluded
        plan(today, "out", 3000, -5),  # overdue payable on today
        plan(today, "in", 8000, 1),
        plan(today, "out", 17000, 2),
        plan(today, "out", 2000, state="settled", actual=1900, actual_offset=-1),
        plan(
            today, "in", 500000, state="settled", actual=500000, actual_offset=-2
        ),  # already in snapshot
        plan(today, "out", 999999, state="cancelled"),
        plan(today, "out", 999999, horizon),
    ]
    result = forecast(snap, records, today, horizon)
    assert len(result.days) == horizon
    assert result.observed == 8100
    assert result.days[0].base == 5100
    assert result.days[1].base == 13100 and result.days[1].stress == 5100
    assert result.days[2].base == -3900 and result.days[2].stress == -11900
    assert result.minimum == -3900 and result.minimum_stress == -11900
    assert result.first_gap == today + timedelta(days=2)
    assert len(result.overdue) == 2
    unknown = forecast(None, records, today, horizon)
    assert unknown.observed is None and unknown.first_gap is None
    assert unknown.days[0].outgoing == 3000 and unknown.days[0].base is None


def submit(client, path, **values):
    return client.post(
        path, data={"csrf_token": csrf(client, PATH), **values}, follow_redirects=False
    )


def account(client, bid, currency="UAH", label="Основной"):
    response = submit(
        client, PATH + "/accounts", book=bid, label=label, currency=currency
    )
    assert response.status_code == 303, response.text
    return response.headers["location"].split("account=")[1]


def snapshot(client, aid, amount="100", day=None, request_id=None, confirmed="yes"):
    return submit(
        client,
        f"{PATH}/{aid}/snapshot",
        day=str(day or local_today() - timedelta(days=1)),
        amount=amount,
        proof="BANK-01",
        request_id=request_id or uuid(),
        confirmed=confirmed,
    )


def add(
    client, aid, reference, amount="150", direction="out", due=None, request_id=None
):
    pid = request_id or uuid()
    response = submit(
        client,
        f"{PATH}/{aid}/plans",
        direction=direction,
        due=str(due or local_today()),
        amount=amount,
        category="Хостинг и API",
        label="Railway",
        reference=reference,
        request_id=pid,
    )
    return response, pid


def settle(client, aid, pid, reference="BANK-MOVEMENT", amount="145", **more):
    data = {
        "action": "settled",
        "confirmed": "yes",
        "day": str(local_today()),
        "amount": amount,
        "reference": reference,
        "note": "Полная оплата",
        **more,
    }
    return submit(client, f"{PATH}/{aid}/plans/{pid}/resolve", **data)


def test_security_and_workflow(db_ready, monkeypatch):  # noqa: F811
    guest = TestClient(app)
    assert guest.get(PATH, follow_redirects=False).status_code == 303
    assert guest.get(PATH + "?export=xlsx").status_code == 401
    assert guest.post(PATH + "/accounts").status_code == 401
    client = operator(monkeypatch)
    assert client.get(PATH).status_code == 403
    with session_factory()() as db:
        from portal.models import Customer

        user = db.scalar(select(Customer).where(Customer.username == "creativeowner"))
    monkeypatch.setenv("OMNI_FINANCE_OPERATOR_IDS", user.id)
    bid = book(client)
    assert (
        submit(
            client, PATH + "/accounts", book=bid, label="Stars", currency="XTR"
        ).status_code
        == 422
    )
    aid = account(client, bid)
    other = account(client, bid, "USD")
    assert client.get(PATH + "?account=" + aid).status_code == 200
    assert "Неизвестен остаток" in client.get(PATH + "?account=" + aid).text
    assert (
        client.post(f"{PATH}/{aid}/snapshot", data={"csrf_token": "wrong"}).status_code
        == 403
    )
    assert snapshot(client, aid, day=local_today()).status_code == 422
    assert snapshot(client, aid, confirmed="no").status_code == 422
    sid = uuid()
    assert snapshot(client, aid, request_id=sid).status_code == 303
    assert snapshot(client, aid, request_id=sid).status_code == 409
    assert (
        snapshot(client, aid, day=local_today() - timedelta(days=2)).status_code == 409
    )
    assert snapshot(client, aid, amount="1.001").status_code == 422
    first, pid = add(client, aid, "PLAN1")
    assert first.status_code == 303
    assert add(client, aid, "PLAN1")[0].status_code == 409
    assert add(client, aid, "NEG", amount="-1")[0].status_code == 422
    assert add(client, other, "OTHER", amount="99999")[0].status_code == 303
    response = client.get(PATH + "?account=" + aid + "&horizon=90")
    assert response.status_code == 200 and "Кассовый разрыв по плану" in response.text
    assert response.headers["cache-control"] == "private, no-store"
    assert "99\u202f999" not in response.text
    assert settle(client, other, pid).status_code == 404
    assert settle(client, aid, pid).status_code == 303
    assert settle(client, aid, pid).status_code == 409
    second, pid2 = add(client, aid, "PLAN2", amount="20", direction="in")
    assert second.status_code == 303
    assert settle(client, aid, pid2).status_code == 409
    assert (
        submit(
            client,
            f"{PATH}/{aid}/plans/{pid2}/resolve",
            action="cancelled",
            confirmed="yes",
            note="Отмена",
        ).status_code
        == 303
    )
    assert "−" in response.text
    csv = client.get(PATH + "?account=" + aid + "&export=csv")
    assert csv.status_code == 200 and "PLAN1".casefold() in csv.content.decode(
        "utf-8-sig"
    )
    wb = load_workbook(
        io.BytesIO(client.get(PATH + "?account=" + aid + "&export=xlsx").content)
    )
    assert len(wb.sheetnames) == 4
    assert not any(c.data_type == "f" for ws in wb for row in ws for c in row)
    with session_factory()() as db:
        assert db.scalar(select(func.count()).select_from(AccountingOperation)) == 0
        assert db.scalar(select(func.count()).select_from(CashAccount)) == 2
        assert db.get(CashPlan, pid).actual_minor == 14500
        assert db.get(CashPlan, pid2).state == "cancelled"
    monkeypatch.delenv("OMNI_FINANCE_OPERATOR_IDS")
    assert client.get(PATH + "?account=" + aid + "&export=xlsx").status_code == 403


def test_treasury_browser(db_ready, monkeypatch):  # noqa: F811
    import os
    import socket
    import time
    from threading import Thread

    import uvicorn

    chrome = os.getenv("OMNI_TEST_CHROMIUM")
    if not chrome and os.getenv("OMNI_REQUIRE_WEB_BROWSER") != "1":
        pytest.skip("Browser not requested")
    browser_api = pytest.importorskip("playwright.sync_api")
    client = finance(monkeypatch)
    aid = account(client, book(client))
    assert snapshot(client, aid).status_code == 303
    assert add(client, aid, "PLAN")[0].status_code == 303
    with socket.socket() as listener, browser_api.sync_playwright() as playwright:
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(
            uvicorn.Config(app, lifespan="off", log_level="warning")
        )
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and time.monotonic() < deadline:
                time.sleep(0.02)
            assert server.started
            with playwright.chromium.launch(
                executable_path=chrome or playwright.chromium.executable_path
            ) as browser:
                page = browser.new_page(viewport={"width": 360, "height": 780})
                page.context.add_cookies(
                    [
                        {"name": k, "value": v, "url": origin}
                        for k, v in client.cookies.items()
                    ]
                )
                page.goto(origin + PATH + "?account=" + aid)
                page.get_by_text("Кассовый разрыв по плану", exact=True).wait_for(
                    state="visible", timeout=10000
                )
                assert page.locator(".treasury-chart svg polyline").count() == 2
                assert page.get_by_role(
                    "button", name="Добавить в календарь"
                ).is_visible()
                assert page.evaluate(
                    "document.documentElement.scrollWidth <= innerWidth"
                )
                page.set_viewport_size({"width": 1440, "height": 900})
                assert page.evaluate(
                    "document.documentElement.scrollWidth <= innerWidth"
                )
        finally:
            server.should_exit = True
            thread.join(5)
