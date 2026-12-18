"""Private workflow canvas, branching, revisioned drafts and real browser controls."""
import os
import socket
import time
from pathlib import Path
from threading import Thread

import pytest
import uvicorn
from fastapi.testclient import TestClient
from test_builder_projects import csrf, db_ready, register  # noqa: F401

from automation.engine import ConnectorExecutor, execute
from automation.process_canvas import template, to_workflow
from server import app

PATH = "/automation/canvas"


def block(canvas, ident):
    return next(b for b in canvas["blocks"] if b["id"] == ident)


def test_canvas_routes_and_sandbox(db_ready, monkeypatch):  # noqa: F811
    owner = register("canvas_owner", "canvas-owner@test.invalid")
    assert TestClient(app).get(PATH, follow_redirects=False).status_code == 303
    page = owner.get(PATH)
    assert page.status_code == 200
    assert "Полотно процессов" in page.text and page.headers["cache-control"] == "no-store"
    assert 'href="/automation/canvas"' in owner.get("/builder-pro").text
    headers = csrf(owner)
    canvas = template().model_dump()
    monkeypatch.setattr(ConnectorExecutor, "perform", lambda *a, **kw: pytest.fail("external connector used"))
    for fixture, expected in [
        ("known", ["event", "lookup", "known", "create", "confirm", "done"]),
        ("guest", ["event", "lookup", "known", "contact", "done"]),
        ("failure", ["event", "lookup", "known", "create", "alert", "done"]),
    ]:
        payload = {"canvas": canvas, "fixture": fixture}
        response = owner.post(PATH + "/run", headers=headers, json=payload)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["status"] == "completed" and result["external_calls"] is False
        assert [t["node"] for t in result["trace"]] == expected
    assert owner.post(PATH + "/run", json=payload).status_code == 403
    assert owner.post(PATH + "/run", headers=headers, json={**payload, "live": True}).status_code == 422
    with pytest.raises(ValueError, match="изолированный"):
        execute(to_workflow(template()), live=True)
    block(canvas, "event")["value"] = "web"
    result = owner.post(PATH + "/run", headers=headers, json={"canvas": canvas, "fixture": "known"}).json()
    assert result["trace"][2]["target"] == "contact"
    block(canvas, "lookup")["value"] = "email"
    result = owner.post(PATH + "/run", headers=headers, json={"canvas": canvas, "fixture": "known"}).json()
    assert result["trace"][2]["target"] == "create"
    block(canvas, "create")["links"].pop("false_target")
    result = owner.post(PATH + "/run", headers=headers, json={"canvas": canvas, "fixture": "known"}).json()
    assert result["status"] == "failed" and result["trace"][-1]["node"] == "create"


def test_workspace_login_returns_only_to_known_pages(db_ready):  # noqa: F811
    register("canvas_login", "canvas-login@test.invalid")
    guest = TestClient(app)
    for page in (PATH, "/bots/lab"):
        response = guest.get(page, follow_redirects=False)
        assert response.headers["location"] == f"/account/login?next={page}"
        login = guest.get(response.headers["location"], params={"next": page, "lang": "uk"})
        assert f'name="next" value="{page}"' in login.text
    invalid_targets = ("//example.test", "https://example.test", "/automation/canvas?next=//example.test")
    for target in invalid_targets:
        login = guest.get("/account/login", params={"next": target})
        assert 'name="next"' not in login.text
        result = guest.post("/account/login", data={
            "csrf_token": guest.cookies["omni_portal_csrf"], "next": target,
            "login": "canvas_login", "password": "Strong-Password-2026",
        }, follow_redirects=False)
        assert result.headers["location"] == "/account"


def test_canvas_drafts_are_private_revision_locked_and_allow_unconnected_ports(db_ready):  # noqa: F811
    owner = register("canvas_author", "canvas-author@test.invalid")
    other = register("canvas_other", "canvas-other@test.invalid")
    owner_headers, other_headers = csrf(owner), csrf(other)
    canvas = template().model_dump()
    block(canvas, "create")["links"].pop("false_target")
    response = owner.post(PATH + "/drafts", headers=owner_headers, json={"canvas": canvas})
    assert response.status_code == 200, response.text
    draft = response.json()
    assert draft["canvas"] == canvas
    assert owner.get(PATH + "/drafts").json()["drafts"] == [draft]
    assert other.get(PATH + "/drafts").json()["drafts"] == []
    saved = PATH + f"/drafts/{draft['id']}"
    assert other.put(saved, headers=other_headers, json={"canvas": canvas, "revision": 1}).status_code == 404
    block(canvas, "known").update(x=300, y=410)
    assert owner.put(saved, headers=owner_headers, json={"canvas": canvas, "revision": 1}).json()["revision"] == 2
    assert owner.put(saved, headers=owner_headers, json={"canvas": canvas, "revision": 1}).status_code == 409
    assert owner.get(PATH + "/drafts").json()["drafts"][0]["canvas"] == canvas
    block(canvas, "create")["links"]["false_target"] = "event"
    assert owner.post(PATH + "/drafts", headers=owner_headers, json={"canvas": canvas}).status_code == 422


