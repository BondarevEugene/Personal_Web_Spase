"""Campaign registration, true cohort counts, privilege and ledger boundaries."""
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient
from sqlalchemy import select
from test_accounting_admin import book, finance, post
from test_creative_content_studio import csrf, db_ready, operator, registered  # noqa: F401
from test_public_inquiry_context import _Form

from omni_site import telegram_leads
from portal.accounting_register import AccountingOperation, local_today
from portal.db import session_factory
from portal.marketing_campaigns import (
    TARGETS,
    MarketingCampaign,
    financial_rows,
    lead_aggregate,
    period,
)
from portal.models import (
    ClientProject,
    Customer,
    GrowthLead,
    GrowthLeadProject,
    utcnow,
    uuid,
)
from server import app

PATH = "/support/growth/campaigns"
FORM = {"label": "Зимняя CRM", "source": "instagram", "medium": "cpc", "slug": "winter-crm",
            "destination": "/services/telegram-bots"}


def create(client, **changes):
    return client.post(PATH, data={**FORM, **changes, "csrf_token": csrf(client, PATH)}, follow_redirects=False)


def get_campaign():
    with session_factory()() as db:
        return db.scalar(select(MarketingCampaign))


def test_role_csrf_duplicate_and_real_public_attribution(db_ready, monkeypatch):  # noqa: F811
    guest = TestClient(app)
    assert guest.get(PATH, follow_redirects=False).status_code == 303
    assert guest.get(PATH, follow_redirects=False).headers["location"] == "/account/login?next=" + PATH
    ordinary = registered("marketingvisitor")
    assert ordinary.get(PATH).status_code == 403
    client = operator(monkeypatch)
    assert client.post(PATH, data=FORM).status_code == 403
    assert create(client, destination="https://bad.invalid").status_code == 422
    assert create(client, slug="a@example.invalid").status_code == 422
    assert create(client).status_code == 303
    assert create(client).status_code == 409
    campaign = get_campaign()
    page = client.get(PATH)
    assert page.status_code == 200 and page.headers["cache-control"] == "private, no-store"
    assert page.headers["x-robots-tag"] == "noindex"
    assert "Зимняя CRM" in page.text and "0 заявок" in page.text
    assert "Фактические расходы" not in page.text
    assert PATH in client.get("/support/growth").text
    # Link goes through the actual service CTA into the real consent form.
    monkeypatch.delenv("OMNI_STUDIO_BOT_TOKEN", raising=False)
    monkeypatch.delenv("RAILWAY_ENVIRONMENT_ID", raising=False)
    monkeypatch.setattr(telegram_leads, "_CLIENT_HITS", telegram_leads.defaultdict(telegram_leads.deque))
    tracked = urlsplit(campaign.tracking_url).path
    assert guest.head(tracked, follow_redirects=False).status_code == 303
    for _ in range(2):
        redirect = guest.get(tracked, follow_redirects=False)
        assert redirect.status_code == 303
        assert redirect.headers["location"] == campaign.landing_path
        assert "set-cookie" not in redirect.headers
    assert guest.get("/go/invalid").status_code == 404
    landing = urlsplit(campaign.url)
    public = guest.get(landing.path + "?" + landing.query)
    url = next(link for link in _Form(public.text).links
               if parse_qs(urlsplit(link).query).get("from_page") == [landing.path])
    form = _Form(guest.get(url).text)
    payload = {**form.inputs, "name": "Private synthetic", "contact": "private@example.invalid",
               "topic": "Telegram Bot / Mini App", "message": "Синтетическая заявка на разработку."}
    assert guest.post("/studio/api/lead", json=payload).status_code == 422
    payload["consent"] = True
    assert guest.post("/studio/api/lead", json=payload).json() == {"ok": True}
    with session_factory()() as db:
        lead = db.scalar(select(GrowthLead))
        assert (lead.utm_source, lead.utm_medium, lead.utm_campaign) == campaign.key
    page = client.get(PATH)
    assert "1 заявок" in page.text and "Переходы по ссылке: <strong>2</strong>" in page.text
    assert "private@example.invalid" not in page.text and "Private synthetic" not in page.text


