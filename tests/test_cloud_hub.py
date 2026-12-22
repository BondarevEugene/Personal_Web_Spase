"""Real operator flow backed by migrations; provider boundary is mocked."""

from fastapi.testclient import TestClient
from sqlalchemy import select
from test_creative_content_studio import db_ready, operator, registered  # noqa: F401

from automation.railway_inspection import RailwayInspectError
from portal.bot_directory import FOOD_TARGET
from portal.cloud_hub import CloudBotLink, CloudResource, CloudResourceAudit
from portal.db import session_factory
from routers import cloud_hub
from server import app

HUB = "/admin/integrations"
FOOD = "/admin/fleet/food_porn/passport/cloud"
WEB = "/admin/fleet/web_factory/passport/cloud"


def _form(client, url=HUB, **extra):
    page = client.get(url)
    assert page.status_code == 200, page.text
    return {"csrf_token": client.cookies["omni_portal_csrf"], **extra}


def _seed():
    with session_factory()() as db:
        return db.scalar(select(CloudResource).where(CloudResource.provider == "railway",
                                                     CloudResource.label == "Food_Porn · production"))


def test_cloud_hub_is_private_and_seed_visible_on_food_card(db_ready, monkeypatch):  # noqa: F811
    guest = TestClient(app)
    for path in (HUB, FOOD):
        r = guest.get(path, follow_redirects=False)
        assert r.status_code == 303
        assert r.headers["location"] == f"/account/login?next={path}"
    tenant = registered("cloudnormal")
    assert tenant.get(HUB).status_code == 403
    assert tenant.get(FOOD).status_code == 403
    admin = operator(monkeypatch)
    for path in (HUB, FOOD):
        r = admin.get(path)
        assert r.status_code == 200 and "Food_Porn · production" in r.text
        assert "no-store" in r.headers["cache-control"]
        assert all(getattr(FOOD_TARGET, x) in r.text for x in ("service_id", "project_id", "environment_id"))
    assert FOOD_TARGET.service_id not in admin.get(WEB).text
    passport = admin.get(FOOD.removesuffix("/cloud"))
    assert f'href="{FOOD}"' in passport.text
    assert HUB not in tenant.get("/sitemap").text
    assert HUB in admin.get("/sitemap").text
    assert HUB not in guest.get("/sitemap.xml").text


def test_create_link_pause_and_unlink(db_ready, monkeypatch):  # noqa: F811
    admin = operator(monkeypatch)
    path = HUB + "/resources"
    data = {"provider": "gcloud", "label": "Веб API в тесте", "purpose": "staging",
            "mode": "monitor", "project_id": "demo-studio", "region": "europe-west1", "service_id": "test-api"}
    assert admin.post(path, data=dict(data, csrf_token="bad")).status_code == 403
    r = admin.post(path, data=_form(admin, **data), follow_redirects=False)
    assert r.status_code == 303
    assert admin.post(path, data=_form(admin, **data)).status_code == 409
    bad = dict(data, service_id="https://internal.example/path")
    assert admin.post(path, data=_form(admin, **bad)).status_code == 422
    with session_factory()() as db:
        rid = db.scalar(select(CloudResource.id).where(CloudResource.provider == "gcloud"))
    link = HUB + "/resources/link"
    assert admin.post(link, data=_form(admin, WEB, resource_id=rid, bot_key="external_bot", bind="true")).status_code == 404
    assert admin.post(link, data=_form(admin, WEB, resource_id=rid, bot_key="web_factory", bind="true",
                                      from_bot="true"), follow_redirects=False).headers["location"].startswith(WEB)
    assert "Веб API в тесте" in admin.get(WEB).text
    assert "API платформы пока не подключён" in admin.get(WEB).text
    assert "demo-studio" not in admin.get(FOOD).text
    edit = f"{path}/{rid}/settings"
    patch = {"label": "Веб API в тесте", "purpose": "app", "mode": "monitor"}
    assert admin.post(edit, data=_form(admin, revision=1, **patch)).status_code == 409
    assert admin.post(edit, data=_form(admin, revision=2, **patch), follow_redirects=False).status_code == 303
    assert "На паузе в OmniFactory" in admin.get(WEB).text
    assert admin.post(link, data=_form(admin, resource_id=rid, bot_key="food_porn", bind="true")).status_code == 409
    assert admin.post(link, data=_form(admin, WEB, resource_id=rid, bot_key="web_factory", bind="false",
                                      from_bot="true"), follow_redirects=False).status_code == 303
    assert "Нет привязанных ресурсов" in admin.get(WEB).text
    with session_factory()() as db:
        assert db.get(CloudBotLink, (rid, "web_factory")) is None
        events = list(db.scalars(select(CloudResourceAudit.action).where(CloudResourceAudit.resource_id == rid)))
        assert sorted(events) == ["bound", "created", "unbound", "updated"]


