"""Hosted pilot lifecycle through phone-friendly forms and a durable portal DB."""
import json
import os
import socket
import time
from pathlib import Path
from threading import Thread

import pytest
import uvicorn
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from test_builder_projects import BASE, csrf, db_ready, register  # noqa: F401

from portal.db import engine, session_factory
from portal.graph_pilot import PilotRelease, PilotRun
from server import app

GRAPH = {
    "name": "Заявка в студию",
    "start": "welcome",
    "nodes": [
        {"id": "welcome", "kind": "choice", "text": "Приветствие v1", "options": [
            {"label": "Оставить заявку", "target": "topic"}, {"label": "Не сейчас", "target": "cancel"},
        ]},
        {"id": "topic", "kind": "input", "variable": "topic", "text": "Какая тема?", "next": "done"},
        {"id": "done", "kind": "end", "text": "Готово к сохранению"},
        {"id": "cancel", "kind": "end", "text": "Отменено"},
    ],
}


def post(owner, path, **fields):
    return owner.post(path, follow_redirects=False, data={
        "csrf_token": owner.cookies["omni_portal_csrf"], **fields,
    })


def setup(owner, graph=GRAPH):
    project = owner.post(BASE, headers=csrf(owner), json={"scenario": graph}).json()
    ident = project["id"]
    root = f"/account/graph-project/{ident}"
    assert owner.get(root + "/versions").status_code == 200
    assert post(owner, root + "/versions", expected=project["revision"], label="Первая версия").status_code == 303
    return ident, root


def new_run(owner, root, expected):
    result = post(owner, root + "/pilot/runs", expected=expected)
    assert result.status_code == 303, result.text
    return result.headers["location"]


def test_publish_run_update_rollback_preserves_receipt_and_dialog(db_ready):  # noqa: F811
    owner = register("pilot_owner", "pilot-owner@builder.test")
    ident, root = setup(owner)
    pilot = root + "/pilot"
    assert "Пока ничего не опубликовано" in owner.get(pilot).text
    assert post(owner, pilot + "/release", expected=0, version_number=1, outcome_node="done").status_code == 303
    first = new_run(owner, root, 1)
    assert "Приветствие v1" in owner.get(first).text
    assert post(owner, first, turn=0, choice="0").status_code == 303
    assert post(owner, first, turn=1, choice="answer", answer="Демо · сайт").status_code == 303
    assert post(owner, first, turn=1, choice="answer", answer="Повтор").status_code == 409
    assert post(owner, first, turn=2, choice="submit").status_code == 303
    assert post(owner, first, turn=2, choice="submit").status_code == 303
    in_flight = new_run(owner, root, 1)
    assert post(owner, in_flight, turn=0, choice="0").status_code == 303

    changed = owner.put(f"{BASE}/{ident}", headers=csrf(owner), json={"scenario": {
        **GRAPH, "nodes": [{**GRAPH["nodes"][0], "text": "Приветствие v2"}, *GRAPH["nodes"][1:]],
    }})
    assert changed.status_code == 200
    assert post(owner, root + "/versions", expected=changed.json()["revision"], label="Вторая").status_code == 303
    assert post(owner, pilot + "/release", expected=0, version_number=2, outcome_node="done").status_code == 409
    assert post(owner, pilot + "/release", expected=1, version_number=2, outcome_node="done").status_code == 303
    second = new_run(owner, root, 2)
    assert "Приветствие v2" in owner.get(second).text

    # Restart DB connection/session caches, then finish a dialog pinned to v1.
    engine().dispose()
    session_factory.cache_clear()
    engine.cache_clear()
    assert "Приветствие v1" in owner.get(in_flight).text
    assert post(owner, in_flight, turn=1, choice="answer", answer="Демо · бот").status_code == 303
    assert post(owner, in_flight, turn=2, choice="submit").status_code == 303
    assert post(owner, pilot + "/release", expected=2, rollback_to=1).status_code == 303
    assert "Приветствие v1" in owner.get(new_run(owner, root, 3)).text
    assert "Приветствие v2" in owner.get(second).text
    result = owner.get(pilot)
    assert result.headers["cache-control"] == "no-store"
    assert "Демо · сайт" in result.text and "Демо · бот" in result.text
    with session_factory()() as db:
        assert db.scalar(select(func.count()).select_from(PilotRun).where(PilotRun.received_at.is_not(None))) == 2
        assert {r.state_json for r in db.scalars(select(PilotRun).where(PilotRun.received_at.is_not(None)))} == {"{}"}
    assert owner.get(f"{BASE}/{ident}").json()["scenario"]["nodes"][0]["text"] == "Приветствие v2"


