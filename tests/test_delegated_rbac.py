"""Real HTTP authorization tests: direct requests, not just hidden buttons."""
from sqlalchemy import select
from test_creative_content_studio import db_ready, operator, registered  # noqa: F401

from portal.db import session_factory
from portal.models import Customer
from portal.platform_roles import role_ids
from portal.rbac import DelegatedGrant, permitted


def admin(monkeypatch):
    client = operator(monkeypatch)
    monkeypatch.setenv("OMNI_ROLE_ADMIN_IDS", next(iter(role_ids("support"))))
    return client


def form(client, **fields):
    assert client.get("/admin/roles").status_code == 200
    return {"csrf_token": client.cookies["omni_portal_csrf"], **fields}


def grant(client, login, role, product="all", operations=("read",), action="grant"):
    return client.post("/admin/roles/delegated", follow_redirects=False, data=form(
        client, username=login, role=role, product=product, operations=list(operations), action=action))


def test_director_can_read_but_cannot_modify_or_export(db_ready, monkeypatch):  # noqa: F811
    owner = admin(monkeypatch)
    employee = registered("director_qa")
    assert employee.get("/admin").status_code == 403
    assert grant(owner, "director_qa", "director").status_code == 303
    overview = employee.get("/admin")
    assert overview.status_code == 200
    assert "Режим просмотра" in overview.text
    assert 'href="/admin/reports/stars"' in overview.text
    assert "ops-read-only" in overview.text
    assert 'href="/admin"' in employee.get("/account").text
    for path in ("/admin/roles", "/admin/management", "/admin/attention", "/admin/analytics",
                 "/admin/reports", "/admin/reports?kind=finance", "/admin/reports?kind=accounting",
                 "/admin/reports/treasury", "/admin/reports/stars",
                 "/admin/reports/order-quality", "/support/growth", "/support/desk",
                 "/support/projects", "/admin/fleet", "/admin/sites", "/support/content"):
        response = employee.get(path)
        assert response.status_code == 200, (path, response.status_code, response.text[:200])
    csrf = employee.cookies["omni_portal_csrf"]
    for path, fields in (
        ("/admin/swarms/create", {"name": "should-not-create"}),
        ("/admin/analytics/books", {"name": "should-not-create"}),
        ("/admin/roles/assignment", {"username": "director_qa", "role": "support", "action": "grant"}),
        ("/admin/roles/delegated", {"username": "director_qa", "role": "accountant",
                                   "product": "all", "operations": ["read", "create"], "action": "grant"}),
    ):
        assert employee.post(path, data={"csrf_token": csrf, **fields}).status_code == 403
    assert employee.get("/admin/reports/export/csv?kind=finance").status_code == 403
    assert employee.get("/admin/roles/technical").status_code == 403
    assert employee.get("/account/security/operations").status_code == 403
    # Guard against accidental privilege accumulation, and verify immediate revocation.
    assert grant(owner, "director_qa", "accountant", operations=("read", "create")).status_code == 409
    assert owner.post("/admin/roles/assignment", data=form(
        owner, username="director_qa", role="support", action="grant")).status_code == 409
    assert grant(owner, "director_qa", "director", operations=(), action="revoke").status_code == 303
    assert employee.get("/admin").status_code == 403
    assert employee.get("/admin/reports/stars").status_code == 403


def test_accounting_create_and_read_is_distinct(db_ready, monkeypatch):  # noqa: F811
    owner = admin(monkeypatch)
    employee = registered("accountant_qa")
    assert grant(owner, "accountant_qa", "accountant", operations=("read", "create")).status_code == 303
    assert employee.get("/admin/analytics").status_code == 200
    csrf = employee.cookies["omni_portal_csrf"]
    assert employee.post("/admin/analytics/books", data={"name": "QA book", "csrf_token": csrf},
                         follow_redirects=False).status_code == 303
    assert employee.get("/support/desk").status_code == 403
    assert employee.get("/admin/reports?kind=technical").status_code == 403
    assert employee.get("/admin/reports?kind=finance").status_code == 200
    assert employee.get("/admin/reports/export/csv?kind=finance").status_code == 403
    assert grant(owner, "accountant_qa", "accountant", operations=("read",)).status_code == 303
    assert employee.post("/admin/analytics/books", data={"name": "Blocked", "csrf_token": csrf}).status_code == 403


