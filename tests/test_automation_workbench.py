"""One real Studio graph: catalogue, mapping validation, draft run, import/export."""
import json
import os
import socket
import time
from pathlib import Path
from threading import Thread

import pytest
import uvicorn
from fastapi.testclient import TestClient
from test_automation_api import csrf, db_ready, register  # noqa: F401

from automation.engine import WorkflowDefinition, execute
from server import app

API = "/api/v1/automation"
STUDIO = API + "/studio"

DEFINITION = {
    "name": "Тест маршрута",
    "start": "incoming",
    "nodes": [
        {"id": "incoming", "kind": "trigger", "next": "check", "config": {}},
        {"id": "check", "kind": "condition", "true_target": "vip", "false_target": "regular",
         "config": {"variable": "priority", "operator": "equals", "value": True}},
        {"id": "vip", "kind": "set", "next": "sheet", "config": {"variable": "tag", "value": "priority"}},
        {"id": "regular", "kind": "set", "next": "sheet", "config": {"variable": "tag", "value": "regular"}},
        {"id": "sheet", "kind": "google_sheets", "next": "finish",
         "config": {"action": "append", "spreadsheet_id": "DEMO_SHEET_ID_1234567890",
                    "range": "Sheet1!A1", "rows": [["{{reference}}", "{{tag}}"]],
                    "credential": "OMNI_CREDENTIAL_GOOGLE", "save_as": "sheet"}},
        {"id": "finish", "kind": "end", "config": {}},
    ],
}


def clone():
    return json.loads(json.dumps(DEFINITION))


def test_catalog_exposes_only_actual_engine_operations_and_real_links():
    response = TestClient(app).get(STUDIO + "/catalog")
    assert response.status_code == 200
    providers = {row["key"]: row for row in response.json()["providers"]}
    assert len(providers) == 24
    assert sum(len(item["operations"]) for item in providers.values()) == 7
    for key in ("gmail", "whatsapp", "messenger", "notion", "github", "wayforpay"):
        assert providers[key]["availability"] == "catalog_only" and not providers[key]["operations"]
    assert providers["telegram"]["availability"] == "separate"
    assert providers["telegram"]["workspace_url"] == "/architect"
    assert providers["google_sheets"]["operations"][0]["config"]["action"] == "append"
    assert len(providers["google_sheets"]["described"]) == 2
    assert providers["instagram"]["operations"][0]["config"]["action"] == "publish_image"


def test_owner_connection_readiness_is_scoped_and_not_provider_execution(db_ready, monkeypatch):  # noqa: F811
    stranger = TestClient(app)
    assert stranger.get(STUDIO + "/session").status_code == 401
    assert stranger.get(STUDIO + "/readiness").status_code == 401
    first = register("workbench_first")
    second = register("workbench_second")
    assert first.get(STUDIO + "/session").json()["scope"] != second.get(STUDIO + "/session").json()["scope"]
    monkeypatch.setenv("OMNI_CREDENTIAL_GOOGLE", "demo-test-only-secret")
    monkeypatch.setattr("automation.connection_health.probe", lambda *a, **k: pytest.fail("provider was called"))
    result = first.post(API + "/connections", headers=csrf(first), json={
        "label": "First test registry entry", "provider": "google_sheets"})
    assert result.status_code == 201
    data = first.get(STUDIO + "/readiness")
    assert data.status_code == 200
    assert data.headers["cache-control"] == "private, no-store"
    assert data.json()["network_calls"] == 0 and not data.json()["oauth_used_for_engine_execution"]
    sheet = next(row for row in data.json()["connectors"] if row["kind"] == "google_sheets")
    assert sheet["credential_configured"] is True and sheet["gate"] == "operator_gate_blocked"
    assert sheet["connections"][0]["stored_status"] == "pending_setup"
    assert "demo-test-only-secret" not in data.text and "OMNI_CREDENTIAL_GOOGLE" not in data.text
    assert "First test registry entry" not in second.get(STUDIO + "/readiness").text


