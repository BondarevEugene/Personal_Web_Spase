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
from portal.security import SESSION_COOKIE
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
    for link in ("/account/projects", "/bots/lab", "/admin", "/admin/swarms", "/admin/fleet",
                 "/admin/fleet/registry", "/admin/management"):
        assert f'href="{link}"' not in response.text
    assert 'href="/admin/bots/api"' not in response.text.split("</main>", 1)[0]
    assert 'href="/admin/bots/api"' in response.text.split("</main>", 1)[1]
    assert client.get("/admin/bots/api", follow_redirects=False).status_code == 303


def test_map_reveals_workspace_and_operator_links_according_to_existing_roles(db_ready, monkeypatch):  # noqa: F811
    client = registered("mapcustomer")
    response = client.get("/sitemap")
    for link in ("/account", "/account/projects", "/account/tickets", "/account/billing",
                 "/automation/canvas", "/automation/studio", "/automation/studio/runs", "/bots/lab"):
        assert f'href="{link}"' in response.text
        assert client.get(link, follow_redirects=False).status_code == 200
    assert 'href="/admin/fleet"' not in response.text
    assert 'href="/admin/bots/api"' not in response.text.split("</main>", 1)[0]
    assert 'href="/admin/bots/api"' in response.text.split("</main>", 1)[1]
    assert client.get("/admin/bots/api", follow_redirects=False).status_code == 403
    assert "Шаги Food_Porn" not in response.text
    assert client.get("/admin/fleet").status_code == 403

    staff = operator(monkeypatch)
    result = staff.get("/sitemap")
    for link in ("/admin", "/admin/attention", "/support/growth", "/support/desk",
                 "/ops/telegram-support", "/admin/fleet", "/admin/swarms", "/admin/bots/api",
                 "/admin/fleet/registry", "/admin/management"):
        assert f'href="{link}"' in result.text
        assert staff.get(link, follow_redirects=False).status_code == 200
    assert 'href="/sitemap"' in staff.get("/admin").text
    managed = "/automation/canvas/managed/food-porn-menu-steps"
    assert f'href="{managed}"' in result.text
    assert staff.get(managed, follow_redirects=False).status_code == 200
    assert client.get(managed, follow_redirects=False).status_code == 403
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


def test_mobile_map_from_home_menu(db_ready, monkeypatch):  # noqa: F811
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

                staff = operator(monkeypatch)
                page.context.add_cookies([{"name": SESSION_COOKIE, "value": staff.cookies[SESSION_COOKIE],
                                           "url": origin}])
                page.goto(origin + "/admin")
                page.get_by_role("link", name="Карта сайта").click()
                page.wait_for_url("**/sitemap")
                shortcuts = page.get_by_role("navigation", name="Быстрые переходы")
                for title in ("Заявки и продажи", "Реестр ботов", "Отчёт по работе", "Единая очередь"):
                    link = shortcuts.get_by_role("link", name=title)
                    box = link.bounding_box()
                    assert box is not None and 0 <= box["y"] < box["y"] + box["height"] < 700
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                if screenshot := os.getenv("OMNI_MAP_SCREENSHOT"):
                    page.screenshot(path=screenshot)
                search = page.get_by_role("searchbox", name="Поиск по карте")
                search.fill("несуществующий раздел")
                assert page.get_by_text("Ничего не найдено.", exact=False).is_visible()
                search.fill("Swagger")
                assert page.get_by_role("link", name="API ботов · Swagger").is_visible()
                assert not page.get_by_role("link", name="Мои проекты", exact=True).is_visible()
                search.fill("")
                bots = page.locator("#bots")
                assert not bots.get_by_role("link", name="Группы проектов").is_visible()
                bots.locator("summary").get_by_text("Боты и API", exact=True).click()
                assert bots.get_by_role("link", name="Группы проектов").is_visible()
                bots.get_by_role("link", name="Шаги Food_Porn").click()
                page.wait_for_url("**/automation/canvas/managed/food-porn-menu-steps")
        finally:
            server.should_exit = True
            thread.join(5)
