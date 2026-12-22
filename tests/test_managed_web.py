"""First-party portal registry and deliberately narrow cross-product access."""
import json

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_creative_content_studio import db_ready, operator, registered  # noqa: F401

from portal import managed_web as web
from portal.cloud_hub import CloudBotLink, CloudResource, target_signature
from portal.db import session_factory
from portal.models import Customer
from server import app

ROOT = "/admin/sites"
PAGE = ROOT + "/gen-os"
SECRET = "test-token-" + "a" * 40
VALUES = {"page_title": "GEN-OS", "meta_description": "Путь развития", "hero_eyebrow": "Развивайся",
          "hero_intro": "Выбери направление", "hero_cta": "Начать"}
STATUS = {"version": "1", "product": "gen-os", "status": "ok",
          "capabilities": ["status", "content", "catalog", "analytics"]}
CATALOG = {"source": "O*NET 30.3", "occupations": 1016, "skills": 900, "methods": 20,
           "method_bindings": 24, "occupations_with_method": 919, "body_goals": 5,
           "body_exercises": 8, "soul_practices": 8}
ANALYTICS = {"available": True, "reason": None, "period_days": 30,
             "from_date": "2026-11-23", "through_date": "2026-12-22",
             "landing_views": 10, "visitors": None, "conversions": None,
             "campaigns": [{"source": "instagram", "medium": "paid", "campaign": "genesis_1",
                            "landing_views": 10}], "truncated": False}


def _owner(monkeypatch):
    client = operator(monkeypatch)
    with session_factory()() as db:
        user = db.scalar(select(Customer).where(Customer.username == "creativeowner"))
        monkeypatch.setenv("OMNI_NEXUS_OWNER_ID", user.id)
    return client


def _csrf(client):
    return client.cookies["omni_portal_csrf"]