def test_process_canvas_browser(db_ready):  # noqa: F811
    playwright = pytest.importorskip("playwright.sync_api")
    owner = register("canvas_browser", "canvas-browser@test.invalid")
    with socket.socket() as listener, playwright.sync_playwright() as browser_api:
        chromium = os.getenv("OMNI_TEST_CHROMIUM") or browser_api.chromium.executable_path
        if not Path(chromium).exists():
            if os.getenv("OMNI_REQUIRE_WEB_BROWSER"):
                pytest.fail("Chromium is required")
            pytest.skip("Chromium missing")
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="warning"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert server.started
            with browser_api.chromium.launch(executable_path=chromium) as browser:
                page = browser.new_page(viewport={"width": 1280, "height": 800})
                page.context.add_cookies([{"name": n, "value": v, "url": origin} for n, v in owner.cookies.items()])
                page.goto(origin + PATH)
                node = page.locator('[data-id="event"]')
                card = node.locator(".pc-card")
                box = card.bounding_box()
                page.mouse.move(box["x"] + 35, box["y"] + 30)
                page.mouse.down()
                page.mouse.move(box["x"] + 62, box["y"] + 52, steps=6)
                page.mouse.up()
                assert node.evaluate("(el) => parseInt(el.style.left)") == 51

                source = node.locator('[data-port="next"]').bounding_box()
                target = page.locator('[data-id="known"] .pc-card').bounding_box()
                page.mouse.move(source["x"] + source["width"] / 2, source["y"] + source["height"] / 2)
                page.mouse.down()
                page.mouse.move(target["x"] + 12, target["y"] + 22, steps=10)
                page.mouse.up()
                playwright.expect(page.get_by_role("status")).to_contain_text("Стрелка соединена")
                card.click()
                playwright.expect(page.locator("#pc-inspector").get_by_label("Выход «Получено»")).to_have_value("known")
                page.locator("#pc-inspector").get_by_label("Выход «Получено»").select_option("lookup")
                page.get_by_label("Источник события").select_option("web")
                page.get_by_label("Закрыть настройки").click()

                page.locator('.pc-insert[data-from="known"][data-port="false_target"]').click()
                page.get_by_role("region", name="Палитра блоков").get_by_role("button", name="Ответить клиенту").click()
                playwright.expect(page.get_by_role("status")).to_contain_text("Обе стрелки соединены")
                playwright.expect(page.locator("#pc-inspector").get_by_label("Выход «Далее»")).to_have_value("contact")
                page.get_by_label("Закрыть настройки").click()

                viewport = page.locator("#pc-view").bounding_box()
                assert viewport["height"] > 680
                transform = page.locator("#pc-board").evaluate("(el) => el.style.transform")
                page.mouse.move(viewport["x"] + 40, viewport["y"] + 115)
                page.mouse.down()
                page.mouse.move(viewport["x"] + 85, viewport["y"] + 155, steps=7)
                page.mouse.up()
                assert page.locator("#pc-board").evaluate("(el) => el.style.transform") != transform
                page.get_by_label("Увеличить масштаб").click()
                playwright.expect(page.get_by_label("Показать всю схему")).to_have_text("123%")
                page.get_by_label("Показать всю схему").click()

                page.get_by_role("button", name="Прогнать").click()
                playwright.expect(page.get_by_role("status")).to_contain_text("Прогон завершён")
                page.locator("#pc-history").get_by_role("button", name="Клиент найден? → Нет").click()
                playwright.expect(page.locator("#pc-inspector")).to_contain_text("Ветка: Нет")
                assert page.locator('.pc-wire.active[data-from="known"][data-port="false_target"]').count() == 1
                page.get_by_label("Сохранить черновик").click()
                playwright.expect(page.get_by_role("status")).to_have_text("Черновик v1 сохранён.")
                page.reload()
                page.locator("#pc-menu summary").click()
                page.get_by_label("Черновики").select_option(label="Заявка в студию · v1")
                page.get_by_role("button", name="Открыть", exact=True).click()
                assert node.evaluate("(el) => parseInt(el.style.left)") == 51
                card.click()
                playwright.expect(page.get_by_label("Источник события")).to_have_value("web")
                page.get_by_label("Закрыть настройки").click()

                page.set_viewport_size({"width": 320, "height": 740})
                page.get_by_label("Показать всю схему").click()
                assert page.evaluate("document.documentElement.scrollWidth") <= 320
                assert page.locator("#pc-view").bounding_box()["height"] > 625
                playwright.expect(page.locator("#pc-drawer")).to_be_hidden()
                card.click()
                playwright.expect(page.locator("#pc-inspector").get_by_label("Выход «Получено»")).to_be_visible()
                page.get_by_label("Закрыть настройки").click()
                playwright.expect(page.locator("#pc-drawer")).to_be_hidden()
                page.get_by_role("button", name="Прогнать").click()
                playwright.expect(page.get_by_role("status")).to_contain_text("Прогон завершён")
                playwright.expect(page.locator("#pc-history-panel")).to_be_hidden()
                page.get_by_role("button", name="Шаги").click()
                playwright.expect(page.get_by_role("region", name="Трасса прогона")).to_be_visible()

                phone = browser.new_page(viewport={"width": 320, "height": 740}, is_mobile=True, has_touch=True)
                phone.goto(origin + "/architect")
                launcher = phone.get_by_role("navigation", name="Инструменты конструктора")
                entry = launcher.get_by_role("link", name="Открыть редактор процессов")
                playwright.expect(entry).to_be_in_viewport()
                entry.tap()
                playwright.expect(phone).to_have_url(origin + "/account/login?next=/automation/canvas")
                phone.locator('input[name="login"]').fill("canvas_browser")
                phone.locator('input[name="password"]').fill("Strong-Password-2026")
                phone.locator('form[action="/account/login"] button').tap()
                playwright.expect(phone).to_have_url(origin + PATH)
                phone.locator('[data-id="event"] [data-port="next"]').tap()
                playwright.expect(phone.get_by_role("status")).to_contain_text("Выберите вход")
                phone.locator('[data-id="lookup"] .pc-card').tap()
                playwright.expect(phone.get_by_role("status")).to_contain_text("Стрелка соединена")
                phone.locator('[data-id="event"] .pc-card').tap()
                playwright.expect(phone.get_by_role("complementary", name="Настройки блока")).to_be_visible()
                phone.get_by_label("Закрыть настройки").tap()
                phone.get_by_role("button", name="Интеграции").tap()
                modal = phone.get_by_role("dialog", name="Каталог интеграций")
                playwright.expect(modal.locator(".pc-provider")).to_have_count(20)
                modal.get_by_role("searchbox").fill("telegram")
                modal.get_by_text("Telegram", exact=True).tap()
                playwright.expect(modal.get_by_text("aiogram")).to_be_visible()
                modal.get_by_label("Закрыть каталог").tap()
                phone.get_by_role("button", name="Закрытый пилот", exact=True).tap()
                phone.once("dialog", lambda dialog: dialog.accept())
                phone.get_by_role("button", name="Загрузить сценарий поддержки на полотно").tap()
                phone.get_by_role("button", name="Закрытый пилот", exact=True).tap()
                phone.get_by_role("combobox", name="Событие", exact=True).select_option("document")
                phone.locator("#pc-pilot-file").set_input_files({
                    "name": "demo.txt", "mimeType": "text/plain", "buffer": b"Example attachment",
                })
                phone.get_by_role("button", name="Запустить с текущей схемой").tap()
                playwright.expect(phone.locator("#pc-pilot-note")).to_contain_text("Ожидает ответа")
                playwright.expect(phone.get_by_role("link", name="demo.txt")).to_be_visible()
                phone.get_by_label("Текст", exact=True).fill("После обеда")
                phone.get_by_role("button", name="Передать ответ").tap()
                playwright.expect(phone.locator("#pc-pilot-note")).to_have_text("Завершён")
                playwright.expect(phone.locator("#pc-pilot-ticket")).to_contain_text("Уточнений: 1")
                phone.get_by_role("button", name="Загрузить сценарий с Google Sheets").tap()
                phone.get_by_role("button", name="Закрытый пилот", exact=True).tap()
                phone.get_by_label("Текст", exact=True).fill("Тестовая заявка Google Sheets")
                phone.get_by_role("button", name="Запустить с текущей схемой").tap()
                playwright.expect(phone.locator("#pc-pilot-note")).to_contain_text("Ожидает ответа")
                phone.get_by_label("Текст", exact=True).fill("После обеда")
                phone.get_by_role("button", name="Передать ответ").tap()
                playwright.expect(phone.locator("#pc-pilot-note")).to_have_text("Ожидает подтверждения Google Sheets")
                playwright.expect(phone.get_by_role("button", name="Подтвердить тестовую выгрузку")).to_be_disabled()
                playwright.expect(phone.locator("#pc-sheets-result")).to_contain_text("не подключил")
        finally:
            server.should_exit = True
            thread.join(timeout=5)
