"""Cross-product read-only reports, accounting boundaries and actual UI routes."""
import hashlib
import hmac
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_accounting_admin import book, finance, post
from test_creative_content_studio import csrf, db_ready, operator, registered  # noqa: F401

from portal import product_marketing as pm
from portal.accounting_register import local_today
from portal.db import session_factory
from portal.marketing_campaigns import NUMEROLOGY_DESTINATION, MarketingCampaign
from portal.models import Customer, uuid
from server import app

PATH = "/support/growth/performance"
CAMPAIGN = "AD_0123456789xyz"
KEY = "a" * 64


def payload(product, first, today, campaigns=None):
    return {
        "version": 1, "product": product, "from_day": first.isoformat(), "through_day": today.isoformat(),
        "generated_at": datetime.now(UTC).isoformat(), "coverage": "existing_attribution",
        "campaigns": campaigns or [], "note_codes": ["activity_period_not_cohort"],
        **({"unattributed": {"registrations": None, "orders": 2, "paid_orders": 1,
                            "gross": [{"currency": "UAH", "minor": 5000}]}} if product == "numerology" else {}),
    }


def row(**extra):
    return {"code": CAMPAIGN, "channel": "instagram", "offering": "menu", "archived": False,
            "starts": 4, "actions": 2, "orders": 3, "paid_orders": 2,
            "gross": [{"currency": "UAH", "minor": 10000}, {"currency": "XTR", "minor": 50}], **extra}


def reports(first, today):
    return [pm.SourceResult("food_porn", "ok", pm.Report.model_validate(payload("food_porn", first, today, [row()]))),
            pm.SourceResult("numerology", "ok", pm.Report.model_validate(payload("numerology", first, today)))]


def test_client_rejects_tampering_and_checks_hmac():
    first = today = local_today()
    target = pm.report_target(pm.FOOD_PATH, first, today)
    valid = payload("food_porn", first, today, [row()])

    def run(data, status=200):
        def handler(request):
            assert str(request.url) == "https://source.example" + target
            stamp = request.headers["X-Omni-Timestamp"]
            assert request.headers["X-Omni-Signature"] == hmac.new(
                KEY.encode(), f"{stamp}.GET.{target}".encode(), hashlib.sha256).hexdigest()
            return httpx.Response(status, json=data)
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            return pm.load_report(client, "food_porn", "https://source.example", target, KEY, first, today)
    assert run(valid).state == "ok"
    assert run({**valid, "campaigns": [row(user_email="synthetic@example.invalid")]}).state == "unavailable"
    assert run({**valid, "product": "numerology"}).state == "unavailable"
    assert run({**valid, "campaigns": [row(), row()]}).state == "unavailable"
    assert run({**valid, "from_day": (first - timedelta(days=1)).isoformat()}).state == "unavailable"
    assert run({**valid, "generated_at": (datetime.now(UTC)-timedelta(hours=1)).isoformat()}).state == "unavailable"
    assert run(valid, 404).state == "unsupported"
    assert run(valid, 403).state == "unauthorized"


def test_unknown_and_currency_rules():
    assert pm.ratio(100, 0) is None
    assert pm.ratio(None, 10) is None
    assert pm.ratio(20, 10) == "2.00"
    c = pm.Campaign.model_validate(row())
    costs = [{"book": "А", "currency": "UAH", "expense": 5000},
             {"book": "А", "currency": "USD", "expense": 1000}]
    data = pm.product_costs(costs, c)
    assert data[0]["roas"] == "2.00" and data[0]["cpa"] == "25,00" and data[0]["cac"] is None
    assert data[1]["roas"] is None
    assert pm.product_costs(costs + [{"book": "Б", "currency": "UAH", "expense": 1000}], c)[0]["roas"] is None
    assert pm.product_costs(costs, None)[0]["roas"] is None


