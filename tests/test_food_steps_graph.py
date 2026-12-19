"""Operator graph publication reaches only the authenticated Food_Porn adapter."""
import hmac
import json
import time

from fastapi.testclient import TestClient
from test_creative_content_studio import db_ready, operator, registered  # noqa: F401
from test_fleet_direct import SECRET, heartbeat, signed_raw

from portal import managed_bot_graphs as managed
from portal.db import session_factory
from portal.fleet_direct import (
    GRAPH_PATH,
    GRAPH_PATH_EXTENDED,
    GRAPH_PATH_FLEX,
    GRAPH_PATH_ROUTES,
    RECEIPT_PATH,
    menu_receipt,
)
from portal.managed_bot_graphs import FOOD_MENU, source_canvas
from server import app

PATH = f"/automation/canvas/managed/{FOOD_MENU.key}"
NONCE = "ab" * 16


def pull_headers(ident=456, *, path=GRAPH_PATH):
    stamp = str(int(time.time()))
    intent = f"GET\n{path}\n{stamp}\n{NONCE}\n{ident}".encode()
    return {"X-Timestamp": stamp, "X-Nonce": NONCE, "X-Bot-Id": str(ident),
            "X-Signature": hmac.digest(SECRET.encode(), intent, "sha256").hex()}


def receipt(client, version, *, ident=456, stamp=None, secret=SECRET):
    body = json.dumps({"bot_id": ident, "version": version}, separators=(",", ":")).encode()
    stamp = str(int(time.time()) if stamp is None else stamp)
    signature = hmac.digest(secret.encode(), b"MENU-RECEIPT-V1\n" + stamp.encode() + b"\n" + body,
                            "sha256").hex()
    return client.post(RECEIPT_PATH, content=body, headers={"X-Timestamp": stamp, "X-Signature": signature})