def test_railway_check_uses_callers_oauth_and_plan_never_writes(db_ready, monkeypatch):  # noqa: F811
    admin = operator(monkeypatch)
    row = _seed()
    base = f"{HUB}/resources/{row.id}"
    check = f"{base}/check"
    plan = f"{base}/prepare"
    assert admin.post(check, data=_form(admin, FOOD, revision=1)).status_code == 409
    invoked = []

    def allowed(db, actor):
        assert actor == cloud_hub.require_operator.__globals__["operator_ids"]().pop()
        return "private-oauth"

    def inspect(token, project_id, service_id, environment_id):
        assert token == "private-oauth"
        assert (project_id, service_id, environment_id) == (
            FOOD_TARGET.project_id, FOOD_TARGET.service_id, FOOD_TARGET.environment_id,
        )
        invoked.append(token)
        return {"service": {"name": "Food_Porn"}, "instance": {"region": "region-1", "replicas": 1,
                "healthcheck_configured": True}, "deployment": {"status": "SUCCESS", "createdAt": "bad"},
                "token": "should-never-persist"}

    monkeypatch.setattr(cloud_hub, "authorized_connection", allowed)
    monkeypatch.setattr(cloud_hub, "inspect_binding", inspect)
    response = admin.post(check, data=_form(admin, FOOD, revision=1, bot_key="food_porn"), follow_redirects=False)
    assert response.status_code == 303
    page = admin.get(FOOD).text
    assert "SUCCESS" in page and "region-1" in page
    assert "private-oauth" not in page and "should-never-persist" not in _seed().snapshot_json
    assert admin.post(plan, data=_form(admin, FOOD, revision=2, level="ERROR")).status_code == 409
    assert admin.post(base + "/settings", data=_form(admin, revision=2, label=row.label, purpose="worker",
                                                    mode="prepare", enabled="true"),
                      follow_redirects=False).status_code == 303
    assert admin.post(plan, data=_form(admin, FOOD, revision=3, level="DEBUG")).status_code == 422
    assert admin.post(plan, data=_form(admin, FOOD, revision=3, level="ERROR", bot_key="food_porn"),
                      follow_redirects=False).status_code == 303
    assert "LOG_LEVEL = ERROR" in admin.get(FOOD).text
    assert invoked == ["private-oauth"]

    def fail(*args):
        raise RailwayInspectError("Never show upstream details")

    monkeypatch.setattr(cloud_hub, "inspect_binding", fail)
    assert admin.post(check, data=_form(admin, FOOD, revision=4, bot_key="food_porn"),
                      follow_redirects=False).status_code == 303
    assert "Не удалось прочитать ресурс" in admin.get(FOOD).text
    assert "Never show upstream" not in admin.get(FOOD).text