def test_role_source_read_guard_and_signup_link(db_ready, monkeypatch):  # noqa: F811
    handled = []
    def read(first, today):
        handled.append(True)
        return reports(first, today)
    monkeypatch.setattr(pm, "read_reports", read)
    guest = TestClient(app)
    assert guest.get(PATH, follow_redirects=False).status_code == 303
    assert guest.get(PATH, follow_redirects=False).headers["location"] == "/account/login?next=" + PATH
    assert registered("wrongrole").get(PATH).status_code == 403
    operator_client = operator(monkeypatch)
    assert operator_client.get(PATH).status_code == 403
    assert not handled
    client = operator_client
    with session_factory()() as db:
        user_id = db.scalar(select(Customer.id).where(Customer.username == "creativeowner"))
    monkeypatch.setenv("OMNI_FINANCE_OPERATOR_IDS", user_id)
    page = client.get(PATH)
    assert page.status_code == 200 and page.headers["cache-control"] == "private, no-store"
    assert "Эффективность продвижения" in page.text
    assert "ads:food:" + CAMPAIGN in page.text
    assert "Создать ссылку Numerology" in page.text
    data = {"label": "Привлечение в Numerology", "source": "instagram", "medium": "social", "slug": "new-year"}
    assert client.post(PATH, data=data).status_code == 403
    assert client.post(PATH, data={**data, "csrf_token": csrf(client, PATH)}, follow_redirects=False).status_code == 303
    with session_factory()() as db:
        campaign = db.scalar(select(MarketingCampaign).where(MarketingCampaign.destination == NUMEROLOGY_DESTINATION))
    redirect = guest.get("/go/" + campaign.id, follow_redirects=False)
    expected = urlsplit(redirect.headers["location"])
    assert redirect.status_code == 303 and expected.hostname == "numerologyportal-production.up.railway.app"
    assert expected.path == "/register"
    assert parse_qs(expected.query) == {"utm_source": ["instagram"],
                                        "utm_campaign": [campaign.product_campaign_code.split("--", 1)[1]]}
    assert campaign.tracking_url in client.get(PATH).text
    assert "Привлечение в Numerology" not in client.get("/support/growth/campaigns").text
    book(client)
    assert campaign.direction in client.get("/admin/analytics").text