def test_registry_private_with_seed_and_navigation(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.delenv(web.TOKEN_ENV, raising=False)
    guest = TestClient(app)
    assert guest.get(ROOT, follow_redirects=False).headers["location"] == "/account/login?next=/admin/sites"
    basic = registered("normalwebuser")
    assert basic.get(ROOT).status_code == 403
    assert basic.get(PAGE + "/api/status").status_code == 403
    assert ROOT not in basic.get("/sitemap").text
    admin = operator(monkeypatch)
    response = admin.get(ROOT)
    assert response.status_code == 200 and "GEN-OS" in response.text and "NumerologyPortal" in response.text
    num = admin.get(ROOT + "/numerology")
    assert num.status_code == 200 and "Следующий этап подключения" in num.text
    assert web.NUMEROLOGY_ORIGIN in num.text
    assert basic.get(ROOT + "/numerology").status_code == 403
    assert "no-store" in response.headers["cache-control"]
    assert 'href="/admin/sites" aria-current="page"' in response.text
    assert ROOT in admin.get("/sitemap").text
    assert ROOT in admin.get("/admin").text
    response = admin.get(PAGE)
    assert response.status_code == 200 and "не настроен" in response.text
    assert "Репозиторий" in response.text and "Кабинет GEN-OS" in response.text
    assert admin.get(PAGE + "?tab=cms").status_code == 403
    assert admin.get(PAGE + "/api/content").status_code == 403
    assert guest.get(PAGE + "/api/status").status_code == 401
    assert admin.get(PAGE + "/api/private").status_code == 404
    assert admin.get(PAGE + "/api/status").status_code == 503
    with session_factory()() as db:
        resource = db.scalar(select(CloudResource).where(
            CloudResource.target_digest == target_signature("railway", web.GENOS_TARGET)))
        assert resource.id == web.GENOS_RESOURCE
        assert resource.target == web.GENOS_TARGET
        assert resource.mode == "monitor" and resource.enabled
        assert not list(db.scalars(select(CloudBotLink).where(CloudBotLink.resource_id == resource.id)))
        num_resource = db.scalar(select(CloudResource).where(
            CloudResource.target_digest == target_signature("railway", web.NUMEROLOGY_TARGET)))
        assert num_resource.id == web.NUMEROLOGY_RESOURCE
        assert num_resource.mode == "monitor" and num_resource.enabled
    assert web.GENOS_RESOURCE in admin.get("/admin/integrations").text


def test_owner_cms_and_service_tabs(db_ready, monkeypatch):  # noqa: F811
    client = _owner(monkeypatch)
    monkeypatch.setenv(web.TOKEN_ENV, SECRET)
    calls = []
    state = {"revision": 0, "published_revision": 0, "draft": dict(VALUES), "published": dict(VALUES),
             "defaults": dict(VALUES), "fields": {}}

    def fake(method, endpoint, payload=None):
        calls.append((method, endpoint, payload))
        if endpoint == "status":
            return STATUS
        if endpoint == "catalog":
            return CATALOG
        if endpoint == "analytics":
            return ANALYTICS
        if endpoint == "content/draft":
            if payload["revision"] != state["revision"]:
                raise web.ManagementError("conflict")
            state["draft"] = payload["values"]
            state["revision"] += 1
        elif endpoint == "content/publish":
            state["revision"] += 1
            state["published_revision"] = state["revision"]
            state["published"] = state["draft"]
        return state

    monkeypatch.setattr(web, "call", fake)
    # No silent network check just for listing the registry.
    assert client.get(ROOT).status_code == 200 and calls == []
    assert client.get(PAGE).status_code == 200 and calls == []
    response = client.get(PAGE + "?tab=overview&check=true")
    assert "1016" in response.text and "919" in response.text
    assert client.get(PAGE + "/api/catalog").json() == CATALOG
    cms = client.get(PAGE + "?tab=cms")
    assert "Сохранить черновик" in cms.text
    assert SECRET not in cms.text and "ПУБЛИКУЮ" not in cms.text
    changes = dict(VALUES, hero_intro="Новый текст")
    data = dict(changes, revision=0, csrf_token="bad")
    assert client.post(PAGE + "/cms/draft", data=data).status_code == 403
    assert state["draft"] == VALUES
    data["csrf_token"] = _csrf(client)
    response = client.post(PAGE + "/cms/draft", data=data)
    assert response.status_code == 200 and "ПУБЛИКУЮ" in response.text
    assert state["draft"] == changes and state["published"] == VALUES
    response = client.post(PAGE + "/cms/draft", data=dict(data, csrf_token=_csrf(client)))
    assert "Ревизия изменилась" in response.text
    assert client.post(PAGE + "/cms/publish", data={"revision": 1, "csrf_token": _csrf(client),
                                                   "confirm": "yes"}).status_code == 422
    response = client.post(PAGE + "/cms/publish", data={"revision": 1, "csrf_token": _csrf(client),
                                                       "confirm": "ПУБЛИКУЮ"})
    assert response.status_code == 200 and state["published"] == changes
    assert "Публикация подтверждена" in response.text
    ad = client.get(PAGE + "?tab=ads&source=instagram&medium=paid&campaign=genesis_1")
    assert "utm_campaign=genesis_1" in ad.text and "genesis_1" in ad.text
    assert "Уникальные посетители" in ad.text and "Нет данных" in ad.text
    assert "код кампании" in client.get(PAGE + "?tab=ads&source=x&medium=paid&campaign=bad").text.lower()
    spec = client.get(PAGE + "?tab=api&method=status")
    assert "/content/publish" in spec.text and "\"gen-os\"" in spec.text
    assert SECRET not in spec.text


def test_proxy_allowlist_bounds_schema_and_no_token_echo(monkeypatch):
    monkeypatch.setenv(web.TOKEN_ENV, SECRET)
    original = httpx.Client
    calls = []

    def send(request):
        calls.append((request.method, str(request.url)))
        assert request.headers["authorization"] == "Bearer " + SECRET
        if request.url.path.endswith("/status"):
            return httpx.Response(200, json=dict(STATUS, private_records=[{"name": "secret"}]))
        if request.url.path.endswith("/content/draft"):
            sent = json.loads(request.content)
            assert sent == {"revision": 0, "values": VALUES}
            return httpx.Response(409, text="secret upstream")
        if request.url.path.endswith("/catalog"):
            return httpx.Response(302, headers={"location": "https://example.org"})
        return httpx.Response(200, content=b"x" * (web.MAX_RESPONSE + 1))

    monkeypatch.setattr(web.httpx, "Client", lambda **kw: original(transport=httpx.MockTransport(send), **kw))
    assert web.call("GET", "status") == STATUS
    for method, endpoint, body, code in (
        ("GET", "https://evil.example", None, "invalid"),
        ("POST", "content/draft", {"revision": 0, "values": VALUES}, "conflict"),
        ("POST", "content/publish", {"revision": True}, "invalid"),
        ("GET", "catalog", None, "unavailable"),
        ("GET", "analytics", None, "unavailable"),
    ):
        try:
            web.call(method, endpoint, body)
        except web.ManagementError as error:
            assert error.code == code and SECRET not in str(error)
        else:
            raise AssertionError("expected scoped error")
    assert len(calls) == 4
    assert all(url.startswith(web.GENOS_ORIGIN + "/api/ops/v1/") for _, url in calls)
    assert web.campaign_url("instagram", "paid", "start_genesis").endswith("utm_campaign=start_genesis")


def test_mobile_and_desktop_product_navigation(db_ready, monkeypatch):  # noqa: F811
    import os
    import socket
    import threading
    import time
    from pathlib import Path

    import pytest
    import uvicorn

    api = pytest.importorskip("playwright.sync_api")
    admin = _owner(monkeypatch)
    monkeypatch.setenv(web.TOKEN_ENV, SECRET)
    payloads = {"status": STATUS, "catalog": CATALOG, "analytics": ANALYTICS,
                "content": {"revision": 2, "published_revision": 1, "draft": VALUES,
                            "published": VALUES, "defaults": VALUES}}
    monkeypatch.setattr(web, "call", lambda method, endpoint: payloads[endpoint])
    with socket.socket() as listener, api.sync_playwright() as playwright:
        chromium = os.getenv("OMNI_TEST_CHROMIUM") or playwright.chromium.executable_path
        if not Path(chromium).is_file():
            if os.getenv("OMNI_REQUIRE_WEB_BROWSER"):
                pytest.fail("Chromium unavailable")
            pytest.skip("Chromium unavailable")
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and time.monotonic() < deadline:
                time.sleep(.02)
            assert server.started
            with playwright.chromium.launch(executable_path=chromium, args=["--no-sandbox"]) as browser:
                for width in (360, 1440):
                    page = browser.new_page(viewport={"width": width, "height": 900})
                    page.context.add_cookies([{"name": k, "value": v, "url": origin} for k, v in admin.cookies.items()])
                    page.goto(origin + "/admin")
                    page.get_by_role("navigation", name="Рабочие разделы").get_by_role("link", name="Сайты").click()
                    page.get_by_role("link", name="Управление").first.click()
                    page.wait_for_url("**/admin/sites/gen-os")
                    page.get_by_role("heading", name="GEN-OS", exact=True).wait_for(state="visible")
                    page.get_by_role("link", name="Проверить API", exact=True).click()
                    page.get_by_text("1016", exact=True).wait_for(state="visible")
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    tabs = page.get_by_role("navigation", name="Управление GEN-OS")
                    tabs.get_by_role("link", name="CMS", exact=True).click()
                    page.get_by_role("button", name="Сохранить черновик").wait_for(state="visible")
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    tabs.get_by_role("link", name="Реклама", exact=True).click()
                    page.get_by_label("Канал").select_option("instagram")
                    page.get_by_label("Формат").select_option("paid")
                    page.get_by_label("Код кампании").fill("genesis_1")
                    page.get_by_role("button", name="Сформировать ссылку").click()
                    page.get_by_label("Ссылка для рекламного объявления").wait_for(state="visible")
                    assert "utm_campaign=genesis_1" in page.get_by_label("Ссылка для рекламного объявления").input_value()
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    tabs.get_by_role("link", name="API", exact=True).click()
                    page.get_by_role("link", name="Проверить", exact=True).first.click()
                    page.get_by_role("heading", name="Ответ · status", exact=True).wait_for(state="visible")
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    if width == 360 and (shot := os.getenv("OMNI_GENOS_SCREENSHOT")):
                        page.screenshot(path=shot, full_page=True)
                    page.close()
        finally:
            server.should_exit = True
            thread.join(5)
