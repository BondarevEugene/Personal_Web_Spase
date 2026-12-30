"""First-party portal registry and deliberately narrow cross-product access."""
import json

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_creative_content_studio import db_ready, operator, registered  # noqa: F401

from portal import managed_web as web
from portal.cloud_hub import CloudBotLink, CloudResource, target_signature
from portal.db import session_factory
from portal.managed_web_observation import ManagedWebObservation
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

LAUNCH = {"revision": 1, "flags": {"google_calendar": True, "jooble": True},
          "configured": {"google": True, "facebook": False, "email": False, "google_calendar": False,
                         "jooble": False, "telegram": False, "telegram_dispatch": False,
                         "notification_worker": False},
          "access": "invitation_only", "key_login": True, "delivery_verified": False}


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
    monkeypatch.delenv(web.NUMEROLOGY_READ_TOKEN_ENV, raising=False)
    monkeypatch.delenv(web.NUMEROLOGY_WRITE_TOKEN_ENV, raising=False)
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
    assert admin.get(PAGE + "?tab=launch").status_code == 403
    assert admin.get(PAGE + "/api/launch").status_code == 403
    assert admin.post(PAGE + "/launch/settings", data={"revision": 1, "csrf_token": _csrf(admin),
           "confirm": "apply", "google_calendar": "off", "jooble": "on"}).status_code == 403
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
        if endpoint == "content/history":
            return {"revision": state["revision"], "published_revision": state["published_revision"], "retention": 50,
                    "entries": [{"revision": 0, "published_at": None, "content": VALUES}]}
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


def test_owner_launch_settings_only_and_explicit_confirmation(db_ready, monkeypatch):  # noqa: F811
    client = _owner(monkeypatch)
    monkeypatch.setenv(web.TOKEN_ENV, SECRET)
    state = {**LAUNCH, "flags": dict(LAUNCH["flags"])}
    writes = []

    def fake(method, endpoint, payload=None):
        if endpoint == "launch":
            return state
        assert endpoint == "launch/settings" and method == "POST"
        writes.append(payload)
        if state["revision"] != payload["revision"]:
            raise web.ManagementError("conflict")
        state["revision"] += 1
        state["flags"] = payload["flags"]
        return state

    monkeypatch.setattr(web, "call", fake)
    response = client.get(PAGE + "?tab=launch")
    assert response.status_code == 200 and "По приглашениям" in response.text
    assert "Сохранить настройки" in response.text and SECRET not in response.text
    data = {"revision": 1, "csrf_token": _csrf(client), "google_calendar": "off", "jooble": "on"}
    assert client.post(PAGE + "/launch/settings", data=dict(data, confirm="no")).status_code == 422
    assert client.post(PAGE + "/launch/settings", data=dict(data, csrf_token="bad", confirm="apply")).status_code == 403
    assert not writes
    response = client.post(PAGE + "/launch/settings", data=dict(data, confirm="apply"))
    assert "Настройки функций сохранены" in response.text
    assert state["flags"] == {"google_calendar": False, "jooble": True}
    assert "Ревизия изменилась" in client.post(PAGE + "/launch/settings", data=dict(
        data, csrf_token=_csrf(client), confirm="apply")).text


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
    payloads = {"status": STATUS, "catalog": CATALOG, "analytics": ANALYTICS, "launch": LAUNCH,
                "content": {"revision": 2, "published_revision": 1, "draft": VALUES,
                            "published": VALUES, "defaults": VALUES}}
    payloads["content/history"] = {"revision": 2, "published_revision": 1, "retention": 50,
                                   "entries": [{"revision": 0, "published_at": None, "content": VALUES}]}
    monkeypatch.setattr(web, "call", lambda method, endpoint: payloads[endpoint])
    monkeypatch.setattr(web, "check_landing", lambda product: {"state": "response", "http_status": 200, "duration_ms": 42})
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
                    if width < 960:
                        page.locator(".ops-nav-toggle").click()
                    page.get_by_role("navigation", name="Рабочие разделы").get_by_role("link", name="Сайты").click()
                    page.get_by_role("link", name="Управление").first.click()
                    page.wait_for_url("**/admin/sites/gen-os")
                    page.get_by_role("heading", name="GEN-OS", exact=True).wait_for(state="visible")
                    page.get_by_role("button", name="Обновить снимок", exact=True).click()
                    page.get_by_text("1016", exact=True).wait_for(state="visible")
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    tabs = page.get_by_role("navigation", name="Управление GEN-OS")
                    tabs.get_by_role("link", name="Управление", exact=True).click()
                    page.get_by_role("button", name="Сохранить настройки").wait_for(state="visible")
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    tabs.get_by_role("link", name="CMS", exact=True).click()
                    page.get_by_role("button", name="Сохранить черновик").wait_for(state="visible")
                    page.get_by_role("heading", name="История публикаций").wait_for(state="visible")
                    page.get_by_role("button", name="Восстановить в черновик").wait_for(state="visible")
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