def test_exact_ledger_no_duplicate_or_fabricated_roi(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.setattr(pm, "read_reports", reports)
    client = finance(monkeypatch)
    bid = book(client)
    def op(kind, amount, destination):
        return post(client, f"/admin/analytics/{bid}/entries", {
            "request_id": uuid(), "occurred": local_today().isoformat(), "kind": kind,
            "currency": "UAH", "amount": amount, "direction": destination, "document": uuid(),
        })
    assert op("expense", "50", "ads:food:" + CAMPAIGN).status_code == 303
    assert op("sale", "999", "ads:food:" + CAMPAIGN).status_code == 303
    assert op("expense", "12345", "unlinked").status_code == 303
    result = client.get(PATH).text
    assert "2.00×" in result and "25,00" in result
    assert "999,00" not in result and "12 345,00" not in result
    assert "CAC новых покупателей" in result
    assert pm.studio_costs([{"book":"A","currency":"UAH","sale":10000,"refund":1000,"expense":3000}])[0]["roas"] == "3.00"
    monkeypatch.setattr(pm, "read_reports", lambda *_: [pm.SourceResult("food_porn", "unavailable"),
                                                       pm.SourceResult("numerology", "unsupported")])
    unavailable = client.get(PATH)
    assert "Показатели неизвестны, не нулевые" in unavailable.text
    assert "2.00×" not in unavailable.text
    data = {"label":"Новое","source":"telegram","medium":"social","slug":"not-ready","csrf_token":csrf(client, PATH)}
    assert client.post(PATH, data=data).status_code == 409


def test_strict_numerology_attribution_schema():
    today = local_today()
    n = row(code="telegram--num-0123456789abcdef", channel="telegram", offering="portrait_pdf", starts=1,
            actions=None, orders=2, paid_orders=1, gross=[{"currency":"UAH","minor":10000}])
    report = pm.Report.model_validate(payload("numerology", today, today, [n]))
    assert report.campaigns[0].actions is None
    with pytest.raises(ValueError):
        pm.Report.model_validate(payload("numerology", today, today, [{**n, "channel": "google"}]))


def test_performance_mobile_desktop(db_ready, monkeypatch):  # noqa: F811
    import os
    import socket
    import time
    from threading import Thread

    import uvicorn

    chromium = os.getenv("OMNI_TEST_CHROMIUM")
    if not chromium and os.getenv("OMNI_REQUIRE_WEB_BROWSER") != "1":
        pytest.skip("Browser not requested")
    browser_api = pytest.importorskip("playwright.sync_api")
    monkeypatch.setattr(pm, "read_reports", reports)
    owner = finance(monkeypatch)
    with socket.socket() as listener, browser_api.sync_playwright() as playwright:
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="warning"))
        thread = Thread(target=server.run, kwargs={"sockets":[listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and time.monotonic() < deadline:
                time.sleep(.02)
            assert server.started
            with playwright.chromium.launch(executable_path=chromium or playwright.chromium.executable_path) as browser:
                page = browser.new_page(viewport={"width":360,"height":780})
                page.context.add_cookies([{"name":k,"value":v,"url":origin} for k,v in owner.cookies.items()])
                page.goto(origin + "/support/growth/campaigns")
                page.get_by_role("link", name="Эффективность продуктов").click()
                page.wait_for_url("**" + PATH)
                assert page.get_by_role("heading", name="Эффективность продвижения").is_visible()
                assert page.get_by_text("Кампания Numerology",exact=True).is_visible()
                page.locator('input[name="label"]').fill("Мобильная кампания")
                page.locator('select[name="source"]').select_option("instagram")
                page.locator('input[name="slug"]').fill("mobile-num")
                page.get_by_role("button",name="Создать ссылку Numerology").click()
                page.wait_for_url("**created=true")
                assert page.get_by_role("heading",name="Мобильная кампания").is_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), page.evaluate("Array.from(document.querySelectorAll('*')).map(e=>[e.tagName,e.className?.toString(), e.getBoundingClientRect().right]).filter(r=>r[2]>innerWidth+1).sort((a,b)=>b[2]-a[2]).slice(0,12)")
                page.set_viewport_size({"width":1440,"height":900})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), page.evaluate("Array.from(document.querySelectorAll('*')).map(e=>[e.tagName,e.className?.toString(), e.getBoundingClientRect().right]).filter(r=>r[2]>innerWidth+1).sort((a,b)=>b[2]-a[2]).slice(0,12)")
        finally:
            server.should_exit=True
            thread.join(5)


def test_existing_food_campaign_gets_one_tracked_link_without_new_finance_direction(db_ready, monkeypatch):  # noqa: F811
    from portal.marketing_campaigns import FOOD_DESTINATION, MarketingDailyClick

    monkeypatch.setattr(pm,"read_reports",reports)
    client=finance(monkeypatch)
    path=PATH+"/food-link"
    data={"code":CAMPAIGN,"csrf_token":csrf(client,PATH)}
    assert client.post(path,data={"code":CAMPAIGN}).status_code==403
    assert client.post(path,data={**data,"code":"AAAAAAAAAAAAAAAA"}).status_code==409
    assert client.post(path,data=data,follow_redirects=False).status_code==303
    assert client.post(path,data=data,follow_redirects=False).status_code==303
    with session_factory()() as db:
        rows=db.scalars(select(MarketingCampaign).where(MarketingCampaign.destination==FOOD_DESTINATION)).all()
        assert len(rows)==1
        campaign=rows[0]
        assert campaign.direction=="ads:food:"+CAMPAIGN
        link=campaign.tracking_url
        cid=campaign.id
    guest=TestClient(app)
    url="/go/"+cid
    assert guest.head(url,follow_redirects=False).status_code==303
    for _ in range(2):
        response=guest.get(url,follow_redirects=False)
        assert response.status_code==303
        assert response.headers["location"]=="https://t.me/MenuDishesForLove_bot?start=adv_"+CAMPAIGN
        assert response.headers["cache-control"]=="no-store"
    with session_factory()() as db:
        clicks=db.scalars(select(MarketingDailyClick).where(MarketingDailyClick.campaign_id==cid)).all()
        assert len(clicks)==1 and clicks[0].count==2
    result=client.get(PATH)
    assert result.status_code==200 and link in result.text
    assert "Запросы короткой ссылки: <b>2</b>" in result.text
    assert link not in client.get("/support/growth/campaigns").text
    monkeypatch.setattr(pm,"read_reports",lambda *_:[pm.SourceResult("food_porn","unavailable"),
                                                   pm.SourceResult("numerology","unsupported")])
    assert link in client.get(PATH).text
    assert client.post(path,data={**data,"csrf_token":csrf(client,PATH)}).status_code==409
