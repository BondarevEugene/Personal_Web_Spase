"""Exercise authenticated pulse reception, stale/recovery, and a mobile operator view."""

import os
import socket
import time
from threading import Thread

import pytest
import uvicorn
from fastapi.testclient import TestClient
from test_bot_passport import setup_food
from test_creative_content_studio import db_ready, registered  # noqa: F401

from portal import numerologics_monitor as monitor
from portal.fleet_gateway import Observation
from portal.operator_attention import bot_rows
from server import app

PATH = "/api/internal/bots/numerologicsbot/monitoring"
FLEET = "/admin/fleet"
REGISTRY = FLEET + "/registry"
ATTENTION = "/admin/attention?area=bots"
HEALTH = "/api/v1/bots/numerologicsbot/health"
TEST_TOKEN = "test-monitor-placeholder-xxxxxxxxxxxxxx"
BOT_ID = 654321
HEADERS = {"Authorization": "Bearer " + TEST_TOKEN}


def configured(monkeypatch):
    monkeypatch.setenv(monitor.TOKEN_ENV, TEST_TOKEN)
    monkeypatch.setenv(monitor.BOT_ID_ENV, str(BOT_ID))


def data(**values):
    return {
        "telegram_id": BOT_ID, "instance_id": "1" * 32, "sequence": 1,
        "polling_ok": True, "pdf_delivered": 3, "pdf_failed": 1, **values,
    }


def signal(client, **values):
    return client.post(PATH, headers=HEADERS, json=data(**values))


def test_service_is_bound_to_bot_identity_and_strict_payload(db_ready, monkeypatch):  # noqa: F811
    owner, _ = setup_food(monkeypatch)
    guest = TestClient(app)
    outsider = registered("monitorvisitor")
    login = guest.get(FLEET, follow_redirects=False)
    assert login.status_code == 303
    assert login.headers["location"] == "/account/login?next=" + FLEET
    assert outsider.get(FLEET).status_code == 403
    monkeypatch.delenv(monitor.TOKEN_ENV, raising=False)
    assert signal(guest).status_code == 401
    assert owner.get(HEALTH).json()["state"] == "unconfigured"
    configured(monkeypatch)
    assert owner.get(HEALTH).json()["state"] == "awaiting_signal"
    assert owner.post(PATH, json=data()).status_code == 401
    assert guest.post(PATH, headers=HEADERS, json=data(telegram_id=BOT_ID + 1)).status_code == 403
    for invalid in (
        data(sequence=True), data(polling_ok=1), data(pdf_failed=-1), data(pdf_delivered="3"),
        data(instance_id="A" * 32), data(pdf_failed=2**31), data(birth_date="fixture"),
    ):
        response = guest.post(PATH, headers=HEADERS, json=invalid)
        assert response.status_code == 422 and "birth_date" not in response.text
    assert guest.post(PATH, headers=HEADERS, content="{}").status_code == 415
    raw = {"Content-Type": "application/json", **HEADERS}
    assert guest.post(PATH, headers=raw, content="[" + " " * 1024 + "]").status_code == 413
    assert guest.post(PATH, headers=raw, content='{"sequence":1,"sequence":2}').status_code == 422
    assert PATH not in owner.get("/openapi.json").json()["paths"]
    assert not TestClient(app, base_url="http://nonlocal.test").post(PATH, headers=HEADERS, json=data()).is_success
    ok = signal(guest)
    assert ok.status_code == 204 and ok.content == b""
    assert "no-store" in ok.headers["cache-control"]
    assert owner.get(HEALTH).json()["state"] == "fresh"
    refresh = FLEET + "/monitoring-snapshot"
    assert guest.get(refresh).status_code == 401 and outsider.get(refresh).status_code == 403
    refreshed = owner.get(refresh)
    assert refreshed.headers["cache-control"] == "private, no-store"
    assert refreshed.json()["numerologics"]["pdf_delivered"] == 3
    assert owner.get("/api/v1/bots/food_porn/health").json()["state"] == "fresh"
    for path in (FLEET, REGISTRY):
        page = owner.get(path)
        assert page.status_code == 200 and "Мониторинг своих ботов" in page.text
        assert "Food_Porn" in page.text and "NumerologicsBot" in page.text
        assert 'PDF выдано</dt><dd data-monitor-field="delivered">3</dd>' in page.text
        assert TEST_TOKEN not in page.text and ("1" * 32) not in page.text


