"""Exercise the actual Bot Lab page and APIs, substituting Railway only."""
import os

import pytest
from test_railway_resource_bindings import (
    ENVIRONMENT,
    PROJECT,
    ROOT,
    SERVICE,
    connect,
    create_plan,
    csrf,
    db_ready,  # noqa: F401
    register,
    sample_provider,
)

from automation.railway_inspection import RailwayInspectError


def test_phone_operator_checks_bound_service_without_mutating_railway(db_ready, monkeypatch):  # noqa: F811
    playwright = pytest.importorskip("playwright.sync_api")
    c = register("lab_browser")
    connect("lab_browser")
    plan = create_plan(c, "lab-browser-byoc")
    inspections = []

    def inspect(token, project, service, environment):
        inspections.append(service)
        if len(inspections) == 3:
            raise RailwayInspectError("Railway inspection unavailable")
        return sample_provider(token, project, service, environment)

    monkeypatch.setattr("api.railway_resources.inspect_binding", inspect)
    response = c.post(ROOT + "/bindings", headers=csrf(c), json={
        "plan_id": plan, "project_id": PROJECT, "service_id": SERVICE,
        "environment_id": ENVIRONMENT,
    })
    assert response.status_code == 200

    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("BOT_LAB_CHROMIUM") or None,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        page = browser.new_page(viewport={"width": 320, "height": 780}, is_mobile=True, has_touch=True)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def serve(route):
            req = route.request
            # Serve real app HTML, JS, CSS and API responses over an isolated fake host.
            path = req.url.removeprefix("http://testserver")
            res = c.request(
                req.method, path, follow_redirects=False,
                headers={k: v for k, v in req.headers.items() if k == "x-omni-csrf"},
            )
            headers = {k: v for k, v in res.headers.items() if k not in {
                "content-length", "content-encoding", "set-cookie",
            }}
            route.fulfill(status=res.status_code, headers=headers, body=res.content)

        page.route("http://testserver/**", serve)
        page.goto("http://testserver/bots/lab", wait_until="domcontentloaded")
        workbench = page.locator("#lab-resource-workbench")
        playwright.expect(workbench).to_be_hidden()
        page.locator("#lab-plans-list").get_by_role("button", name="railway-client").click()
        report = page.locator("#lab-resource-report")
        check = workbench.get_by_role("button", name="Проверить статус в Railway")
        playwright.expect(report).to_contain_text("Сохранённый статус")
        playwright.expect(page.locator("#lab-app-signal")).to_contain_text("Сигнал не подключён")
        page.get_by_text("Настроить сигнал приложения", exact=True).click()
        page.get_by_role("button", name="Выдать ключ").click()
        playwright.expect(page.locator("#lab-app-signal")).to_contain_text("Ожидаем первый сигнал")
        playwright.expect(page.locator("#lab-signal-once")).to_be_visible()
        assert len(page.locator("#lab-signal-key").input_value()) == 64
        page.get_by_text("Настроить сигнал приложения", exact=True).click()
        playwright.expect(page.locator("#lab-signal-key")).to_have_value("")
        check.click()
        playwright.expect(report).to_contain_text("Bot worker")
        playwright.expect(report).to_contain_text("Ответ самого бота не проверялся")
        check.click()
        playwright.expect(report).to_contain_text("Показан сохранённый статус")
        journal = page.locator("#lab-diagnostic-journal")
        playwright.expect(journal).to_contain_text("Railway не ответил")
        playwright.expect(journal).to_contain_text("Деплой успешен")
        journal.get_by_role("button", name="Только сбои").click()
        playwright.expect(journal).not_to_contain_text("Деплой успешен")
        assert len(inspections) == 3
        assert not errors
        for width in (320, 390, 1440):
            page.set_viewport_size({"width": width, "height": 780})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        browser.close()