@pytest.mark.parametrize("priority,tag", [(True, "priority"), (False, "regular")])
def test_preview_exact_branch_and_parameters_without_network_or_run_rows(db_ready, monkeypatch, priority, tag):  # noqa: F811
    owner = register("workbench_preview")
    monkeypatch.setattr("automation.engine.public_host", lambda *a, **k: pytest.fail("DNS/network preflight"))
    headers = csrf(owner)
    payload = {"definition": DEFINITION, "input": {"priority": priority, "reference": "DEMO-01"}}
    assert owner.post(STUDIO + "/preview", json=payload).status_code == 403
    assert owner.post(STUDIO + "/preview", headers=headers, json={**payload, "live": True}).status_code == 422
    response = owner.post(STUDIO + "/preview", headers=headers, json=payload)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["review"]["valid"] and data["result"]["status"] == "completed"
    assert not data["saved"] and not data["external_calls_executed"]
    sheet = next(row for row in data["result"]["trace"] if row["node"] == "sheet")
    assert sheet["outcome"] == "dry_run"
    assert json.loads(sheet["parameter_preview"])["rows"] == [["DEMO-01", tag]]
    assert "credential" not in json.loads(sheet["parameter_preview"])
    assert owner.get(API + "/workflows").json()["workflows"] == []
    direct = execute(WorkflowDefinition.model_validate(DEFINITION), payload["input"])
    assert not any("parameter_preview" in item for item in direct.trace)
    with pytest.raises(ValueError, match="dry-run"):
        execute(WorkflowDefinition.model_validate(DEFINITION), payload["input"], live=True, preview_details=True)


def test_missing_mapping_in_one_branch_and_cycle_block_preview(db_ready):  # noqa: F811
    owner = register("workbench_invalid")
    broken = clone()
    broken["nodes"][3]["config"]["variable"] = "other"
    payload = {"definition": broken, "input": {"priority": True, "reference": "DEMO"}}
    response = owner.post(STUDIO + "/preview", headers=csrf(owner), json=payload)
    assert response.status_code == 200
    result = response.json()
    assert result["result"] is None
    assert any(issue["code"] == "mapping" and issue["node"] == "sheet" for issue in result["review"]["issues"])
    cycle = clone()
    cycle["nodes"][2]["next"] = "check"
    result = owner.post(STUDIO + "/preview", headers=csrf(owner), json={
        **payload, "definition": cycle}).json()
    assert result["result"] is None
    assert any(issue["code"] == "cycle" for issue in result["review"]["issues"])


def test_portable_export_import_and_existing_revision_save(db_ready):  # noqa: F811
    owner = register("workbench_export")
    headers = csrf(owner)
    response = owner.post(STUDIO + "/export", headers=headers, json={"definition": DEFINITION})
    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    assert "OMNI_CREDENTIAL" not in response.text
    imported = owner.post(STUDIO + "/import", headers=headers, json={"definition": response.json()})
    assert imported.status_code == 200 and imported.json()["saved"] is False
    assert owner.get(API + "/workflows").json()["workflows"] == []
    definition = imported.json()["definition"]
    saved = owner.post(API + "/workflows", headers=headers, json={"definition": definition}).json()
    assert saved["revision"] == 1
    route = API + "/workflows/" + saved["id"]
    update = owner.put(route, headers=headers, json={"definition": definition, "revision": 1})
    assert update.status_code == 200 and update.json()["revision"] == 2
    assert owner.put(route, headers=headers, json={"definition": definition, "revision": 1}).status_code == 409
    secret = clone()
    secret["nodes"][4] = {"id": "sheet", "kind": "http", "next": "finish", "config": {
        "method": "POST", "url": "https://example.com", "body": {"api_key": "not-a-real-key"}}}
    assert owner.post(STUDIO + "/export", headers=headers, json={"definition": secret}).status_code == 422
    preview = owner.post(STUDIO + "/preview", headers=headers, json={"definition": secret,
                         "input": {"priority": True, "reference": "DEMO"}})
    assert preview.status_code == 200 and preview.json()["result"] is None
    assert "not-a-real-key" not in preview.text


