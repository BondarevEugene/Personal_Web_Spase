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
                box = node.bounding_box()
                page.mouse.move(box["x"]+35, box["y"]+30)
                page.mouse.down()
                page.mouse.move(box["x"]+62, box["y"]+52, steps=6)
                page.mouse.up()
                assert node.evaluate("(el) => parseInt(el.style.left)") == 51
                node.click()
                page.get_by_role("button", name="Провести стрелку «Получено»").click()
                page.locator('[data-id="lookup"]').click()
                playwright.expect(page.get_by_role("status")).to_have_text("Стрелка соединена.")
                page.get_by_label("Источник события").select_option("web")
                page.get_by_role("button", name="Прогнать").click()
                playwright.expect(page.get_by_role("status")).to_contain_text("Прогон завершён")
                page.locator("#pc-history").get_by_role("button", name="Клиент найден? → Нет").click()
                playwright.expect(page.locator("#pc-inspector")).to_contain_text("Ветка: Нет")
                assert page.locator('.pc-wire.active[data-from="known"][data-port="false_target"]').count() == 1
                page.get_by_role("button", name="Сохранить", exact=True).click()
                playwright.expect(page.get_by_role("status")).to_have_text("Черновик v1 сохранён.")
                page.reload()
                page.get_by_label("Черновики").select_option(label="Заявка в студию · v1")
                page.get_by_role("button", name="Открыть", exact=True).click()
                assert node.evaluate("(el) => parseInt(el.style.left)") == 51
                page.set_viewport_size({"width":320,"height":740})
                assert page.evaluate("document.documentElement.scrollWidth") <= 320
                node.click()
                assert page.get_by_label("Выход «Получено»").is_visible()
        finally:
            server.should_exit = True
            thread.join(timeout=5)
