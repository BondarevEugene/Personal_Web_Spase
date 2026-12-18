"""Operator graph publication reaches only the authenticated Food_Porn adapter."""
import hmac
import time

from fastapi.testclient import TestClient
from test_creative_content_studio import db_ready, operator, registered  # noqa: F401
from test_fleet_direct import SECRET, heartbeat, signed_raw

from portal.fleet_direct import GRAPH_PATH
from portal.managed_bot_graphs import FOOD_MENU, source_canvas
from server import app

PATH = f"/automation/canvas/managed/{FOOD_MENU.key}"
NONCE = "ab" * 16


def pull_headers(ident=456):
    stamp = str(int(time.time()))
    intent = f"GET\n{GRAPH_PATH}\n{stamp}\n{NONCE}\n{ident}".encode()
    return {"X-Timestamp": stamp, "X-Nonce": NONCE, "X-Bot-Id": str(ident),
            "X-Signature": hmac.digest(SECRET.encode(), intent, "sha256").hex()}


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
    assert owner.put(PATH + "/draft", headers=headers, json={"canvas": canvas, "revision": 0}).status_code == 200
    preview = owner.post(PATH + "/preview", headers=headers, json={"canvas": canvas, "revision": 1})
    assert [step["node"] for step in preview.json()["trace"]] == ["event", "appearance", "mood", "dishes", "done"]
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
    assert owner.post(PATH + "/release", headers=headers, json=version).json()["active"] == 1
    assert remote.get(GRAPH_PATH, headers=pull_headers()).json() == {
        "version": 1, "steps": ["appearance", "mood", "dishes"],
    }
    assert owner.post(PATH + "/release", headers=headers, json={
        "revision": 2, "confirm": True, "version": 0,
    }).json()["active"] == 0
    assert remote.get(GRAPH_PATH, headers=pull_headers()).json()["version"] == 0

    nodes["event"]["links"]["next"] = "dishes"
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
                page.get_by_label("Порядок шагов").select_option("appearance")
                page.get_by_role("button", name="Сохранить черновик").click()
                page.get_by_role("status").filter(has_text="Черновик сохранён").wait_for()
                page.get_by_role("button", name="Выпуск и откат").click()
                playwright.expect(page.locator("#pc-release-preview")).to_contain_text(
                    "Выбрать оформление → Выбрать тематику → Открыть выбор блюд"
                )
                assert page.get_by_role("button", name="Опубликовать порядок шагов").is_disabled()
                assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
        finally:
            server.should_exit = True
            thread.join(5)