def test_refresh_persists_real_separate_observation_and_no_automatic_requests(db_ready, monkeypatch):  # noqa: F811
    owner = _owner(monkeypatch)
    monkeypatch.setenv(web.TOKEN_ENV, SECRET)
    monkeypatch.delenv(web.NUMEROLOGY_READ_TOKEN_ENV, raising=False)
    monkeypatch.delenv(web.NUMEROLOGY_WRITE_TOKEN_ENV, raising=False)
    calls = []
    wire_content = {**VALUES, "hero_intro": "Приватный черновик для владельца"}
    with_totals = {**ANALYTICS, "total_landing_views": 23, "tagged_landing_views": 8,
                   "total_counting_since": "2026-12-21"}

    def read(method, endpoint):
        calls.append((method, endpoint))
        if endpoint == "status":
            return {**STATUS, "extensions": ["content_history", "analytics_totals"]}
        if endpoint == "catalog":
            return CATALOG
        if endpoint == "content":
            return {"revision": 6, "published_revision": 5, "draft": wire_content, "published": VALUES}
        if endpoint == "analytics":
            return with_totals
        raise AssertionError(endpoint)

    monkeypatch.setattr(web, "call", read)
    monkeypatch.setattr(web, "check_landing", lambda name: calls.append(("HEAD", name)) or {
        "state": "response", "http_status": 200 if name == "gen-os" else 405, "duration_ms": 33,
    })
    assert owner.get(ROOT).status_code == 200 and calls == []
    assert owner.post(PAGE + "/refresh", data={"csrf_token": "wrong", "return_to": "registry"}).status_code == 403
    assert calls == []
    response = owner.post(PAGE + "/refresh", data={"csrf_token": _csrf(owner), "return_to": "registry"})
    assert response.status_code == 200
    assert calls == [("HEAD", "gen-os"), ("GET", "status"), ("GET", "catalog"),
                     ("GET", "analytics"), ("GET", "content")]
    assert "HTTP 200" in response.text and "33 мс" in response.text and "23 запросов" in response.text
    assert "1016 профессий" in response.text and "публикация 5" in response.text
    assert "Не прочитано" in response.text  # Separate Railway state, not HTTP availability.
    assert wire_content["hero_intro"] not in response.text
    source = owner.get(ROOT)
    assert source.status_code == 200 and len(calls) == 5
    with session_factory()() as db:
        observation = db.get(ManagedWebObservation, "gen-os")
        assert observation.checked_at is not None
        assert observation.snapshot["cms"]["draft_changes"] == 1
        assert observation.snapshot["analytics"]["total_landing_views"] == 23
        assert wire_content["hero_intro"] not in observation.payload_json
        assert "genesis_1" not in observation.payload_json and SECRET not in observation.payload_json
    assert owner.post(ROOT + "/numerology/refresh", data={"csrf_token": _csrf(owner),
                                                          "return_to": "registry"}).status_code == 200
    assert calls[-1] == ("HEAD", "numerology")
    result = owner.get(ROOT).text
    assert "HTTP 405" in result and "Ключ не настроен" in result

    monkeypatch.setattr(web, "call", lambda *_: (_ for _ in ()).throw(web.ManagementError("unauthorized")))
    assert owner.post(PAGE + "/refresh", data={"csrf_token": _csrf(owner), "return_to": "registry"}).status_code == 200
    result = owner.get(ROOT).text
    assert "Нет сервисного доступа" in result and "23 запросов" not in result
    monkeypatch.delenv("OMNI_NEXUS_OWNER_ID", raising=False)
    assert owner.get(PAGE + "/api/content/history").status_code == 403
    assert owner.post(PAGE + "/cms/restore", data={"csrf_token": _csrf(owner), "revision": 6,
                                                   "source_revision": 0, "confirm": "restore"}).status_code == 403