def test_actual_cohort_and_financial_register_no_false_revenue(db_ready, monkeypatch):  # noqa: F811
    from datetime import UTC, datetime

    client = finance(monkeypatch)
    assert create(client).status_code == 303
    campaign = get_campaign()
    book_id = book(client, "Маркетинговая книга")
    assert campaign.direction in client.get("/admin/analytics").text
    with session_factory()() as db:
        owner = db.scalar(select(Customer).where(Customer.username == "creativeowner"))
        for stage, age in (("new", 0), ("won", 1), ("lost", 2), ("won", 100)):
            lead = GrowthLead(name="private name", contact="secret@example.invalid", topic="CRM",
                              message="private message", utm_source=campaign.source, utm_medium=campaign.medium,
                              utm_campaign=campaign.slug, status=stage, created_at=utcnow() - timedelta(days=age))
            db.add(lead)
            db.flush()
            if stage == "won" and age == 1:
                project = ClientProject(org_id=owner.org_id, created_by_id=owner.id,
                                        title="private project", brief="private brief", status="planning")
                db.add(project)
                db.flush()
                db.add(GrowthLeadProject(lead_id=lead.id, project_id=project.id, actor_id=owner.id))
        db.add(GrowthLead(name="unknown", contact="secret2@example.invalid", topic="CRM",
                          message="private message", status="won"))
        db.commit()
    def expense(amount, currency, direction, document):
        return post(client, f"/admin/analytics/{book_id}/entries", {
            "request_id": uuid(), "occurred": local_today().isoformat(), "kind": "expense", "currency": currency,
            "amount": amount, "direction": direction, "document": document})
    assert expense("100", "UAH", campaign.direction, "Synthetic-ad-1").status_code == 303
    assert expense("20", "USD", campaign.direction, "Synthetic-ad-2").status_code == 303
    assert expense("999", "UAH", "another-direction", "Synthetic-other").status_code == 303
    with session_factory()() as db:
        expense_id = db.scalar(select(AccountingOperation.id).where(AccountingOperation.document == "Synthetic-ad-1"))
    assert post(client, f"/admin/analytics/{book_id}/{expense_id}/reverse",
                {"reason": "Test reversal"}).status_code == 303
    first, today, start, end = period(datetime.now(UTC), 7)
    with session_factory()() as db:
        summary, groups, other, more = lead_aggregate(db, start, end)
        assert (summary["total"], summary["won"], summary["projects"]) == (4, 2, 1)
        m = groups[campaign.key]
        assert (m["total"], m["won"], m["lost"], m["projects"]) == (3, 1, 1, 1)
        assert len(other) == 1 and not more and other[0]["total"] == 1
        spend = financial_rows(db, [campaign], first, today)[campaign.direction]
        assert {x["currency"]: x["amount"] for x in spend} == {"UAH": 0, "USD": 2000}
        count = len(db.scalars(select(AccountingOperation)).all())
    page = client.get(PATH, params={"days": "7"})
    assert page.status_code == 200
    assert "Расход / заявка" in page.text and "6,67" in page.text
    assert "private project" not in page.text and "Synthetic-ad" not in page.text
    assert "999,00" not in page.text
    monkeypatch.delenv("OMNI_FINANCE_OPERATOR_IDS")
    non_finance = client.get(PATH)
    assert "Маркетинговая книга" not in non_finance.text and "6,67" not in non_finance.text
    with session_factory()() as db:
        assert len(db.scalars(select(AccountingOperation)).all()) == count


def test_all_campaign_destinations_preserve_tags():
    guest = TestClient(app)
    params = {"utm_source": "instagram", "utm_medium": "cpc", "utm_campaign": "test-campaign"}
    for path in TARGETS:
        response = guest.get(path, params=params)
        assert response.status_code == 200
        form = _Form(response.text)
        if path == "/studio":
            assert all(form.inputs.get(key) == value for key, value in params.items())
        else:
            matching = [href for href in form.links if urlsplit(href).path == "/studio"
                        and all(parse_qs(urlsplit(href).query).get(key) == [value] for key, value in params.items())]
            assert matching, path


def test_campaign_workbench_mobile_and_desktop(db_ready, monkeypatch):  # noqa: F811
    import os
    import socket
    import time
    from threading import Thread

    import pytest
    import uvicorn

    chromium = os.getenv("OMNI_TEST_CHROMIUM")
    if not chromium and os.getenv("OMNI_REQUIRE_WEB_BROWSER") != "1":
        pytest.skip("No browser requested for campaign UI smoke")
    browser_api = pytest.importorskip("playwright.sync_api")
    owner = operator(monkeypatch)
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
            with playwright.chromium.launch(executable_path=chromium or playwright.chromium.executable_path) as browser:
                page = browser.new_page(viewport={"width": 360, "height": 780})
                page.context.add_cookies([{"name": k, "value": v, "url": origin} for k, v in owner.cookies.items()])
                page.goto(origin + "/support/growth")
                page.get_by_role("link", name="Маркетинг").click()
                page.wait_for_url("**" + PATH)
                page.locator('input[name="label"]').fill("Instagram тест")
                page.locator('select[name="source"]').select_option("instagram")
                page.locator('select[name="medium"]').select_option("cpc")
                page.locator('input[name="slug"]').fill("test-mobile-2027")
                page.locator('select[name="destination"]').select_option("/services/telegram-bots")
                page.get_by_role("button", name="Создать ссылку").click()
                page.wait_for_url("**saved=true")
                assert page.get_by_text("Instagram тест", exact=True).is_visible()
                value = page.get_by_role("textbox", name="Рекламная ссылка Instagram тест").input_value()
                assert "omnifactory.up.railway.app/go/" in value
                page.get_by_text("Прямая UTM-ссылка (без счётчика)", exact=True).click()
                assert "utm_campaign=test-mobile-2027" in page.get_by_role("textbox", name="Прямая UTM-ссылка Instagram тест").input_value()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.set_viewport_size({"width": 1440, "height": 900})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        finally:
            server.should_exit = True
            thread.join(5)