def test_replay_cannot_extend_freshness_and_recovery_reuses_attention_queue(db_ready, monkeypatch):  # noqa: F811
    owner, _ = setup_food(monkeypatch)
    configured(monkeypatch)
    now = [1_800_000_000]
    monkeypatch.setattr(monitor, "epoch", lambda: now[0])
    sender = TestClient(app)
    assert signal(sender).status_code == 204
    now[0] += 179
    assert signal(sender, pdf_delivered=20).status_code == 204
    assert owner.get(HEALTH).json()["state"] == "fresh"
    now[0] += 1
    assert owner.get(HEALTH).json()["state"] == "stale"
    assert monitor.snapshot().pdf_delivered == 3
    stale = owner.get(ATTENTION)
    assert stale.text.count("@NumerologicsBot") == 1
    assert "Нет свежего сигнала" in stale.text

    now[0] += 1
    assert signal(sender, instance_id="2" * 32, pdf_delivered=0, pdf_failed=0, polling_ok=False).status_code == 204
    assert owner.get(HEALTH).json()["state"] == "degraded"
    assert monitor.snapshot().pdf_delivered == 0
    assert "Бот сообщает о проблеме с Telegram" in owner.get(ATTENTION).text
    assert signal(sender, sequence=100, pdf_delivered=100).status_code == 204
    assert owner.get(HEALTH).json()["state"] == "degraded"

    assert signal(sender, instance_id="2" * 32, sequence=2, pdf_delivered=1, pdf_failed=0).status_code == 204
    assert owner.get(HEALTH).json()["state"] == "fresh"
    assert "@NumerologicsBot" not in owner.get(ATTENTION).text
    first_seen = monitor.snapshot().last_seen
    now[0] += 1
    assert signal(sender, instance_id="2" * 32, sequence=3, pdf_delivered=0, pdf_failed=0).status_code == 204
    assert monitor.snapshot().last_seen == first_seen


def test_existing_gateway_cannot_duplicate_the_own_incident(monkeypatch):
    monkeypatch.setattr("portal.operator_attention.fleet_observations", lambda: (
        [Observation("different-key", "NumerologicsBot", "Signal stale")], "",
    ))
    rows, known = bot_rows(None, monitoring=monitor.Snapshot("stale"))
    assert known and len(rows) == 1 and rows[0].href == FLEET + "#own-bot-monitor"
    assert bot_rows(None, monitoring=monitor.Snapshot("fresh")) == ([], True)


def test_mobile_panel_uses_real_received_counters(db_ready, monkeypatch):  # noqa: F811
    owner, _ = setup_food(monkeypatch)
    configured(monkeypatch)
    assert signal(TestClient(app), pdf_delivered=12).status_code == 204
    sync_api = pytest.importorskip("playwright.sync_api")
    with socket.socket() as listener, sync_api.sync_playwright() as playwright:
        chromium = os.getenv("OMNI_TEST_CHROMIUM") or playwright.chromium.executable_path
        if not os.path.exists(chromium) and not os.getenv("OMNI_REQUIRE_WEB_BROWSER"):
            pytest.skip("Install Chromium to check the mobile Fleet panel.")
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
                page.goto(origin + FLEET)
                panel = page.get_by_role("region", name="Мониторинг своих ботов")
                sync_api.expect(panel.get_by_role("heading", name="Food_Porn")).to_be_visible()
                sync_api.expect(panel.get_by_role("heading", name="NumerologicsBot")).to_be_visible()
                sync_api.expect(panel.get_by_text("12", exact=True)).to_be_visible()
                assert signal(TestClient(app), sequence=2, pdf_delivered=13).status_code == 204
                panel.get_by_role("button", name="Обновить").click()
                sync_api.expect(panel.get_by_text("13", exact=True)).to_be_visible(timeout=10_000)
                assert panel.evaluate("(element) => element.scrollWidth <= element.clientWidth")
        finally:
            server.should_exit = True
            thread.join(5)