def test_history_preview_restore_is_explicit_and_owner_only(db_ready, monkeypatch):  # noqa: F811
    owner = _owner(monkeypatch)
    monkeypatch.setenv(web.TOKEN_ENV, SECRET)
    earlier = {**VALUES, "hero_intro": "Первая публикация"}
    published = {**VALUES, "hero_intro": "Действующая публикация"}
    state = {"revision": 7, "published_revision": 6, "draft": dict(VALUES), "published": published,
             "defaults": VALUES}
    writes = []

    def fake(method, endpoint, payload=None):
        if endpoint == "content":
            return state
        if endpoint == "content/history":
            return {"revision": state["revision"], "published_revision": state["published_revision"],
                    "retention": 50, "entries": [
                        {"revision": 6, "published_at": "2026-12-22T10:00:00+00:00", "content": published},
                        {"revision": 4, "published_at": "2026-12-21T10:00:00+00:00", "content": earlier},
                        {"revision": 0, "published_at": None, "content": VALUES},
                    ]}
        if endpoint == "content/restore":
            writes.append(payload)
            if payload["revision"] != state["revision"]:
                raise web.ManagementError("conflict")
            state["revision"] += 1
            state["draft"] = earlier
            return state
        raise AssertionError(endpoint)

    monkeypatch.setattr(web, "call", fake)
    page = owner.get(PAGE + "?tab=cms&history_revision=4")
    assert page.status_code == 200
    assert "Первая публикация" in page.text and "Действующая публикация" in page.text
    assert "Восстановить в черновик" in page.text and 'value="4"' in page.text
    form = {"csrf_token": _csrf(owner), "revision": 7, "source_revision": 4}
    assert owner.post(PAGE + "/cms/restore", data={**form, "confirm": "no"}).status_code == 422
    assert owner.post(PAGE + "/cms/restore", data={**form, "csrf_token": "bad", "confirm": "restore"}).status_code == 403
    assert writes == []
    response = owner.post(PAGE + "/cms/restore", data={**form, "confirm": "restore"})
    assert response.status_code == 200 and "Версия восстановлена в черновик" in response.text
    assert writes == [{"revision": 7, "source_revision": 4}]
    assert state["draft"] == earlier and state["published"] == published
    response = owner.post(PAGE + "/cms/restore", data={**form, "csrf_token": _csrf(owner), "confirm": "restore"})
    assert "Ревизия изменилась" in response.text

    def legacy(method, endpoint, payload=None):
        if endpoint == "content":
            return state
        raise web.ManagementError("unsupported")

    monkeypatch.setattr(web, "call", legacy)
    page = owner.get(PAGE + "?tab=cms")
    assert page.status_code == 200 and "Сохранить черновик" in page.text
    assert "ещё не поддерживает историю" in page.text


NUM_PAGE = ROOT + "/numerology"
NUM_READ = "numerology-read-" + "r" * 40
NUM_WRITE = "numerology-write-" + "w" * 40
NUM_FLAGS = {name: True for name in web.NUMEROLOGY_FEATURES}
NUM_STATUS = {
    "version": "1", "product": "numerology", "status": "ok", "scope": "aggregate:read",
    "capabilities": ["aggregate:read", "features:write"],
    "counts": {"accounts": 0, "readings": 12},  # absent tables are unknown, not zero
    "features": NUM_FLAGS, "revision": "a" * 64,
}


