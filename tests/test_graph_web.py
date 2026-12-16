"""The browser artifact is private, pinned, portable, and never sends answers."""

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_builder_projects import BASE, csrf, db_ready, register  # noqa: F401

from api.simple_builder import Scenario, SimulationRequest, simulate_scenario
from server import app

GRAPH = {
    "name": "Веб-демо: заявка", "start": "choice",
    "nodes": [
        {"id": "choice", "kind": "choice", "text": "Показать форму?",
         "options": [{"label": "Да", "target": "ask"}, {"label": "Нет", "target": "stop"}]},
        {"id": "ask", "kind": "input", "text": "Как к вам обращаться?", "variable": "name", "next": "tag"},
        {"id": "tag", "kind": "set_variable", "variable": "label", "value": "Гость {{name}}", "next": "gate"},
        {"id": "gate", "kind": "condition", "variable": "label", "operator": "contains", "value": "Демо",
         "true_target": "photo", "false_target": "stop"},
        {"id": "photo", "kind": "photo", "text": "Иллюстрация", "media": "https://assets.example.test/private",
         "next": "done"},
        {"id": "done", "kind": "end", "text": "Принято: {{label}}"},
        {"id": "stop", "kind": "end", "text": "Без заявки"},
    ],
}


@pytest.fixture
def preview(db_ready):  # noqa: F811
    owner = register("web_owner", "web-owner@builder.test")
    other = register("web_other", "web-other@builder.test")
    project = owner.post(BASE, headers=csrf(owner), json={"scenario": GRAPH}).json()
    ident, revision = project["id"], project["revision"]
    root = f"/account/graph-project/{ident}"
    endpoint = root + "/checks/web"
    url = f"{endpoint}?revision={revision}"
    return owner, other, ident, revision, root, url


def test_web_preview_scope_and_exact_revision(preview):
    owner, other, ident, revision, root, url = preview
    assert "Открыть веб-демо" in owner.get(root + "/checks").text
    assert TestClient(app).get(url).status_code == 401
    assert other.get(url + "&download=1").status_code == 404
    assert owner.get(root + "/checks/web").status_code == 422

    result = owner.get(url)
    assert result.status_code == 200
    assert result.headers["cache-control"] == "no-store"
    assert result.headers["x-omni-project-revision"] == revision
    assert "sandbox allow-scripts" in result.headers["content-security-policy"]
    assert "connect-src 'none'" in result.headers["content-security-policy"]
    assert "content-disposition" not in result.headers
    assert "assets.example.test" not in result.text
    assert not result.headers.get("set-cookie")
    download = owner.get(url + "&download=1")
    assert download.headers["content-disposition"] == f'attachment; filename="omnifactory-web-{revision[:12]}.html"'

    owner.get(root + "/versions")
    saved = owner.post(root + "/versions", follow_redirects=False, data={
        "csrf_token": owner.cookies["omni_portal_csrf"], "expected": revision, "label": "До правки",
    })
    assert saved.status_code == 303
    changed = owner.put(f"{BASE}/{ident}", headers={**csrf(owner), "If-Match": revision},
                        json={"scenario": {**GRAPH, "name": "Обновлённый черновик"}})
    assert changed.status_code == 200
    assert owner.get(url).status_code == 409
    exact = owner.get(url + "&version=1")
    assert exact.status_code == 200 and "Версия 1" in exact.text
    assert "Обновлённый черновик" not in exact.text
    assert owner.get(url + "&version=99").status_code == 404


@pytest.mark.parametrize("portable", [False, True])
def test_web_dialog_in_chromium(preview, tmp_path, portable):
    playwright = pytest.importorskip("playwright.sync_api")
    owner, _, _, _, _, url = preview
    response = owner.get(url + ("&download=1" if portable else ""))
    expected = simulate_scenario(SimulationRequest(
        scenario=Scenario.model_validate(GRAPH), choices={"choice": 0}, inputs={"ask": "Демо"},
    ))
    assert expected["status"] == "completed"
    requests = []
    errors = []
    with playwright.sync_playwright() as browser_api:
        executable = os.getenv("OMNI_TEST_CHROMIUM") or browser_api.chromium.executable_path
        if not Path(executable).exists():
            if os.getenv("OMNI_REQUIRE_WEB_BROWSER"):
                pytest.fail("Chromium not installed")
            pytest.skip("Chromium not installed; use playwright install chromium")
        browser = browser_api.chromium.launch(executable_path=executable)
        page = browser.new_page(viewport={"width": 320, "height": 720}, is_mobile=True)
        page.on("request", lambda request: requests.append(request.url))
        page.on("pageerror", lambda exception: errors.append(str(exception)))
        if portable:
            artifact = tmp_path / "demo.html"
            artifact.write_bytes(response.content)
            target = artifact.as_uri()
            page.context.set_offline(True)
        else:
            target = "https://omni.example.test/demo"
            page.route(target, lambda route: route.fulfill(
                status=200, headers=dict(response.headers), body=response.content,
            ))
            page.route("https://assets.example.test/**", lambda route: route.abort())
        page.goto(target)
        page.get_by_role("button", name="Да", exact=True).click()
        field = page.get_by_role("textbox", name="Ваш ответ")
        send = page.get_by_role("button", name="Ответить")
        field.fill("   ")
        send.click()
        playwright.expect(page.get_by_role("status")).to_have_text(
            "Введите от 1 до 300 символов, не только пробелы."
        )
        field.fill("Демо")
        send.click()
        playwright.expect(page.get_by_role("status")).to_have_text("Диалог завершён.")
        assert page.get_by_text(expected["trace"][-1]["text"], exact=True).count() == 1
        assert page.get_by_text("Фото не загружается в офлайн-демо.").count() == 1
        assert page.evaluate("document.documentElement.scrollWidth") <= 320
        page.get_by_role("button", name="Начать заново").click()
        page.get_by_role("button", name="Нет", exact=True).click()
        assert page.get_by_text("Без заявки", exact=True).count() == 1
        assert page.get_by_text(expected["trace"][-1]["text"], exact=True).count() == 0
        page.get_by_role("button", name="Начать заново").click()
        page.get_by_role("button", name="Да", exact=True).click()
        field.fill("Демо")
        field.press("Enter")
        playwright.expect(page.get_by_role("status")).to_have_text("Диалог завершён.")
        assert requests == [target]
        assert not errors
        browser.close()