def test_publish_food_steps_then_fetch_and_rollback(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.setenv("OMNI_FLEET_DIRECT_FOOD_PORN_SECRET", SECRET)
    owner = operator(monkeypatch)
    visitor = registered("foodstepsvisitor")
    assert visitor.get(PATH).status_code == 403
    assert f'href="{PATH}"' in owner.get("/admin/fleet").text
    assert "Управлять шагами создания меню" in owner.get("/admin/fleet").text
    assert owner.get(PATH).status_code == 200
    headers = {"X-Omni-CSRF": owner.cookies["omni_portal_csrf"]}
    canvas = source_canvas(FOOD_MENU).model_dump()
    nodes = {node["id"]: node for node in canvas["blocks"]}
    nodes["event"]["links"]["next"] = "appearance"
    nodes["appearance"]["links"]["next"] = "mood"
    nodes["mood"]["links"]["next"] = "dishes"
    nodes["dishes"]["links"]["next"] = "spread"
    nodes["spread"]["links"]["next"] = "cover"
    nodes["cover"]["links"]["next"] = "review"
    assert owner.put(PATH + "/draft", headers=headers, json={"canvas": canvas, "revision": 0}).status_code == 200
    preview = owner.post(PATH + "/preview", headers=headers, json={"canvas": canvas, "revision": 1})
    assert [step["node"] for step in preview.json()["trace"]] == [
        "event", "appearance", "mood", "dishes", "spread", "cover", "review", "done",
    ]
    assert not preview.json()["external_calls"]
    remote = TestClient(app)
    assert remote.get(GRAPH_PATH).status_code == 403
    assert remote.get(GRAPH_PATH, headers=pull_headers()).status_code == 409
    version = {"revision": 1, "confirm": True}
    assert owner.post(PATH + "/release", headers=headers, json=version).status_code == 409
    raw = heartbeat(456)
    assert remote.post("/api/v1/events", content=raw, headers=signed_raw(raw)).status_code == 200
    assert remote.get(GRAPH_PATH, headers=pull_headers(457)).status_code == 409
    first = remote.get(GRAPH_PATH, headers=pull_headers())
    assert first.json() == {"version": 0, "steps": ["mood", "appearance", "dishes"]}
    actual = hmac.digest(SECRET.encode(), b"MENU-V1\n" + NONCE.encode() + b"\n" + first.content, "sha256").hex()
    assert first.headers["X-Graph-Signature"] == actual
    assert owner.post(PATH + "/release", headers=headers, json=version).status_code == 409
    assert remote.get(GRAPH_PATH_EXTENDED, headers=pull_headers()).status_code == 403
    new = remote.get(GRAPH_PATH_EXTENDED, headers=pull_headers(path=GRAPH_PATH_EXTENDED))
    assert new.status_code == 200 and new.json() == first.json()
    expected = hmac.digest(SECRET.encode(), b"MENU-V2\n" + NONCE.encode() + b"\n" + new.content, "sha256").hex()
    assert new.headers["X-Graph-Signature"] == expected
    assert owner.post(PATH + "/release", headers=headers, json=version).json()["active"] == 1
    new = remote.get(GRAPH_PATH_EXTENDED, headers=pull_headers(path=GRAPH_PATH_EXTENDED))
    assert new.json() == {"version": 1, "steps": ["appearance", "mood", "dishes", "spread", "cover", "review"]}
    assert remote.get(GRAPH_PATH, headers=pull_headers()).json() == {
        "version": 1, "steps": ["appearance", "mood", "dishes"],
    }
    assert owner.post(PATH + "/release", headers=headers, json={
        "revision": 2, "confirm": True, "version": 0,
    }).json()["active"] == 0
    assert remote.get(GRAPH_PATH, headers=pull_headers()).json()["version"] == 0

    nodes["spread"]["links"]["next"] = "review"
    assert owner.put(PATH + "/draft", headers=headers, json={"canvas": canvas, "revision": 3}).status_code == 422


def test_food_steps_select_is_usable_on_mobile(db_ready, monkeypatch):  # noqa: F811
    import os
    import socket
    from pathlib import Path
    from threading import Thread

    import pytest
    import uvicorn

    monkeypatch.setenv("OMNI_FLEET_DIRECT_FOOD_PORN_SECRET", SECRET)
    owner = operator(monkeypatch)
    playwright = pytest.importorskip("playwright.sync_api")
    with socket.socket() as listener, playwright.sync_playwright() as browser_api:
        binary = os.getenv("OMNI_TEST_CHROMIUM") or browser_api.chromium.executable_path
        if not Path(binary).exists():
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
            while not server.started and time.monotonic() < deadline:
                time.sleep(0.02)
            assert server.started
            with browser_api.chromium.launch(executable_path=binary) as browser:
                page = browser.new_page(viewport={"width": 360, "height": 760})
                page.context.add_cookies([{"name": k, "value": v, "url": origin} for k, v in owner.cookies.items()])
                page.goto(origin + "/admin/fleet")
                page.get_by_role("link", name="Управлять шагами создания меню ↗").click()
                page.wait_for_url("**" + PATH)
                page.get_by_label("Ветка меню").select_option("dinner")
                page.get_by_label("Порядок шагов").select_option("appearance")
                page.get_by_label("Первый выбор блюд").select_option("cuisine")
                page.get_by_label("Порядок фото").select_option("spread")
                page.get_by_label("Ветка меню").select_option("breakfast")
                assert page.get_by_label("Порядок шагов").input_value() == "mood"
                assert page.get_by_label("Первый выбор блюд").input_value() == "dishes"
                assert page.get_by_label("Порядок фото").input_value() == "cover"
                page.get_by_role("checkbox", name="Тематика", exact=True).uncheck()
                assert page.get_by_label("Порядок шагов").is_disabled()
                page.get_by_role("checkbox", name="Тематика", exact=True).check()
                page.get_by_label("Порядок шагов").select_option("mood")
                page.get_by_label("В начале ветки").select_option("menu_file")
                page.get_by_label("Текст кнопки", exact=True).fill("PNG не надо, хочу JPG")
                page.get_by_label("Ветка меню").select_option("dinner")
                assert page.get_by_label("Порядок фото").input_value() == "spread"
                page.get_by_role("button", name="Прогнать обе ветки").click()
                page.get_by_role("status").filter(has_text="Обе ветки проверены").wait_for()
                page.get_by_role("button", name="Сохранить черновик").click()
                page.get_by_role("status").filter(has_text="Черновик сохранён").wait_for()
                page.get_by_role("button", name="Выпуск и откат").click()
                playwright.expect(page.locator("#pc-release-preview")).to_contain_text(
                    "Предложить кухню мира → Принять фото разворота → Принять фото обложки → Открыть проверку заказа"
                )
                playwright.expect(page.locator("#pc-release-preview")).to_contain_text("PNG не надо, хочу JPG")
                assert page.get_by_role("button", name="Опубликовать сценарий").is_disabled()
                playwright.expect(page.locator("#pc-runtime-proof")).to_contain_text("Подтверждения")
                remote = TestClient(app)
                raw = heartbeat()
                assert remote.post("/api/v1/events", content=raw, headers=signed_raw(raw)).status_code == 200
                assert remote.get(GRAPH_PATH_FLEX, headers=pull_headers(path=GRAPH_PATH_FLEX)).status_code == 200
                assert receipt(remote, 0).status_code == 204
                page.get_by_role("button", name="Обновить статус бота").click()
                playwright.expect(page.locator("#pc-runtime-proof")).to_contain_text("Бот принял: встроенный порядок")
                playwright.expect(page.locator("#pc-release-state")).to_contain_text("Можно опубликовать")
                playwright.expect(page.get_by_role("button", name="Опубликовать сценарий")).to_be_enabled()
                if shot := os.getenv("OMNI_MENU_INTAKE_SCREENSHOT"):
                    page.screenshot(path=shot)
                page.get_by_role("button", name="Посмотреть версию").click()
                playwright.expect(page.locator("#pc-archive-preview")).to_contain_text("Выбрать тематику")
                page.get_by_role("button", name="Открыть как черновик").click()
                playwright.expect(page.get_by_role("status").filter(has_text="Версия открыта")).to_be_visible()
                assert page.get_by_label("Порядок фото").input_value() == "cover"
                with session_factory()() as db:
                    row = db.get(managed.ManagedBotGraph, FOOD_MENU.key)
                    assert row.revision == 1 and row.active == 0
                    assert "cuisine" in row.draft_json
                assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
        finally:
            server.should_exit = True
            thread.join(5)


def test_old_version_is_not_rewritten_and_can_be_restored(db_ready):  # noqa: F811
    legacy = source_canvas(FOOD_MENU, legacy_food=True)
    raw = legacy.model_dump_json()
    with session_factory()() as db:
        db.add(managed.ManagedBotGraph(
            key=FOOD_MENU.key, draft_json=raw, revision=2, active=1, latest=1, actor="owner",
        ))
        db.flush()
        db.add(managed.ManagedBotGraphRelease(key=FOOD_MENU.key, version=1, canvas_json=raw, actor="owner"))
        db.commit()
        assert managed.active_food_release(db) == (1, managed.FOOD_ORDERS[0])
        state = managed.get_state(db, FOOD_MENU)
        assert len(state["canvas"]["blocks"]) == 8
        assert db.get(managed.ManagedBotGraph, FOOD_MENU.key).draft_json == raw
        assert managed.switch(db, FOOD_MENU, actor="owner", revision=2, to_version=None)["active"] == 2
        assert managed.active_food_release(db) == (2, managed.FOOD_INTAKE_ORDERS[0])
        assert managed.switch(db, FOOD_MENU, actor="owner", revision=3, to_version=1)["active"] == 1
        assert managed.active_food_release(db) == (1, managed.FOOD_ORDERS[0])


def test_independent_branches_signed_and_old_runtimes_fall_back(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.setenv("OMNI_FLEET_DIRECT_FOOD_PORN_SECRET", SECRET)
    owner = operator(monkeypatch)
    headers = {"X-Omni-CSRF": owner.cookies["omni_portal_csrf"]}
    remote = TestClient(app)
    raw = heartbeat(456)
    assert remote.post("/api/v1/events", content=raw, headers=signed_raw(raw)).status_code == 200
    assert remote.get(GRAPH_PATH_EXTENDED, headers=pull_headers(path=GRAPH_PATH_EXTENDED)).status_code == 200
    assert remote.get(GRAPH_PATH_ROUTES, headers=pull_headers(path=GRAPH_PATH_EXTENDED)).status_code == 403

    canvas = managed.food_branch_canvas(source_canvas(FOOD_MENU)).model_dump()
    nodes = {node["id"]: node for node in canvas["blocks"]}
    nodes["meal"]["links"]["false_target"] = "d_appearance"
    nodes["d_appearance"]["links"]["next"] = "d_mood"
    nodes["d_mood"]["links"]["next"] = "d_dishes"
    nodes["d_dishes"]["value"] = "cuisine"
    nodes["d_dishes"]["links"]["next"] = "d_spread"
    nodes["d_spread"]["links"]["next"] = "d_cover"
    nodes["d_cover"]["links"]["next"] = "d_review"
    assert owner.put(PATH + "/draft", headers=headers, json={"canvas": canvas, "revision": 0}).status_code == 200
    preview = owner.post(PATH + "/preview", headers=headers, json={"canvas": canvas, "revision": 1}).json()
    assert preview["external_calls"] is False
    assert preview["branches"]["breakfast"][1]["port"] == "true_target"
    assert preview["branches"]["dinner"][1]["port"] == "false_target"
    assert [change["meal"] for change in preview["changes"]] == ["Завтрак", "Ужин"]
    assert all(change["before"] == "Встроенный сценарий Food_Porn" for change in preview["changes"])
    version = {"revision": 1, "confirm": True}
    assert owner.post(PATH + "/release", headers=headers, json=version).status_code == 409

    assert remote.get(GRAPH_PATH_ROUTES, headers=pull_headers(path=GRAPH_PATH_ROUTES)).json()["version"] == 0
    published = owner.post(PATH + "/release", headers=headers, json=version).json()
    assert published["active"] == 1
    assert "Предложить кухню мира" in published["live_routes"]["Ужин"]
    assert "Предложить кухню мира" not in published["live_routes"]["Завтрак"]
    reply = remote.get(GRAPH_PATH_ROUTES, headers=pull_headers(path=GRAPH_PATH_ROUTES))
    assert reply.json() == {"version": 1, "routes": {
        "breakfast": ["mood", "appearance", "dishes", "cover", "spread", "review"],
        "dinner": ["appearance", "mood", "cuisine", "spread", "cover", "review"],
    }}
    signed = hmac.digest(SECRET.encode(), b"MENU-V3\n" + NONCE.encode() + b"\n" + reply.content, "sha256").hex()
    assert reply.headers["X-Graph-Signature"] == signed
    assert remote.get(GRAPH_PATH_EXTENDED, headers=pull_headers(path=GRAPH_PATH_EXTENDED)).json() == {
        "version": 0, "steps": ["mood", "appearance", "dishes"],
    }
    nodes["d_spread"]["links"]["next"] = "b_cover"
    assert owner.put(PATH + "/draft", headers=headers, json={"canvas": canvas, "revision": 2}).status_code == 422
    assert owner.post(PATH + "/release", headers=headers, json={
        "revision": 2, "confirm": True, "version": 0,
    }).json()["active"] == 0
    assert remote.get(GRAPH_PATH_ROUTES, headers=pull_headers(path=GRAPH_PATH_ROUTES)).json()["version"] == 0


def test_release_receipt_requires_runtime_ack_and_cannot_be_refreshed_by_replays(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.setenv("OMNI_FLEET_DIRECT_FOOD_PORN_SECRET", SECRET)
    owner = operator(monkeypatch)
    visitor = registered("receiptvisitor")
    auth = {"X-Omni-CSRF": owner.cookies["omni_portal_csrf"]}
    status_path = PATH + "/runtime"
    assert visitor.get(status_path).status_code == 403
    assert visitor.get(PATH + "/versions/0").status_code == 403
    remote = TestClient(app)
    now = int(time.time())
    assert receipt(remote, 0).status_code == 409
    raw = heartbeat()
    remote.post("/api/v1/events", content=raw, headers=signed_raw(raw))
    assert remote.get(GRAPH_PATH_ROUTES, headers=pull_headers(path=GRAPH_PATH_ROUTES)).status_code == 200
    assert owner.get(status_path).json()["receipt"]["state"] == "unreported"
    assert receipt(remote, 0, ident=457).status_code == 409
    assert receipt(remote, 0, secret="x" * 64).status_code == 403
    assert receipt(remote, False).status_code == 422
    assert receipt(remote, 0, stamp=now - 100).status_code == 403
    assert receipt(remote, 0, stamp=now - 20).status_code == 204
    assert owner.get(status_path).json()["receipt"]["state"] == "confirmed"
    assert "встроенный порядок" in owner.get("/admin/fleet").text
    canvas = managed.food_branch_canvas(source_canvas(FOOD_MENU)).model_dump()
    assert owner.put(PATH + "/draft", headers=auth, json={"canvas": canvas, "revision": 0}).status_code == 200
    release = owner.post(PATH + "/release", headers=auth, json={"revision": 1, "confirm": True})
    assert release.json()["active"] == 1
    assert owner.get(status_path).json()["receipt"]["state"] == "different"
    response = owner.get(PATH + "/versions/1")
    assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
    assert "Завтрак" in response.json()["preview"] and response.json()["canvas"] == canvas
    assert owner.get(PATH + "/versions/2").status_code == 404
    assert remote.get(GRAPH_PATH_ROUTES, headers=pull_headers(path=GRAPH_PATH_ROUTES)).json()["version"] == 1
    assert owner.get(status_path).json()["receipt"]["state"] == "different"
    assert receipt(remote, 1, stamp=now).status_code == 204
    assert receipt(remote, 0, stamp=now - 20).status_code == 204
    assert receipt(remote, 0, stamp=now).status_code == 204
    assert owner.get(status_path).json()["receipt"] == {"state": "confirmed", "version": 1, "seen": now}
    with session_factory()() as db:
        assert menu_receipt(db, 1, now=now + 181)["state"] == "stale"


def test_flexible_routes_require_worker_and_keep_required_steps(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.setenv("OMNI_FLEET_DIRECT_FOOD_PORN_SECRET", SECRET)
    owner = operator(monkeypatch)
    headers = {"X-Omni-CSRF": owner.cookies["omni_portal_csrf"]}
    remote = TestClient(app)
    raw = heartbeat()
    assert remote.post("/api/v1/events", content=raw, headers=signed_raw(raw)).status_code == 200
    assert remote.get(GRAPH_PATH_ROUTES, headers=pull_headers(path=GRAPH_PATH_ROUTES)).status_code == 200
    canvas = managed.food_branch_canvas(source_canvas(FOOD_MENU)).model_dump()
    nodes = {node["id"]: node for node in canvas["blocks"]}
    canvas["blocks"] = [node for node in canvas["blocks"] if node["id"] not in {"b_mood", "b_appearance"}]
    nodes["meal"]["links"]["true_target"] = "b_intro"
    nodes["meal"]["links"]["false_target"] = "d_intro"
    canvas["blocks"].extend([
        {"id": "b_intro", "kind": "menu_file", "value": "Получить образец", "x": 22, "y": 75,
         "links": {"next": "b_dishes"}},
        {"id": "d_intro", "kind": "reply", "value": "Вечернее меню", "x": 22, "y": 200,
         "links": {"next": "d_mood"}},
    ])
    assert owner.put(PATH + "/draft", headers=headers, json={"canvas": canvas, "revision": 0}).status_code == 200
    preview = owner.post(PATH + "/preview", headers=headers, json={"canvas": canvas, "revision": 1}).json()
    assert preview["external_calls"] is False
    assert "Кнопка «Получить образец»" in preview["changes"][0]["after"]
    assert "Выбрать тематику" not in preview["changes"][0]["after"]
    publish = {"revision": 1, "confirm": True}
    assert owner.post(PATH + "/release", headers=headers, json=publish).status_code == 409
    assert remote.get(GRAPH_PATH_FLEX, headers=pull_headers(path=GRAPH_PATH_FLEX)).status_code == 200
    assert owner.post(PATH + "/release", headers=headers, json=publish).json()["active"] == 1
    data = remote.get(GRAPH_PATH_FLEX, headers=pull_headers(path=GRAPH_PATH_FLEX)).json()
    assert data["version"] == 1
    assert data["routes"]["breakfast"] == ["dishes", "cover", "spread", "review"]
    assert data["intros"] == {
        "breakfast": {"type": "file", "value": "Получить образец"},
        "dinner": {"type": "text", "value": "Вечернее меню"},
    }
    assert remote.get(GRAPH_PATH_ROUTES, headers=pull_headers(path=GRAPH_PATH_ROUTES)).json()["version"] == 0
    nodes["b_dishes"]["links"]["next"] = "b_spread"
    assert owner.put(PATH + "/draft", headers=headers, json={"canvas": canvas, "revision": 2}).status_code == 422
    assert owner.post(PATH + "/release", headers=headers, json={
        "revision": 2, "confirm": True, "version": 0,
    }).json()["active"] == 0