def test_numerology_proxy_separate_credentials_whitelist_and_strict_bounds(monkeypatch):
    import pytest

    monkeypatch.setenv(web.TOKEN_ENV, SECRET)
    monkeypatch.setenv(web.NUMEROLOGY_READ_TOKEN_ENV, NUM_READ)
    monkeypatch.setenv(web.NUMEROLOGY_WRITE_TOKEN_ENV, NUM_WRITE)
    assert web.numerology_configured() and web.numerology_configured(write=True)
    calls = []
    original = httpx.Client
    status_response = httpx.Response(200, json=NUM_STATUS)
    post_response = httpx.Response(200, json={
        "version": "1", "product": "numerology", "status": "ok",
        "features": dict(NUM_FLAGS, pair=False), "revision": "b" * 64,
    })

    def send(request):
        calls.append((request.method, str(request.url), request.headers["authorization"]))
        if request.method == "GET":
            assert not request.content
            return status_response
        assert json.loads(request.content) == {"revision": "a" * 64, "flags": {"pair": False}}
        return post_response

    monkeypatch.setattr(web.httpx, "Client", lambda **kw: original(transport=httpx.MockTransport(send), **kw))
    assert web.numerology_call("GET", "status") == NUM_STATUS
    body = {"revision": "a" * 64, "flags": {"pair": False}}
    assert web.numerology_call("POST", "features", body)["features"]["pair"] is False
    assert calls == [
        ("GET", web.NUMEROLOGY_ORIGIN + "/api/ops/v1/status", "Bearer " + NUM_READ),
        ("POST", web.NUMEROLOGY_ORIGIN + "/api/ops/v1/features", "Bearer " + NUM_WRITE),
    ]
    for method, endpoint, sent in (
        ("GET", "https://example.org", None),
        ("GET", "status", {}),
        ("POST", "features", {"revision": "a" * 64, "flags": {}}),
        ("POST", "features", {"revision": "a" * 64, "flags": {"unknown": True}}),
        ("POST", "features", {"revision": "a" * 64, "flags": {"pair": 0}}),
        ("POST", "features", {"revision": "not-a-revision", "flags": {"pair": False}}),
        ("POST", "features", {**body, "token": "bad"}),
    ):
        with pytest.raises(web.ManagementError, match="^invalid$"):
            web.numerology_call(method, endpoint, sent)
    assert len(calls) == 2
    for invalid in (
        {**NUM_STATUS, "private_records": [{"name": "private"}]},
        {**NUM_STATUS, "counts": {"accounts": True}},
        {**NUM_STATUS, "counts": {"accounts": -1}},
        {**NUM_STATUS, "counts": {"secret_user_field": 1}},
        {**NUM_STATUS, "features": {"pair": True}},
        {**NUM_STATUS, "features": dict(NUM_FLAGS, pair=1)},
        {**NUM_STATUS, "features": dict(NUM_FLAGS, private=True)},
        {**NUM_STATUS, "capabilities": ["features:write"]},
        {**NUM_STATUS, "capabilities": ["aggregate:read", "aggregate:read"]},
        {**NUM_STATUS, "revision": "A" * 64},
    ):
        status_response = httpx.Response(200, json=invalid)
        with pytest.raises(web.ManagementError, match="^unavailable$"):
            web.numerology_call("GET", "status")
    for response, code in (
        (httpx.Response(200, content=b"{" + b"x" * web.NUMEROLOGY_MAX_RESPONSE + b"}"), "unavailable"),
        (httpx.Response(200, content=b'{"counts":{},"counts":{"accounts":1}}'), "unavailable"),
        (httpx.Response(302, headers={"location": "https://example.org"}), "unavailable"),
        (httpx.Response(403, text=NUM_READ), "unauthorized"),
        (httpx.Response(404), "unsupported"),
    ):
        status_response = response
        with pytest.raises(web.ManagementError, match=f"^{code}$"):
            web.numerology_call("GET", "status")
    assert all(url.startswith(web.NUMEROLOGY_ORIGIN + "/") for _, url, _ in calls)
    post_response = httpx.Response(409, text=NUM_WRITE)
    with pytest.raises(web.ManagementError, match="^conflict$"):
        web.numerology_call("POST", "features", body)
    post_response = httpx.Response(200, json={
        "version": "1", "product": "numerology", "status": "ok",
        "features": NUM_FLAGS, "revision": "b" * 64,
    })
    with pytest.raises(web.ManagementError, match="^unavailable$"):
        web.numerology_call("POST", "features", body)
    monkeypatch.setenv(web.NUMEROLOGY_WRITE_TOKEN_ENV, NUM_READ)
    assert web.numerology_configured() and not web.numerology_configured(write=True)
    with pytest.raises(web.ManagementError, match="^unconfigured$"):
        web.numerology_call("POST", "features", body)
    monkeypatch.setenv(web.NUMEROLOGY_READ_TOKEN_ENV, SECRET)
    assert not web.numerology_configured()


