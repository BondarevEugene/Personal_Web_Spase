"""First-party registry, protected Swagger and read-only Railway preview."""

import os
import socket
import time
from datetime import UTC, datetime
from pathlib import Path
from threading import Thread

import pytest
import uvicorn
from fastapi.testclient import TestClient
from test_bot_passport import setup_food
from test_creative_content_studio import db_ready, registered  # noqa: F401
from test_management_report import fixture_data

from portal import fleet_direct
from routers import bot_directory
from server import app

API = "/api/v1/bots"
BOT = API + "/food_porn"
DOCS = "/admin/bots/api"
REGISTRY = "/admin/fleet/registry"


def test_registry_docs_and_data_require_operator(db_ready, monkeypatch):  # noqa: F811
    owner, _ = setup_food(monkeypatch)
    guest = TestClient(app)
    other = registered("registryvisitor")
    assert guest.get(DOCS, follow_redirects=False).headers["location"] == "/account/login?next=" + DOCS
    assert guest.get(REGISTRY, follow_redirects=False).status_code == 303
    for path in (API, BOT, BOT + "/health", BOT + "/stats", BOT + "/railway-preview?level=INFO", DOCS + "/openapi.json"):
        assert guest.get(path).status_code == 401
        assert other.get(path).status_code == 403
    for path in (REGISTRY, DOCS):
        assert other.get(path).status_code == 403
    schema = owner.get(DOCS + "/openapi.json")
    assert schema.status_code == 200 and schema.headers["cache-control"] == "private, no-store"
    paths = set(schema.json()["paths"])
    assert paths == {API, API + "/{bot_id}", *(API + "/{bot_id}/" + end for end in ("health", "stats", "railway-preview"))}
    assert all(set(route) == {"get"} for route in schema.json()["paths"].values())
    assert not paths.intersection(guest.get("/openapi.json").json()["paths"])
    docs = owner.get(DOCS)
    assert "swagger-ui-dist@5.36.0" in docs.text and 'integrity="sha384-' in docs.text
    assert "connect-src 'self'" in docs.headers["content-security-policy"]


def test_real_signal_and_stats_do_not_expose_finance_or_contacts(db_ready, monkeypatch):  # noqa: F811
    owner, _ = setup_food(monkeypatch)
    data = fixture_data(datetime.now(UTC))
    data["payment_raw"] = "do-not-send-orders"
    monkeypatch.setattr(bot_directory.management_report, "fetch_operations", lambda *_: data)
    registration = owner.get(API).json()["bots"]
    assert [row["id"] for row in registration] == ["food_porn", "numerologicsbot"]
    assert registration[0]["telegram_id"] == 456
    assert registration[1]["telegram_id"] is None and registration[1]["public_origin"] is None
    numerologics = API + "/numerologicsbot"
    assert owner.get(numerologics + "/health").json()["selected_graph_version"] is None
    assert owner.get(numerologics + "/stats").json()["state"] == "unconfigured"
    assert owner.get(numerologics + "/railway-preview?level=INFO").status_code == 404
    assert registration[0]["railway"]["environment"] == "production"
    health = owner.get(BOT + "/health").json()
    assert health["state"] == "fresh" and health["last_signal_utc"].endswith(" UTC")
    stats = owner.get(BOT + "/stats?days=7")
    value = stats.json()
    assert value["state"] == "fresh" and value["days"] == 7 and value["current"]["menu"]["conversion_pct"] == 30
    for word in ("do-not-send-orders", "finance", "phone", "secret", "token"):
        assert word not in stats.text.casefold()
    assert owner.get(API + "/arbitrary-client/health").status_code == 404
    assert owner.get(BOT + "/stats?days=10").status_code == 422
    monkeypatch.setattr(bot_directory.management_report, "fetch_operations", lambda *_: None)
    unknown = owner.get(BOT + "/stats").json()
    assert unknown["state"] == "unavailable" and unknown["current"] is None
    monkeypatch.delenv(fleet_direct.SECRET_ENV)
    assert owner.get(BOT + "/stats").json()["state"] == "unconfigured"


def test_railway_preview_is_typed_and_has_no_write_method(db_ready, monkeypatch):  # noqa: F811
    owner, _ = setup_food(monkeypatch)
    route = BOT + "/railway-preview"
    response = owner.get(route, params={"level": "WARNING"})
    expected = response.json()
    assert expected["variable"] == "LOG_LEVEL" and expected["proposed"] == "WARNING"
    assert expected["applied"] is False and expected["current"] is None
    assert owner.get(route, params={"level": "DEBUG"}).status_code == 422
    assert owner.post(route, json={"level": "WARNING", "service_id": "external"}).status_code == 405
    view = owner.get(REGISTRY, params={"level": "WARNING"})
    assert view.status_code == 200 and "LOG_LEVEL=WARNING" in view.text and "План не применён" in view.text


