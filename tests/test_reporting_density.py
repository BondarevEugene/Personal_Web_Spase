"""Real cabinet routes at workstation, laptop and phone widths."""
import os
import socket
import time
from datetime import UTC, datetime
from decimal import Decimal
from threading import Thread

import pytest
import uvicorn
from sqlalchemy import select
from test_accounting_admin import finance
from test_creative_content_studio import db_ready  # noqa: F401
from test_reporting_center import disable_external

from portal import reporting_stars_routes
from portal.db import session_factory
from portal.models import Customer
from server import app


def test_operator_density_real_pages(db_ready, monkeypatch):  # noqa: F811
    chromium = os.getenv("OMNI_TEST_CHROMIUM")
    if not chromium and os.getenv("OMNI_REQUIRE_WEB_BROWSER") != "1":
        pytest.skip("Browser not requested")
    browser_api = pytest.importorskip("playwright.sync_api")
    disable_external(monkeypatch)
    client = finance(monkeypatch)
    with session_factory()() as db:
        uid = db.scalar(select(Customer.id).where(Customer.username == "creativeowner"))
    monkeypatch.setenv("OMNI_NEXUS_OWNER_ID", uid)
    monkeypatch.setattr(reporting_stars_routes, "read", lambda _: ([
        {"title": "Food_Porn", "state": "ok", "key": "food_porn", "balance": Decimal(0),
         "generated": datetime.now(UTC), "transactions": [], "truncated": False}
    ], {"state": "unavailable"}))
    paths = (
        "/admin", "/admin/fleet", "/admin/fleet/food_porn/passport",
        "/admin/reports", "/admin/reports/stars?refresh=1",
        "/admin/fleet/food_porn/passport/stars", "/admin/finance",
        "/admin/analytics", "/account",
    )
    with socket.socket() as listener, browser_api.sync_playwright() as playwright:
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="warning"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            until = time.monotonic() + 5
            while not server.started and time.monotonic() < until:
                time.sleep(.02)
            assert server.started
            with playwright.chromium.launch(executable_path=chromium or playwright.chromium.executable_path) as browser:
                page = browser.new_page()
                page.context.add_cookies([{"name": k, "value": v, "url": origin} for k, v in client.cookies.items()])
                page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(origin) else route.abort())
                for width, height in ((1366, 768), (1920, 1080), (390, 844)):
                    page.set_viewport_size({"width": width, "height": height})
                    for path in paths:
                        result = page.goto(origin + path)
                        assert result and result.status == 200, path
                        page.wait_for_load_state("domcontentloaded")
                        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (width, path)
                        if path.startswith("/admin"):
                            assert page.locator("body").get_attribute("data-density") == "compact"
                            if page.locator(".ops-density-toggle").count():
                                assert page.locator(".ops-density-toggle").is_visible()
                        if page.locator("#ops-nav").count():
                            nav = page.locator("#ops-nav")
                            toggle = page.locator(".ops-nav-toggle")
                            assert nav.is_visible() == (width >= 960)
                            assert toggle.is_visible() == (width < 960)
                            if width >= 960:
                                assert 210 <= nav.evaluate("e => e.getBoundingClientRect().width") <= 240
                                assert page.locator(".ops-main").evaluate("e => e.clientWidth") <= 1260
                            else:
                                toggle.click()
                                assert nav.is_visible()
                                assert toggle.get_attribute("aria-expanded") == "true"
                                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                                assert nav.locator("a").first.evaluate("e => e.getBoundingClientRect().height") >= 44
                                page.keyboard.press("Escape")
                                assert not nav.is_visible()
                                assert toggle.get_attribute("aria-expanded") == "false"
                        if width == 390 and page.locator(".rc-form input:not([type=hidden])").count():
                            assert page.locator(".rc-form input:not([type=hidden])").first.evaluate(
                                "e => +parseFloat(getComputedStyle(e).fontSize)") >= 16
                page.set_viewport_size({"width": 1366, "height": 768})
                page.goto(origin + "/admin/reports/stars?refresh=1")
                h = page.locator(".rc-head h1").evaluate("e => parseFloat(getComputedStyle(e).fontSize)")
                assert 22 <= h <= 30
                compact_height = page.locator(".report-center").evaluate("e => e.offsetHeight")
                if os.getenv("OMNI_DENSITY_PREVIEW"):
                    page.screenshot(path="/tmp/omni_nav_desktop.png", full_page=True)
                page.get_by_role("button", name="Плотность интерфейса").click()
                assert page.locator("body").get_attribute("data-density") == "comfortable"
                assert page.locator(".report-center").evaluate("e => e.offsetHeight") > compact_height
                page.reload()
                assert page.locator("body").get_attribute("data-density") == "comfortable"
                page.get_by_role("button", name="Плотность интерфейса").click()
                assert page.locator("body").get_attribute("data-density") == "compact"
                if os.getenv("OMNI_DENSITY_PREVIEW"):
                    page.route("**/operator-density.css?*", lambda route: route.abort())
                    page.reload()
                    page.screenshot(path="/tmp/omni_density_before.png", full_page=True)
                    page.unroute("**/operator-density.css?*")
                    page.set_viewport_size({"width":390,"height":844})
                    page.reload()
                    page.locator(".ops-nav-toggle").click()
                    page.screenshot(path="/tmp/omni_nav_mobile.png")
        finally:
            server.should_exit = True
            thread.join(timeout=5)
