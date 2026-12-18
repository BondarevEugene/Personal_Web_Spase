"""User navigation, role visibility and private cache behaviour of the HTML map."""
import os
import socket
import time
from pathlib import Path
from threading import Thread

import pytest
import uvicorn
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_creative_content_studio import db_ready, operator, registered  # noqa: F401

from portal.db import session_factory
from portal.models import Customer
from server import app


def test_map_from_home_and_public_footer(db_ready):  # noqa: F811
    client = TestClient(app)
    for url in ("/", "/services", "/cases"):
        assert 'href="/sitemap"' in client.get(url).text
    response = client.get("/sitemap")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    assert "Cookie" in response.headers["vary"]
    assert "noindex" in response.headers["x-robots-tag"]
    assert 'href="/account/login"' in response.text
    for link in ("/", "/studio", "/services", "/cases", "/demo", "/journal", "/trust"):
        assert f'href="{link}"' in response.text
        assert client.get(link).status_code == 200
    for link in ("/account/projects", "/bots/lab", "/admin", "/admin/swarms", "/admin/fleet"):
        assert f'href="{link}"' not in response.text


def test_map_reveals_workspace_and_operator_links_according_to_existing_roles(db_ready, monkeypatch):  # noqa: F811
    client = registered("mapcustomer")
    response = client.get("/sitemap")
    for link in ("/account", "/account/projects", "/account/tickets", "/account/billing",
                 "/automation/canvas", "/bots/lab"):
        assert f'href="{link}"' in response.text
        assert client.get(link, follow_redirects=False).status_code == 200
    assert 'href="/admin/fleet"' not in response.text
    assert client.get("/admin/fleet").status_code == 403

    staff = operator(monkeypatch)
    result = staff.get("/sitemap")
    for link in ("/admin", "/admin/attention", "/support/growth", "/support/desk",
                 "/ops/telegram-support", "/admin/fleet", "/admin/swarms"):
        assert f'href="{link}"' in result.text
        assert staff.get(link, follow_redirects=False).status_code == 200
    assert 'href="/admin/finance"' not in result.text
    with session_factory()() as db:
        finance_id = db.scalar(select(Customer.id).where(Customer.username == "creativeowner"))
    monkeypatch.setenv("OMNI_FINANCE_OPERATOR_IDS", finance_id)
    assert 'href="/admin/finance"' in staff.get("/sitemap").text
    assert staff.get("/admin/finance", follow_redirects=False).status_code == 200
    assert 'href="/admin/finance"' not in client.get("/sitemap").text


def test_html_map_does_not_change_xml_discovery(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.setenv("OMNI_PUBLIC_BASE_URL", "https://example.org")
    response = TestClient(app).get("/sitemap.xml")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/xml")
    assert "/account/" not in response.text and "/admin" not in response.text


def test_mobile_map_from_home_menu(db_ready):  # noqa: F811
    playwright = pytest.importorskip("playwright.sync_api")
    with socket.socket() as listener, playwright.sync_playwright() as browser_api:
        chromium = os.getenv("OMNI_TEST_CHROMIUM") or browser_api.chromium.executable_path
        if not Path(chromium).exists():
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
                page = browser.new_page(viewport={"width": 320, "height": 700})
                page.goto(origin)
                page.locator(".of-mobile-menu summary").click()
                page.locator(".of-mobile-menu").get_by_role("link", name="Карта сайта").click()
                page.wait_for_url("**/sitemap")
                assert page.get_by_role("heading", name="Карта сайта").is_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.get_by_role("link", name="Войти в кабинет").click()
                page.wait_for_url("**/account/login")
        finally:
            server.should_exit = True
            thread.join(5)