def test_swagger_try_out_sends_authenticated_get(db_ready, monkeypatch):  # noqa: F811
    owner, _ = setup_food(monkeypatch)
    dist_dir = os.getenv("OMNI_SWAGGER_DIST")
    if not dist_dir:
        pytest.skip("Offline Swagger browser assets not supplied")
    assets = Path(dist_dir)
    browser_api = pytest.importorskip("playwright.sync_api")
    with socket.socket() as listener, browser_api.sync_playwright() as playwright:
        chromium = os.getenv("OMNI_TEST_CHROMIUM") or playwright.chromium.executable_path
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
            with playwright.chromium.launch(executable_path=chromium) as browser:
                page = browser.new_page(viewport={"width": 360, "height": 780})
                page.context.add_cookies([{"name": k, "value": v, "url": origin} for k, v in owner.cookies.items()])

                def pinned_asset(route):
                    name = route.request.url.rsplit("/", 1)[-1]
                    route.fulfill(path=assets / name, headers={"access-control-allow-origin": "*"})

                page.route("https://cdn.jsdelivr.net/npm/swagger-ui-dist@5.36.0/*", pinned_asset)
                page.goto(origin + "/sitemap")
                page.get_by_role("searchbox", name="Поиск по карте").fill("Swagger")
                page.get_by_role("link", name="API ботов · Swagger").click()
                page.wait_for_url("**" + DOCS)
                operation = page.locator(".opblock").filter(has_text="Список собственных ботов")
                operation.locator(".opblock-summary").click()
                operation.get_by_role("button", name="Try it out").click()
                with page.expect_response(lambda res: res.url == origin + "/api/v2/bots") as response:
                    operation.get_by_role("button", name="Execute", exact=True).click()
                assert response.value.status == 200
                assert response.value.json()["bots"][0]["id"] == "food_porn"
                # The original reported failure: a demo body without its two
                # required path values. Swagger must execute the matched example.
                preview = page.locator(".opblock").filter(has_text="Проверить и проиграть граф без публикации")
                preview.locator(".opblock-summary").click()
                preview.get_by_role("button", name="Try it out").click()
                with page.expect_response(lambda res: res.url == origin + "/api/v2/bots/web_factory/scenarios/web-factory-confirmation/preview") as res:
                    preview.get_by_role("button", name="Execute", exact=True).click()
                assert res.value.status == 200
                assert res.value.json()["external_calls"] is False

                # Guided real IDs: registry -> scenario list -> graph -> preview.
                page.locator("#dp-load").click()
                page.locator("#dp-bot").select_option("web_factory")
                page.locator("#dp-resource").select_option("scenarios")
                page.locator("#dp-execute").click()
                page.locator("#dp-scenario").select_option("web-factory-confirmation")
                page.locator("#dp-graph").click()
                page.locator("#dp-preview").wait_for(state="visible")
                before = owner.get("/api/v2/bots/web_factory/scenarios/web-factory-confirmation").json()
                assert '"graph"' in page.locator("#dp-body").input_value()
                with page.expect_response(lambda res: res.url.endswith("/web-factory-confirmation/preview")) as res:
                    page.locator("#dp-preview").click()
                assert res.value.status == 200 and res.value.json()["external_calls"] is False
                page.wait_for_function("document.getElementById('dp-status').textContent.includes('без внешних')")
                page.locator("#dp-code-panel summary").click()
                assert "web-factory-confirmation/preview" in page.locator("#dp-code").inner_text()
                assert "$OMNI_API_KEY" in page.locator("#dp-code").inner_text()
                assert owner.get("/api/v2/bots/web_factory/scenarios/web-factory-confirmation").json() == before
                page.locator("#dp-bot").select_option("numerologicsbot")
                assert page.locator("#dp-preview-panel").is_hidden()
                assert "scenarios" not in page.locator("#dp-resource option").evaluate_all("(opts) => opts.map(o => o.value)")
                page.locator("#dp-resource").select_option("card")
                with page.expect_response(lambda res: res.url.endswith("/api/v2/bots/numerologicsbot")) as res:
                    page.locator("#dp-execute").click()
                assert res.value.status == 200 and res.value.json()["id"] == "numerologicsbot"
                page.locator("#dp-resource").select_option("pdf-metrics")
                with page.expect_response(lambda res: res.url.endswith("/numerologicsbot/pdf-metrics")) as res:
                    page.locator("#dp-execute").click()
                assert res.value.status == 200
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), page.evaluate("Array.from(document.querySelectorAll('body *')).filter(e => e.getBoundingClientRect().right > innerWidth + 2).slice(0,25).map(e => [e.tagName, e.id, String(e.className), Math.round(e.getBoundingClientRect().right)])")
                page.set_viewport_size({"width": 1440, "height": 900})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), page.evaluate("Array.from(document.querySelectorAll('body *')).filter(e => e.getBoundingClientRect().right > innerWidth + 2).slice(0,25).map(e => [e.tagName, e.id, String(e.className), Math.round(e.getBoundingClientRect().right)])")
        finally:
            server.should_exit = True
            thread.join(5)


def test_swagger_explains_parameters_models_statuses_and_examples():
    schema = bot_directory.api_schema()
    paths = schema["paths"]
    stats = paths[API + "/{bot_id}/stats"]["get"]
    assert stats["description"]
    bot_id, days = stats["parameters"]
    assert bot_id["name"] == "bot_id" and "Не Telegram ID" in bot_id["description"]
    assert days["name"] == "days" and days["schema"]["default"] == "30"
    assert set(days["schema"]["enum"]) == {"7", "30", "90"}
    assert set(stats["responses"]) == {"200", "401", "403", "404", "422"}
    assert "Cache-Control" in stats["responses"]["200"]["headers"]
    reply = stats["responses"]["200"]["content"]["application/json"]["examples"]
    assert reply["fresh"]["value"]["current"]["gift"]["created"] == 0
    assert reply["unavailable"]["value"]["current"] is None
    props = schema["components"]["schemas"]["ProductCounts"]["properties"]
    assert "не сумма денег" in props["paid_cash"]["description"]
    assert "нулевом знаменателе" in props["conversion_pct"]["description"]
    preview = paths[API + "/{bot_id}/railway-preview"]["get"]
    assert preview["parameters"][1]["required"] is True
    assert {item["name"] for item in preview["parameters"]} == {"bot_id", "level"}
    assert preview["responses"]["200"]["content"]["application/json"]["examples"]["plan"]["value"]["applied"] is False
    assert all(method["get"]["description"] for method in paths.values())
