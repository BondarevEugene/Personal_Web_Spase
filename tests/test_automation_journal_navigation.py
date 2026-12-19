"""Automation Studio has one authenticated journal; old bookmarks still work."""

import os
import socket
import time
from pathlib import Path
from threading import Thread

import pytest
import uvicorn
from fastapi.testclient import TestClient
from test_creative_content_studio import db_ready, registered  # noqa: F401

from portal.routes import _workspace_login_target
from server import app

JOURNAL = "/automation/studio/runs"
EDITOR = "/automation/studio"
OLD = "/automation/control"


def test_journal_is_one_studio_tab_and_keeps_existing_login_boundary(db_ready):  # noqa: F811
    guest = TestClient(app)
    alias = guest.get(OLD, follow_redirects=False)
    assert alias.status_code == 307 and alias.headers["location"] == JOURNAL
    protected = guest.get(JOURNAL, follow_redirects=False)
    assert protected.status_code == 303
    assert protected.headers["location"] == "/account/login?next=" + JOURNAL
    assert "control-history" not in protected.text
    assert guest.get("/api/v1/automation/control/summary").status_code == 401
    form = guest.get(protected.headers["location"]).text
    assert f'name="next" value="{JOURNAL}"' in form
    assert _workspace_login_target(JOURNAL) == JOURNAL
    assert _workspace_login_target("//outside.example/") == ""
    assert _workspace_login_target(JOURNAL + "?next=https://outside.example") == ""

    editor = guest.get(EDITOR).text
    assert f'href="{EDITOR}" aria-current="page">Сценарии' in editor
    assert f'href="{JOURNAL}">Журнал запусков' in editor
    assert OLD not in editor and 'id="auto-run"' in editor

    customer = registered("journalowner")
    page = customer.get(OLD)
    assert page.status_code == 200 and page.url.path == JOURNAL
    assert page.headers["cache-control"] == "private, no-store"
    assert f'href="{JOURNAL}" aria-current="page">Журнал запусков' in page.text
    assert "<h1>Журнал запусков</h1>" in page.text
    assert "Integration Hub" not in page.text and "Integration Control Center" not in page.text
    assert 'id="control-tools"' in page.text and 'id="control-connect-form"' in page.text
    data = customer.get("/api/v1/automation/control/summary")
    assert data.status_code == 200 and data.json()["sampled_run_count"] == 0


def test_journal_switches_from_studio_and_fits_phone(db_ready):  # noqa: F811
    customer = registered("journalphone")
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
            deadline = time.monotonic() + 5
            while not server.started and time.monotonic() < deadline:
                time.sleep(.02)
            assert server.started
            with playwright.chromium.launch(executable_path=chromium) as browser:
                page = browser.new_page(viewport={"width": 360, "height": 780})
                page.context.add_cookies([{"name": k, "value": v, "url": origin} for k, v in customer.cookies.items()])
                page.goto(origin + EDITOR)
                page.get_by_role("link", name="Журнал запусков", exact=True).click()
                page.wait_for_url("**" + JOURNAL)
                browser_api.expect(page.get_by_role("heading", name="Журнал запусков", exact=True)).to_be_visible()
                browser_api.expect(page.get_by_text("Сохранённых запусков пока нет.")).to_be_visible()
                page.get_by_role("button", name="Обновить журнал").click()
                browser_api.expect(page.get_by_text("Сохранённых запусков пока нет.")).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.get_by_text("Подключения и диагностика", exact=True).click()
                browser_api.expect(page.get_by_role("heading", name="Мои подключения · Google / Meta")).to_be_visible()
                page.get_by_role("link", name="Сценарии", exact=True).click()
                page.wait_for_url("**" + EDITOR)
        finally:
            server.should_exit = True
            thread.join(5)