def test_numerology_snapshot_aggregate_and_owner_feature_write(db_ready, monkeypatch):  # noqa: F811
    from datetime import timedelta

    owner = _owner(monkeypatch)
    monkeypatch.setenv(web.NUMEROLOGY_READ_TOKEN_ENV, NUM_READ)
    monkeypatch.setenv(web.NUMEROLOGY_WRITE_TOKEN_ENV, NUM_WRITE)
    state = {**NUM_STATUS, "features": dict(NUM_FLAGS)}
    calls = []
    reject = False

    def numerology(method, endpoint, body=None):
        nonlocal state
        calls.append((method, endpoint, body))
        if method == "GET":
            assert endpoint == "status"
            return state
        assert endpoint == "features"
        if reject:
            raise web.ManagementError("conflict")
        assert body == {"revision": state["revision"], "flags": {"pair": False}}
        state = {**state, "features": dict(state["features"], pair=False), "revision": "b" * 64}
        return {key: state[key] for key in ("version", "product", "status", "features", "revision")}

    monkeypatch.setattr(web, "numerology_call", numerology)
    monkeypatch.setattr(web, "check_landing", lambda product: {
        "state": "response", "http_status": 200, "duration_ms": 11,
    })
    monkeypatch.setattr(web, "call", lambda *_: (_ for _ in ()).throw(AssertionError("GEN-OS call")))
    assert owner.get(NUM_PAGE).status_code == 200 and calls == []
    page = owner.post(NUM_PAGE + "/refresh", data={"csrf_token": _csrf(owner), "return_to": "product"})
    assert page.status_code == 200
    assert calls == [("GET", "status", None)]
    assert '<span>Аккаунты</span><strong>0</strong>' in page.text
    assert '<span>Маршруты развития</span><strong>Нет данных</strong>' in page.text
    assert "Локальная админка" in page.text and web.NUMEROLOGY_ORIGIN + "/admin" in page.text
    assert "Применить настройку" in page.text
    assert NUM_READ not in page.text and NUM_WRITE not in page.text
    assert "no-store" in page.headers["cache-control"]
    assert owner.get(ROOT).status_code == 200 and len(calls) == 1
    with session_factory()() as db:
        saved = db.get(ManagedWebObservation, "numerology")
        observed_at = saved.checked_at
        assert saved.snapshot["numerology"]["counts"] == {"accounts": 0, "readings": 12}
        assert NUM_READ not in saved.payload_json and NUM_WRITE not in saved.payload_json
    form = {"revision": "a" * 64, "feature": "pair", "enabled": "off", "confirm": "apply"}

    def submit_feature(**overrides):
        # Following redirects renders a new form and rotates the signed CSRF cookie.
        # Match a real browser's fresh form while keeping explicit invalid-token tests.
        return owner.post(NUM_PAGE + "/features", data={**form, "csrf_token": _csrf(owner), **overrides})

    assert submit_feature(csrf_token="bad").status_code == 403
    assert submit_feature(confirm="no").status_code == 422
    assert submit_feature(feature="unauthorized").status_code == 422
    response = submit_feature(revision="c" * 64)
    assert "Ревизия функций изменилась" in response.text and len(calls) == 1
    assert "уже находится" in submit_feature(enabled="on").text
    assert len(calls) == 1
    response = submit_feature()
    assert response.status_code == 200 and "Изменение подтверждено" in response.text
    assert calls[-1] == ("POST", "features", {"revision": "a" * 64, "flags": {"pair": False}})
    with session_factory()() as db:
        saved = db.get(ManagedWebObservation, "numerology")
        assert saved.checked_at == observed_at  # count and landing timestamp not falsified
        assert saved.snapshot["numerology"]["features"]["pair"] is False
        assert saved.snapshot["numerology"]["revision"] == "b" * 64
        assert saved.snapshot["numerology"]["counts"]["readings"] == 12
    reject = True
    before = len(calls)
    response = submit_feature(revision="b" * 64, enabled="on")
    assert response.status_code == 200 and "Ревизия функций изменилась" in response.text
    assert "Применить настройку" not in response.text and len(calls) == before + 1
    response = submit_feature(revision="b" * 64, enabled="on")
    assert "сначала обновите снимок" in response.text.lower() and len(calls) == before + 1
    assert owner.post(NUM_PAGE + "/refresh", data={"csrf_token": _csrf(owner)}).status_code == 200
    with session_factory()() as db:
        saved = db.get(ManagedWebObservation, "numerology")
        saved.checked_at -= timedelta(minutes=16)
        db.commit()
    before = len(calls)
    response = submit_feature(revision="b" * 64, enabled="on")
    assert "Применить настройку" not in response.text and len(calls) == before
    monkeypatch.delenv("OMNI_NEXUS_OWNER_ID", raising=False)
    assert submit_feature().status_code == 403
    assert "Применить настройку" not in owner.get(NUM_PAGE).text
    assert len(calls) == before