def test_browser_builder_roundtrip(db_ready):  # noqa: F811
    register("workbench_browser")
    playwright = pytest.importorskip("playwright.sync_api")
    with socket.socket() as listener, playwright.sync_playwright() as browser_api:
        binary = os.getenv("OMNI_TEST_CHROMIUM") or browser_api.chromium.executable_path
        if not Path(binary).exists():
            if os.getenv("OMNI_REQUIRE_WEB_BROWSER") == "1":
                pytest.fail("Chromium required")
            pytest.skip("Chromium unavailable")
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="warning"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(.02)
            assert server.started
            with browser_api.chromium.launch(executable_path=binary,
                                             args=["--no-sandbox", "--disable-dev-shm-usage"]) as browser:
                for width in (320, 390, 1440):
                    page = browser.new_page(viewport={"width": width, "height": 900})
                    page.route("**/*", lambda route: (
                        route.continue_() if route.request.url.startswith(origin) else route.abort()
                    ))
                    errors = []
                    page.on("pageerror", lambda error, errors=errors: errors.append(str(error)))
                    page.on("dialog", lambda dialog: dialog.accept())
                    page.goto(origin + "/account/login")
                    page.locator('input[name="login"]').fill("workbench_browser")
                    page.locator('input[name="password"]').fill("Strong-Test-Password-2026")
                    page.locator('form[action="/account/login"] button').click()
                    page.wait_for_url(origin + "/account**")
                    page.goto(origin + "/automation/studio")
                    playwright.expect(page.locator(".auto-catalog-card")).to_have_count(6)
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    page.locator("#auto-new").click()
                    page.locator("#auto-catalog-search").fill("Google Sheets")
                    playwright.expect(page.locator(".auto-catalog-card")).to_have_count(1)
                    page.locator('[data-operation="sheets-append"]').click()
                    playwright.expect(page.locator(".auto-node.kind-google_sheets")).to_have_count(1)
                    assert page.locator(".auto-node").evaluate_all("""items=>items.every((node,i)=>{
                       const a=node.getBoundingClientRect();return items.slice(i+1).every(other=>{
                        const b=other.getBoundingClientRect();
                        return a.right<=b.left||b.right<=a.left||a.bottom<=b.top||b.bottom<=a.top;
                       });
                    })""")
                    assert page.locator(".auto-output").evaluate_all("""ports=>ports.every(port=>{
                      const p=port.getBoundingClientRect(),r=port.closest('.auto-output-row').getBoundingClientRect();
                      return Math.abs(p.top+p.height/2-(r.top+r.height/2))<2;
                    })""")
                    page.get_by_label("ID таблицы").fill("DEMO_SHEET_ID_1234567890")
                    page.get_by_label("ID таблицы").press("Tab")
                    page.get_by_label("Строка 1, ячейка 1").fill("{{reference}}")
                    page.get_by_label("Строка 1, ячейка 1").press("Tab")
                    page.locator("#auto-preview").click()
                    playwright.expect(page.locator("#auto-trace")).to_contain_text("Завершено")
                    page.locator(".auto-parameter-preview summary").click()
                    playwright.expect(page.locator(".auto-parameter-preview pre")).to_contain_text("DEMO-001")
                    page.locator("#auto-save").click()
                    playwright.expect(page.locator("#auto-version-state")).to_contain_text("r1")
                    page.locator(".auto-toolbar-more summary").click()
                    with page.expect_download() as item:
                        page.locator("#auto-export").click()
                    assert item.value.suggested_filename.endswith(".json")
                    file = item.value.path()
                    assert "OMNI_CREDENTIAL" not in Path(file).read_text()
                    page.locator("#auto-import").set_input_files(file)
                    playwright.expect(page.locator("#auto-version-state")).to_contain_text("Новый черновик")
                    assert not errors, errors
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    page.close()
        finally:
            server.should_exit = True
            thread.join(timeout=5)