def test_optional_railway_write_is_scoped_confirmed_and_never_retried(db_ready, monkeypatch):  # noqa: F811
    admin = operator(monkeypatch)
    row = _seed()
    base = f"{HUB}/resources/{row.id}"
    requests = []
    monkeypatch.setattr(cloud_hub, "authorized_connection", lambda *args: "operator-oauth")
    monkeypatch.setattr(cloud_hub, "inspect_binding", lambda *args: {
        "instance": {"replicas": 1}, "deployment": {"status": "SUCCESS"},
    })

    def send(token, query, flags):
        from automation.cloud_railway_write import UPSERT_LOG_LEVEL
        assert token == "operator-oauth"
        assert query == UPSERT_LOG_LEVEL
        requests.append(flags)
        raise RailwayInspectError("lost response")

    monkeypatch.setattr("automation.cloud_railway_write._query", send)
    assert admin.post(base + "/check", data=_form(admin, revision=1), follow_redirects=False).status_code == 303
    assert admin.post(base + "/settings", data=_form(admin, revision=2, label=row.label, purpose="worker",
                                                    mode="prepare", enabled="true"),
                      follow_redirects=False).status_code == 303
    assert admin.post(base + "/prepare", data=_form(admin, revision=3, level="WARNING"),
                      follow_redirects=False).status_code == 303
    submit = base + "/submit"
    assert admin.post(submit, data=_form(admin, revision=4, confirm="ПОДТВЕРЖДАЮ")).status_code == 403
    monkeypatch.setenv("OMNI_CLOUD_RAILWAY_WRITE_RESOURCES", row.id)
    assert admin.post(submit, data=_form(admin, revision=4, confirm="нет")).status_code == 422
    assert admin.post(submit, data=_form(admin, revision=4, confirm="ПОДТВЕРЖДАЮ"),
                      follow_redirects=False).status_code == 303
    assert requests == [{"input": {
        "projectId": FOOD_TARGET.project_id, "serviceId": FOOD_TARGET.service_id,
        "environmentId": FOOD_TARGET.environment_id, "name": "LOG_LEVEL",
        "skipDeploys": True, "value": "WARNING",
    }}]
    assert _seed().write_state == "unknown"
    assert admin.post(submit, data=_form(admin, revision=4, confirm="ПОДТВЕРЖДАЮ")).status_code == 409
    assert len(requests) == 1


def test_cloud_hub_forms_on_360px(db_ready, monkeypatch):  # noqa: F811
    import os
    import socket
    import threading
    import time
    from pathlib import Path

    import pytest
    import uvicorn

    browser_api = pytest.importorskip("playwright.sync_api")
    admin = operator(monkeypatch)
    with browser_api.sync_playwright() as playwright:
        chromium = os.getenv("OMNI_TEST_CHROMIUM") or playwright.chromium.executable_path
        if not Path(chromium).is_file():
            if os.getenv("OMNI_REQUIRE_WEB_BROWSER"):
                pytest.fail("Chromium unavailable")
            pytest.skip("Chromium unavailable")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(.05)
            assert server.started
            origin = f"http://127.0.0.1:{port}"
            with playwright.chromium.launch(executable_path=chromium, args=["--no-sandbox"]) as browser:
                page = browser.new_page(viewport={"width": 360, "height": 780}, is_mobile=True, has_touch=True)
                page.context.add_cookies([{"name": k, "value": v, "url": origin} for k, v in admin.cookies.items()])
                page.goto(origin + HUB)
                assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
                page.get_by_role("link", name="Google Cloud Run", exact=True).click()
                page.get_by_label("Название", exact=True).first.fill("Cloud Run test UI")
                page.get_by_label("ID проекта Google Cloud", exact=False).fill("demo-test")
                page.get_by_label("Регион", exact=False).first.fill("europe-west1")
                page.get_by_label("Имя сервиса", exact=False).fill("ui-smoke")
                page.get_by_role("button", name="Добавить в реестр").click()
                page.get_by_role("heading", name="Cloud Run test UI").wait_for()
                assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
                page.goto(origin + WEB)
                page.get_by_label("Подключить из реестра").select_option(label="Cloud Run test UI · Google Cloud Run")
                page.get_by_role("button", name="Привязать", exact=True).click()
                page.get_by_role("heading", name="Cloud Run test UI").wait_for()
                assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
                if shot := os.getenv("OMNI_CLOUD_HUB_SCREENSHOT"):
                    page.screenshot(path=shot, full_page=True)
        finally:
            server.should_exit = True
            thread.join(5)


def test_write_adapter_requires_explicit_provider_acceptance(monkeypatch):
    import pytest

    from automation import cloud_railway_write as writer

    target = {"project_id": "project", "service_id": "service", "environment_id": "environment"}
    monkeypatch.setattr(writer, "_query", lambda *args: {"variableUpsert": True})
    assert writer.stage_log_level("test-oauth", target, "INFO") is None
    monkeypatch.setattr(writer, "_query", lambda *args: {"variableUpsert": False})
    with pytest.raises(RailwayInspectError):
        writer.stage_log_level("test-oauth", target, "INFO")