def test_numerology_commerce_owner_only_and_revision(db_ready, monkeypatch):  # noqa: F811
    owner = _owner(monkeypatch)
    monkeypatch.setenv(web.NUMEROLOGY_READ_TOKEN_ENV, NUM_READ)
    monkeypatch.setenv(web.NUMEROLOGY_WRITE_TOKEN_ENV, NUM_WRITE)
    state = {"version": "1", "product": "portrait_pdf", "currency": "UAH", "mode": "pilot",
             "price_minor": 0, "revision": 0, "ready": False, "counts": dict.fromkeys(web.COMMERCE_STATES, 0),
             "collected_minor": 0}
    calls = []

    def fake(method, endpoint, body=None):
        assert endpoint == "commerce"
        calls.append((method, body))
        if method == "POST":
            if body["revision"] != state["revision"]:
                raise web.ManagementError("conflict")
            state.update(mode=body["mode"], price_minor=body["price_minor"], revision=state["revision"] + 1)
        return state

    monkeypatch.setattr(web, "numerology_call", fake)
    assert owner.get(NUM_PAGE).status_code == 200 and calls == []
    page = owner.get(NUM_PAGE + "?commerce=1")
    assert page.status_code == 200 and "Бесплатно для всех" in page.text
    assert "Роли команды и назначение по e-mail" in page.text
    assert NUM_READ not in page.text and NUM_WRITE not in page.text
    form = {"revision": 0, "mode": "paused", "price": "199.00", "confirm": "apply"}
    assert owner.post(NUM_PAGE + "/commerce", data={**form, "csrf_token": "bad"}).status_code == 403
    invalid = owner.post(NUM_PAGE + "/commerce", data={**form, "csrf_token": _csrf(owner), "confirm": "no"})
    assert invalid.status_code == 200 and "Настройки не изменены" in invalid.text
    assert all(method == "GET" for method, _ in calls)
    assert state["revision"] == 0
    result = owner.post(NUM_PAGE + "/commerce", data={**form, "csrf_token": _csrf(owner)})
    assert result.status_code == 200 and "199.00" in result.text
    assert ("POST", {"revision": 0, "mode": "paused", "price_minor": 19900, "confirm": True}) in calls
    assert state["revision"] == 1
    result = owner.post(NUM_PAGE + "/commerce", data={**form, "csrf_token": _csrf(owner)})
    assert result.status_code == 200 and "Цена или режим не изменены" in result.text
    assert state["revision"] == 1
    monkeypatch.delenv("OMNI_NEXUS_OWNER_ID", raising=False)
    before = len(calls)
    assert owner.get(NUM_PAGE + "?commerce=1").status_code == 403
    assert owner.post(NUM_PAGE + "/commerce", data={**form, "csrf_token": _csrf(owner)}).status_code == 403
    assert len(calls) == before