def test_private_routes_csrf_cancel_and_project_removal(db_ready):  # noqa: F811
    owner = register("pilot_user", "pilot-user@builder.test")
    other = register("pilot_other", "pilot-other@builder.test")
    ident, root = setup(owner)
    pilot = root + "/pilot"
    assert TestClient(app).get(pilot).status_code == 401
    assert other.get(pilot).status_code == 404
    body = {"expected": 0, "version_number": 1, "outcome_node": "done"}
    assert owner.post(pilot + "/release", data=body).status_code == 403
    assert post(owner, pilot + "/release", **{**body, "outcome_node": "welcome"}).status_code == 422
    assert post(owner, pilot + "/release", **body).status_code == 303
    dialog = new_run(owner, root, 1)
    assert other.get(dialog).status_code == 404
    assert post(other, dialog, turn=0, choice="0").status_code == 404
    assert post(owner, dialog, turn=0, choice="submit").status_code == 422
    assert post(owner, dialog, turn=0, choice="1").status_code == 303
    assert "Заявка не сохранена" in owner.get(dialog).text
    assert post(owner, dialog, turn=1, choice="submit").status_code == 422
    assert owner.delete(f"{BASE}/{ident}", headers=csrf(owner)).status_code == 204
    with session_factory()() as db:
        assert not db.scalars(select(PilotRun)).all()
        assert not db.scalars(select(PilotRelease)).all()


def test_pilot_uses_existing_studio_template(db_ready):  # noqa: F811

    owner = register("pilot_studio", "pilot-studio@builder.test")
    graph = json.loads(Path("omni_site/static/examples/studio-intake-pilot.json").read_text())
    _, root = setup(owner, graph)
    pilot = root + "/pilot"
    assert post(owner, pilot + "/release", expected=0, version_number=1, outcome_node="preview").status_code == 303
    url = new_run(owner, root, 1)
    assert post(owner, url, turn=0, choice="0").status_code == 303
    for turn, answer in enumerate(("Анна Демо", "demo@example.invalid", "Сайт", "Вымышленная студия"), start=1):
        assert post(owner, url, turn=turn, choice="answer", answer=answer).status_code == 303
    assert post(owner, url, turn=5, choice="0").status_code == 303
    assert "Сохранить тестовую заявку" in owner.get(url).text
    assert post(owner, url, turn=6, choice="submit").status_code == 303
    response = owner.get(url).text
    assert "Тестовая заявка сохранена" in response and "demo@example.invalid" not in response


def test_mobile_pilot_controls(db_ready):  # noqa: F811
    playwright = pytest.importorskip("playwright.sync_api")
    owner = register("pilot_phone", "pilot-phone@builder.test")
    _, root = setup(owner)
    pilot = root + "/pilot"
    with socket.socket() as listener, playwright.sync_playwright() as browser_api:
        executable = os.getenv("OMNI_TEST_CHROMIUM") or browser_api.chromium.executable_path
        if not Path(executable).exists():
            if os.getenv("OMNI_REQUIRE_WEB_BROWSER"):
                pytest.fail("Chromium missing")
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
            browser = browser_api.chromium.launch(executable_path=executable)
            page = browser.new_page(viewport={"width": 320, "height": 720}, is_mobile=True)
            page.context.add_cookies([{"name": name, "value": value, "url": origin}
                                      for name, value in owner.cookies.items()])
            page.goto(origin + pilot)
            page.get_by_label("На каком завершении можно сохранить заявку?").select_option("done")
            page.get_by_role("button", name="Опубликовать v1").click()
            page.get_by_role("button", name="Начать тестовый диалог").click()
            page.get_by_role("button", name="Оставить заявку").click()
            page.get_by_role("textbox", name="Ваш ответ").fill("Демо " + "д" * 140)
            page.get_by_role("button", name="Ответить").click()
            playwright.expect(page.get_by_role("button", name="Сохранить тестовую заявку")).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth") <= 320
            page.get_by_role("button", name="Сохранить тестовую заявку").click()
            playwright.expect(page.get_by_role("status")).to_contain_text("Тестовая заявка сохранена")
            assert page.evaluate("document.documentElement.scrollWidth") <= 320
            browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=5)
