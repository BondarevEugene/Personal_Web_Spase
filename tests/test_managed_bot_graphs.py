"""The same graph draft is used for preview and the real support reply adapter."""
import csv
import io
import json
import os
import re
import socket
import time
from pathlib import Path
from threading import Thread

import pytest
import uvicorn
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_creative_content_studio import db_ready, operator, registered  # noqa: F401
from test_studio_telegram_support import post as telegram_message

from portal import telegram_service
from portal.db import session_factory
from portal.managed_bot_graphs import SUPPORT_CONFIRMATION, source_canvas
from portal.models import GrowthLead
from portal.telegram_service_models import TelegramIntake
from server import app

PATH = f"/automation/canvas/managed/{SUPPORT_CONFIRMATION.key}"


def change_text(canvas, text):
    next(node for node in canvas["blocks"] if node["kind"] == "reply")["value"] = text


def configure_bot(monkeypatch):
    monkeypatch.setenv("OMNI_STUDIO_SUPPORT_WEBHOOK_SECRET", "x" * 32)
    monkeypatch.setenv("OMNI_STUDIO_BOT_TOKEN", "1:" + "a" * 35)
    monkeypatch.delenv("OMNI_STUDIO_SUPPORT_HOUR_PROMISE", raising=False)


def new_request(client, start):
    chat = 123456789
    for step, value in enumerate((telegram_service.BUTTON_TITLES["service"], "+380502222222",
                                  "test@example.org", "Тестовая заявка поддержки")):
        result = telegram_message(client, value, start + step, cid=chat)
        assert result.status_code == 200, result.text
    return result.json()["text"]


def test_own_graph_releases_after_explicit_publish_and_rolls_back_without_duplicate_requests(
    db_ready, monkeypatch,  # noqa: F811
):
    configure_bot(monkeypatch)
    owner = operator(monkeypatch)
    assert f'href="{PATH}"' in owner.get("/admin/fleet").text
    page = owner.get(PATH)
    assert page.status_code == 200 and "@Web_FactoryBot" in page.text
    assert page.headers["cache-control"] == "no-store"
    headers = {"X-Omni-CSRF": owner.cookies["omni_portal_csrf"]}
    canvas = source_canvas(SUPPORT_CONFIRMATION).model_dump()
    change_text(canvas, "Спасибо, обращение {{ticket}} у нас. {{promise}}")
    assert owner.put(PATH + "/draft", json={"canvas": canvas, "revision": 0}).status_code == 403
    saved = owner.put(PATH + "/draft", headers=headers, json={"canvas": canvas, "revision": 0})
    assert saved.json()["active"] == 0
    assert saved.json()["revision"] == 1
    assert owner.put(PATH + "/draft", headers=headers, json={"canvas": canvas, "revision": 0}).status_code == 409
    preview = owner.post(PATH + "/preview", headers=headers, json={"canvas": canvas, "revision": 1}).json()
    assert preview["external_calls"] is False and "DEMO-001" in preview["reply"]
    assert [item["node"] for item in preview["trace"]] == ["event", "reply", "done"]
    with session_factory()() as db:
        assert not list(db.scalars(select(GrowthLead)))
    bot = TestClient(app)
    assert "принята." in new_request(bot, 1)
    assert owner.post(PATH + "/release", headers=headers, json={"revision": 1, "confirm": False}).status_code == 422
    release = owner.post(PATH + "/release", headers=headers, json={"revision": 1, "confirm": True})
    assert release.json()["active"] == 1, release.text
    with session_factory()() as db:
        assert len(list(db.scalars(select(GrowthLead)))) == 1  # publish didn't create a ticket
    with session_factory()() as db:
        db.get(TelegramIntake, "123456789").last_request_at = None
        db.commit()
    assert "Спасибо, обращение" in new_request(bot, 10)
    assert telegram_message(bot, "Тестовая заявка поддержки", 13, cid=123456789).json() == {}
    second = owner.post(PATH + "/release", headers=headers, json={
        "revision": 2, "confirm": True, "version": 0,
    })
    assert second.json()["active"] == 0
    assert second.json()["canvas"] == canvas  # switching runtime never replaces the draft
    with session_factory()() as db:
        db.get(TelegramIntake, "123456789").last_request_at = None
        db.commit()
    assert "принята." in new_request(bot, 20)
    with session_factory()() as db:
        assert len(list(db.scalars(select(GrowthLead)))) == 3

        leads = list(db.scalars(select(GrowthLead)))
        assert all(lead.topic == telegram_service.TITLES["service"] for lead in leads)
        ident = leads[0].id
    # Follow the actual bot-generated lead into the operator's CRM, then into
    # the same management report and CSV an owner downloads. No external calls.
    assert owner.get(f"/support/growth?lead={ident}").status_code == 200
    assert owner.post(f"/support/growth/{ident}/status", follow_redirects=False, data={
        "csrf_token": owner.cookies["omni_portal_csrf"], "status": "qualified", "expected_status": "new",
    }).status_code == 303
    with session_factory()() as db:
        assert db.get(GrowthLead, ident).status == "qualified"

    report = owner.get("/admin/reports", params={"kind": "management"})
    assert report.status_code == 200 and "Заявки с Telegram-кейсом" in report.text
    export = owner.get("/admin/reports/export/csv", params={"kind": "management"})
    assert export.status_code == 200 and export.headers["cache-control"] == "private, no-store"
    rows = list(csv.DictReader(io.StringIO(export.content.decode("utf-8-sig")), delimiter=";"))

    def values(table):
        grouped = {}
        for row in rows:
            if row["Таблица"] == table:
                grouped.setdefault(row["Строка"], {})[row["Поле"]] = row["Значение"]
        return list(grouped.values())

    channels = values("Каналы и зарегистрированная история CRM")
    assert {"Показатель": "Заявки с Telegram-кейсом", "Количество": "3"} in channels
    assert {"Показатель": "События CRM (все типы)", "Количество": "1"} in channels
    cohort = values("Когорта заявок CRM: текущие этапы")
    assert any("Квалифицирована" in row.values() and row["Период"] == "1" for row in cohort)
    assert any("Новая" in row.values() and row["Период"] == "2" for row in cohort)
    assert "test@example.org" not in export.text and "+380502222222" not in export.text
    assert bot.get("/admin/reports/export/csv", params={"kind": "management"}).status_code == 401