def test_scope_is_not_cross_product_or_global(db_ready, monkeypatch):  # noqa: F811
    owner = admin(monkeypatch)
    employee = registered("scoped_qa")
    assert grant(owner, "scoped_qa", "engineer", product="food_porn").status_code == 303
    assert employee.get("/admin").status_code == 200
    assert employee.get("/admin/fleet/food_porn/passport").status_code == 200
    assert employee.get("/admin/fleet/web_factory/passport").status_code == 403
    assert employee.get("/admin/fleet").status_code == 403
    assert employee.get("/admin/sites").status_code == 403
    assert grant(owner, "scoped_qa", "accountant", product="food_porn",
                 operations=("read", "create")).status_code == 422
    assert grant(owner, "scoped_qa", "accountant", product="food_porn").status_code == 303
    assert employee.get("/admin/finance").status_code == 403
    assert employee.get("/admin/finance?bot=food_porn&bot=numerologicsbot").status_code == 403
    assert employee.get("/admin/finance?bot=numerologicsbot").status_code == 403
    assert employee.get("/admin/analytics").status_code == 403
    # No legacy operator/finance membership is manufactured.
    with session_factory()() as db:
        uid = db.scalar(select(Customer.id).where(Customer.username == "scoped_qa"))
        assert db.get(DelegatedGrant, (uid, "engineer", "food_porn"))
    assert uid not in role_ids("support")
    assert uid not in role_ids("finance")


def test_invite_first_error_is_actual_html(db_ready, monkeypatch):  # noqa: F811
    owner = admin(monkeypatch)
    response = grant(owner, "not_registered", "director")
    assert response.status_code == 404 and "text/html" in response.headers["content-type"]
    assert "Сначала создайте приглашение" in response.text
    assert "#invitations" in response.text
    response = owner.post("/admin/roles/assignment", data=form(
        owner, username="not_registered", role="support", action="grant"))
    assert response.status_code == 404 and "text/html" in response.headers["content-type"]


def test_policy_unknown_routes_and_mutations_fail_closed():
    director = (("director", "all", frozenset({"read"})),)
    assert permitted(director, "GET", "/admin/reports/stars")
    assert not permitted(director, "POST", "/admin/reports/stars")
    assert not permitted(director, "GET", "/admin/reports/new-sensitive-route")
    assert not permitted(director, "GET", "/admin/reports", {"kind": ["finance", "technical"]})
    assert not permitted(director, "GET", "/admin/reports/order-quality", {"format": ["xlsx"]})
    assert not permitted(director, "GET", "/admin/reports/treasury", {"export": ["csv"]})
    assert not permitted((("director", "all", frozenset({"read", "edit"})),), "GET", "/admin")


def test_director_browser_no_edit_controls(db_ready, monkeypatch):  # noqa: F811
    import os
    import socket
    import threading
    import time
    from pathlib import Path

    import pytest
    import uvicorn

    from server import app

    browser_api = pytest.importorskip("playwright.sync_api")
    owner = admin(monkeypatch)
    employee = registered("director_browser")
    assert grant(owner, "director_browser", "director").status_code == 303
    with browser_api.sync_playwright() as playwright:
        chromium = os.getenv("OMNI_TEST_CHROMIUM") or playwright.chromium.executable_path
        if not Path(chromium).is_file():
            if os.getenv("OMNI_REQUIRE_WEB_BROWSER"):
                pytest.fail("Chromium unavailable")
            pytest.skip("Chromium unavailable")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
        worker = threading.Thread(target=server.run, daemon=True)
        worker.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(.05)
            assert server.started
            origin = f"http://127.0.0.1:{port}"
            with playwright.chromium.launch(executable_path=chromium, args=["--no-sandbox"]) as browser:
                for width in (360, 1440):
                    context = browser.new_context(viewport={"width": width, "height": 900})
                    context.add_cookies([{"name": key, "value": val, "url": origin}
                                         for key, val in employee.cookies.items()])
                    page = context.new_page()
                    page.goto(origin + "/admin")
                    assert page.get_by_role("heading", name="Доступные разделы").is_visible()
                    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
                    page.goto(origin + "/admin/analytics")
                    assert page.locator("body.ops-read-only").count() == 1
                    assert page.locator('form[method="post"]:visible').count() == 0
                    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
                    context.close()
        finally:
            server.should_exit = True
            worker.join(5)
