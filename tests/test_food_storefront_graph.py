"""Storefront graph releases are isolated from menu intake and require a live receipt."""

import hmac
import json
import os
import socket
import time
from itertools import pairwise
from pathlib import Path
from threading import Thread

import pytest
import uvicorn
from fastapi.testclient import TestClient
from test_creative_content_studio import db_ready, operator, registered  # noqa: F401
from test_fleet_direct import SECRET, heartbeat, signed_raw
from test_food_steps_graph import NONCE, pull_headers

from portal import fleet_direct, managed_bot_graphs
from server import app

URL = "/automation/canvas/managed/food-porn-storefront"
ORDER = ["home_gift", "home_menu", "home_examples", "home_book"]


def receipt(client, version, domain=fleet_direct.STOREFRONT_RECEIPT_DOMAIN):
    stamp = str(int(time.time()))
    raw = json.dumps({"bot_id": 456, "version": version}).encode()
    signature = hmac.digest(SECRET.encode(), domain + stamp.encode() + b"\n" + raw, "sha256").hex()
    return client.post(fleet_direct.STOREFRONT_RECEIPT, content=raw,
                       headers={"X-Timestamp": stamp, "X-Signature": signature})


def test_storefront_publish_rehearse_and_rollback(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.setenv(fleet_direct.SECRET_ENV, SECRET)
    owner = operator(monkeypatch)
    outsider = registered("storefrontvisitor")
    assert outsider.get(URL).status_code == 403
    assert URL in owner.get("/bots/lab").text
    assert URL in owner.get("/sitemap").text
    assert URL not in outsider.get("/sitemap").text
    assert "Главное меню Food_Porn" in owner.get(URL).text
    headers = {"X-Omni-CSRF": owner.cookies["omni_portal_csrf"]}
    canvas = managed_bot_graphs.source_canvas(managed_bot_graphs.FOOD_STOREFRONT).model_dump()
    blocks = {block["id"]: block for block in canvas["blocks"]}
    for src, dst in pairwise(["event", *ORDER, "done"]):
        blocks[src]["links"] = {"next": dst}
    assert owner.put(URL + "/draft", headers=headers, json={"canvas": canvas, "revision": 0}).status_code == 200
    preview = owner.post(URL + "/preview", headers=headers, json={"canvas": canvas, "revision": 1}).json()
    assert not preview["external_calls"] and preview["reply"].startswith("Создать подарок")
    assert [row["node"] for row in preview["trace"]] == ["event", *ORDER, "done"]
    assert preview["changes"][0]["before"].startswith("Создать меню")
    switch = {"revision": 1, "confirm": True}
    assert owner.post(URL + "/release", headers=headers, json=switch).status_code == 409

    remote = TestClient(app)
    path = fleet_direct.STOREFRONT_PATH
    raw = heartbeat(456)
    assert remote.post("/api/v1/events", content=raw, headers=signed_raw(raw)).status_code == 200
    assert receipt(remote, 0).status_code == 409  # no storefront fetch yet
    assert remote.get(path, headers=pull_headers(path=fleet_direct.GRAPH_PATH_ROUTES)).status_code == 403
    assert remote.get(path, headers=pull_headers(457, path=path)).status_code == 409
    first = remote.get(path, headers=pull_headers(path=path))
    assert first.json() == {"version": 0, "order": list(managed_bot_graphs.STOREFRONT_DEFAULT)}
    expected = hmac.digest(SECRET.encode(), fleet_direct.STOREFRONT_DOMAIN + NONCE.encode() + b"\n" + first.content,
                           "sha256").hex()
    assert first.headers["X-Graph-Signature"] == expected
    assert owner.post(URL + "/release", headers=headers, json=switch).status_code == 409
    assert receipt(remote, 0, domain=fleet_direct.RECEIPT_DOMAIN).status_code == 403
    assert receipt(remote, 0).status_code == 204
    assert owner.get(URL + "/runtime").json()["receipt"]["state"] == "confirmed"
    assert owner.post(URL + "/release", headers=headers, json=switch).json()["active"] == 1
    assert remote.get(path, headers=pull_headers(path=path)).json() == {"version": 1, "order": ORDER}
    assert "routes" in remote.get(fleet_direct.GRAPH_PATH_ROUTES,
                                  headers=pull_headers(path=fleet_direct.GRAPH_PATH_ROUTES)).json()
    assert owner.get(URL + "/runtime").json()["receipt"]["state"] == "different"
    prior = time.time()
    monkeypatch.setattr(fleet_direct.time, "time", lambda: prior + 2)
    assert receipt(remote, 1).status_code == 204
    proof = owner.get(URL + "/runtime").json()
    assert proof["receipt"]["state"] == "confirmed" and proof["receipt"]["version"] == 1
    assert "Принял версию 1" in owner.get("/admin/fleet/food_porn/passport").text
    assert owner.post(URL + "/release", headers=headers, json={**switch, "revision": 2, "version": 0}).json()["active"] == 0
    assert remote.get(path, headers=pull_headers(path=path)).json()["version"] == 0
    blocks["home_menu"]["links"] = {"next": "done"}
    assert owner.put(URL + "/draft", headers=headers, json={"canvas": canvas, "revision": 3}).status_code == 422


def test_phone_reorders_and_rehearses_without_publishing(db_ready, monkeypatch):  # noqa: F811
    owner = operator(monkeypatch)
    browser_api = pytest.importorskip("playwright.sync_api")
    with socket.socket() as listener, browser_api.sync_playwright() as playwright:
        chromium = os.getenv("OMNI_TEST_CHROMIUM") or playwright.chromium.executable_path
        if not Path(chromium).exists():
            if os.getenv("OMNI_REQUIRE_WEB_BROWSER"):
                pytest.fail("Chromium required")
            pytest.skip("Chromium unavailable")
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="warning"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            limit = time.monotonic() + 5
            while not server.started and time.monotonic() < limit:
                time.sleep(.02)
            assert server.started
            with playwright.chromium.launch(executable_path=chromium) as browser:
                page = browser.new_page(viewport={"width": 360, "height": 780})
                page.context.add_cookies([{"name": k, "value": v, "url": origin} for k, v in owner.cookies.items()])
                page.goto(origin + "/bots/lab")
                page.get_by_role("link", name="Редактировать главное меню", exact=False).click()
                order = page.locator("#pc-storefront-order li")
                browser_api.expect(order.first).to_contain_text("Создать меню")
                page.get_by_role("button", name="Поднять: Создать подарок").click()
                page.get_by_role("button", name="Поднять: Создать подарок").click()
                browser_api.expect(order.first).to_contain_text("Создать подарок")
                page.get_by_role("button", name="Сохранить черновик").click()
                browser_api.expect(page.get_by_role("status").first).to_contain_text("Черновик сохранён")
                page.get_by_role("button", name="Прогнать", exact=False).click()
                browser_api.expect(page.get_by_role("status").first).to_contain_text("Ничего не отправлено")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.get_by_role("button", name="Выпуск и откат").click()
                browser_api.expect(page.get_by_role("button", name="Опубликовать порядок кнопок")).to_be_disabled()
        finally:
            server.should_exit = True
            thread.join(5)