def test_observed_bots_cannot_become_writable_by_spoofing_a_key_and_validation_is_closed(
    db_ready, monkeypatch,  # noqa: F811
):
    from portal.fleet_gateway import Observation
    from routers import admin

    monkeypatch.delenv("OMNI_STUDIO_SUPPORT_WEBHOOK_SECRET", raising=False)
    monkeypatch.setattr(admin, "fleet_observations", lambda: ([
        Observation(SUPPORT_CONFIRMATION.key, "Client_Bot", "signal_received", 999,
                    mini_crm_url="https://t.me/Client_Bot?start=fleet_crm"),
    ], ""))
    owner = operator(monkeypatch)
    visitor = registered("managedvisitor")
    page = owner.get("/admin/fleet")
    assert "Client_Bot" in page.text and "Только наблюдение" in page.text
    assert "start=fleet_crm" not in page.text
    assert visitor.get(PATH).status_code == 403
    assert owner.get("/automation/canvas/managed/client-bot").status_code == 404
    assert owner.get(PATH).status_code == 200
    auth = {"X-Omni-CSRF": owner.cookies["omni_portal_csrf"]}
    canvas = source_canvas(SUPPORT_CONFIRMATION).model_dump()
    assert visitor.put(PATH + "/draft", json={"canvas": canvas, "revision": 0}).status_code == 403
    assert owner.put("/automation/canvas/managed/client-bot/draft", headers=auth,
                     json={"canvas": canvas, "revision": 0}).status_code == 404
    change_text(canvas, "{{customer_email}} {{ticket}} {{promise}}")
    assert owner.put(PATH + "/draft", headers=auth, json={"canvas": canvas, "revision": 0}).status_code == 422
    change_text(canvas, "Тест для {{ticket}}. {{promise}}")
    wrong_graph = json.loads(json.dumps(canvas))
    wrong_graph["blocks"][0]["links"] = {"next": "done"}
    assert owner.put(PATH + "/draft", headers=auth,
                     json={"canvas": wrong_graph, "revision": 0}).status_code == 422
    assert owner.put(PATH + "/draft", headers=auth, json={"canvas": canvas, "revision": 0}).status_code == 200
    assert owner.post(PATH + "/release", headers=auth, json={"revision": 1, "confirm": True}).status_code == 409


def test_manage_own_bot_from_fleet_on_mobile(db_ready, monkeypatch):  # noqa: F811
    configure_bot(monkeypatch)
    playwright = pytest.importorskip("playwright.sync_api")
    owner = operator(monkeypatch)
    errors = []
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
            while not server.started and time.monotonic() < deadline:
                time.sleep(0.02)
            assert server.started
            with browser_api.chromium.launch(executable_path=chromium) as browser:
                page = browser.new_page(viewport={"width": 360, "height": 760})
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.on("dialog", lambda dialog: dialog.accept())
                page.context.add_cookies([{"name": n, "value": v, "url": origin} for n, v in owner.cookies.items()])
                page.goto(origin + "/admin/fleet")
                page.get_by_role("link", name=re.compile("Подтверждение приёма заявки")).click()
                page.wait_for_url("**" + PATH)
                page.get_by_role("button", name="Подтверждение клиенту", exact=True).click()
                page.get_by_label("Текст клиенту").fill("Принято №{{ticket}}. {{promise}}")
                page.get_by_label("Текст клиенту").press("Tab")
                page.get_by_role("button", name="Сохранить черновик").click()
                page.get_by_role("status").filter(has_text="Черновик сохранён").wait_for()
                page.get_by_role("button", name="Выпуск и откат").click()
                playwright.expect(page.locator("#pc-release-preview")).to_contain_text("Принято №DEMO-001")
                page.get_by_role("button", name="Опубликовать подтверждение").click()
                page.get_by_text("версия 1 работает").wait_for()
                # A slower preview must not leave a clickable rollback button that
                # silently drops the click while the dialog is still busy.
                page.route("**/preview", lambda route: (time.sleep(.25), route.continue_()))
                page.get_by_role("button", name="Выпуск и откат").click()
                page.get_by_label("Восстановить рабочую версию").select_option("0")
                page.get_by_role("button", name="Восстановить", exact=True).click()
                page.get_by_text("встроенный ответ", exact=True).wait_for()
                assert not errors
        finally:
            server.should_exit = True
            thread.join(5)
