"""Client grant flow through authenticated pages and actual OAuth vault ownership."""

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select
from test_railway_resource_bindings import (
    ENVIRONMENT,
    PROJECT,
    ROOT,
    SERVICE,
    connect,
    create_plan,
    csrf,
    db_ready,  # noqa: F401
    register,
    sample_provider,
)

from portal.client_cloud_access import ClientCloudGrant
from portal.db import session_factory
from portal.models import CloudOAuthConnection, CloudRuntimeSignal, Customer, utcnow
from routers import client_cloud
from server import app

OWNER, TEAM = client_cloud.OWNER, client_cloud.TEAM


def _grant_form(browser, where=OWNER, **kwargs):
    r = browser.get(where)
    assert r.status_code == 200, r.text
    return {"csrf_token": browser.cookies["omni_portal_csrf"], **kwargs}


def _setup(monkeypatch):
    owner = register("clientowner")
    cross = register("crossowner")
    team = register("ownerhelper")
    with session_factory()() as db:
        team_id = db.scalar(select(Customer.id).where(Customer.username == "ownerhelper"))
    monkeypatch.setenv("OMNI_SUPPORT_OPERATOR_IDS", team_id)
    monkeypatch.setenv("OMNI_CLIENT_CLOUD_OPERATOR_IDS", team_id)
    plan = create_plan(owner, "client-cloud-resource-plan")
    connect("clientowner")
    monkeypatch.setattr("api.railway_resources.inspect_binding", sample_provider)
    r = owner.post(ROOT + "/bindings", headers=csrf(owner), json={
        "plan_id": plan, "project_id": PROJECT, "service_id": SERVICE, "environment_id": ENVIRONMENT,
    })
    assert r.status_code == 200, r.text
    return owner, cross, team, r.json()["binding"]["id"]


def _grant(owner, binding_id, **options):
    response = owner.post(OWNER + f"/grant/{binding_id}", data=_grant_form(
        owner, days=7, consent="true", **options,
    ), follow_redirects=False)
    assert response.status_code == 303, response.text
    with session_factory()() as db:
        return db.scalar(select(ClientCloudGrant).where(ClientCloudGrant.active_binding == binding_id))


def test_byoc_client_read_revocation_and_isolation(db_ready, monkeypatch):  # noqa: F811
    owner, cross, team, binding = _setup(monkeypatch)
    guest = TestClient(app)
    assert guest.get(TEAM, follow_redirects=False).status_code == 303
    assert cross.get(TEAM).status_code == 403
    assert "railway-client" not in team.get(TEAM).text
    assert SERVICE not in cross.get(OWNER).text
    assert cross.post(OWNER + f"/grant/{binding}", data=_grant_form(
        cross, days=7, consent="true",
    )).status_code == 404
    no_csrf = owner.post(OWNER + f"/grant/{binding}", data={"days": 7, "consent": "true", "csrf_token": "invalid"})
    assert no_csrf.status_code == 403
    grant = _grant(owner, binding)
    detail = f"{TEAM}/{grant.id}"
    assert "railway-client" in team.get(TEAM).text
    assert "Не настроен" not in team.get(detail).text  # The card has its own independent signal label.
    assert "Сигнал приложения не настроен" in team.get(detail).text
    called = []

    def inspected(token, *ids):
        assert token == "auth-test-token-clientowner"
        called.append(ids)
        data = sample_provider(token, *ids)
        data["secrets"] = "never-share"
        return data

    monkeypatch.setattr(client_cloud, "inspect_binding", inspected)
    assert team.post(detail + "/check", data=_grant_form(team, detail, revision=1),
                     follow_redirects=False).status_code == 303
    page = team.get(detail).text
    assert "SUCCESS" in page and "Удачная проверка Railway" in page
    assert all(value not in page for value in ("never-share", "auth-test-token", "Customer project"))
    assert called == [(PROJECT, SERVICE, ENVIRONMENT)]
    assert team.post(detail + "/check", data=_grant_form(team, detail, revision=3)).status_code == 429
    assert team.post(detail + "/propose", data=_grant_form(team, detail, revision=3, level="INFO")).status_code == 409
    with session_factory()() as db:
        db.add(CloudRuntimeSignal(binding_id=binding, token_digest="a" * 64, issued_at=utcnow(),
                                  last_seen_at=utcnow(), reported_state="degraded"))
        db.commit()
    assert "Приложение сообщает о сбое" in team.get(detail).text
    assert owner.post(OWNER + f"/revoke/{grant.id}", data=_grant_form(owner),
                      follow_redirects=False).status_code == 303
    assert team.get(detail).status_code == 404
    assert "railway-client" not in team.get(TEAM).text


def test_access_requires_team_role_and_does_not_move_on_oauth_change(db_ready, monkeypatch):  # noqa: F811
    owner, _, team, binding = _setup(monkeypatch)
    grant = _grant(owner, binding)
    detail = f"{TEAM}/{grant.id}"
    monkeypatch.setenv("OMNI_CLIENT_CLOUD_OPERATOR_IDS", "")
    assert team.get(detail).status_code == 403
    with session_factory()() as db:
        permission = db.scalar(select(Customer.id).where(Customer.username == "ownerhelper"))
        monkeypatch.setenv("OMNI_CLIENT_CLOUD_OPERATOR_IDS", permission)
        conn = db.get(CloudOAuthConnection, grant.connection_id)
        conn.remote_subject = "another-railway-account"
        db.commit()
    assert team.get(detail).status_code == 404
    new_grant = _grant(owner, binding)
    assert new_grant.id != grant.id
    new_detail = f"{TEAM}/{new_grant.id}"
    assert team.get(new_detail).status_code == 200
    r = owner.delete("/api/v1/cloud/railway/disconnect", headers=csrf(owner))
    assert r.status_code == 204
    with session_factory()() as db:
        assert db.get(ClientCloudGrant, new_grant.id).revoked_at is not None
    assert team.get(new_detail).status_code == 404


def test_write_requires_unexpired_owner_grant_and_explicit_confirmation(db_ready, monkeypatch):  # noqa: F811
    owner, cross, team, binding = _setup(monkeypatch)
    grant = _grant(owner, binding, proposals="true")
    detail = f"{TEAM}/{grant.id}"
    decision = OWNER + f"/decision/{grant.id}"
    puts = []
    monkeypatch.setattr(client_cloud, "inspect_binding", sample_provider)
    monkeypatch.setattr(client_cloud, "stage_log_level", lambda *args: puts.append(args))
    assert team.post(detail + "/propose", data=_grant_form(team, detail, revision=1, level="WARN")).status_code == 422
    assert team.post(detail + "/propose", data=_grant_form(team, detail, revision=1, level="WARNING"),
                     follow_redirects=False).status_code == 303
    assert puts == []
    assert "LOG_LEVEL = WARNING" in owner.get(OWNER).text
    ack = {"revision": 2, "decision": "apply", "confirm": "ПОДТВЕРЖДАЮ"}
    assert cross.post(decision, data=_grant_form(cross, **ack)).status_code == 404
    assert team.post(decision, data=_grant_form(team, **ack)).status_code == 404
    assert owner.post(decision, data=_grant_form(owner, **dict(ack, confirm="да"))).status_code == 422
    assert not puts
    assert owner.post(decision, data=_grant_form(owner, **ack), follow_redirects=False).status_code == 303
    assert owner.post(decision, data=_grant_form(owner, **ack)).status_code == 409
    assert puts == [("auth-test-token-clientowner", {
        "project_id": PROJECT, "environment_id": ENVIRONMENT, "service_id": SERVICE,
    }, "WARNING")]
    assert "Railway принял LOG_LEVEL" in owner.get(OWNER).text
    with session_factory()() as db:
        db.get(ClientCloudGrant, grant.id).expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
    assert team.get(detail).status_code == 404
    assert owner.post(decision, data=_grant_form(owner, **ack)).status_code == 404


def test_inflight_read_cannot_store_results_after_revoke(db_ready, monkeypatch):  # noqa: F811
    owner, _, team, binding = _setup(monkeypatch)
    grant = _grant(owner, binding)
    detail = f"{TEAM}/{grant.id}"

    def revoke_during_read(token, *ids):
        assert owner.post(OWNER + f"/revoke/{grant.id}", data=_grant_form(owner),
                          follow_redirects=False).status_code == 303
        return sample_provider(token, *ids)

    monkeypatch.setattr(client_cloud, "inspect_binding", revoke_during_read)
    assert team.post(detail + "/check", data=_grant_form(team, detail, revision=1)).status_code == 404
    with session_factory()() as db:
        assert db.get(ClientCloudGrant, grant.id).snapshot_json is None


def test_client_consent_and_cloud_card_on_360px(db_ready, monkeypatch):  # noqa: F811
    import os
    import socket
    import threading
    import time
    from pathlib import Path

    import pytest
    import uvicorn

    browser_api = pytest.importorskip("playwright.sync_api")
    owner, _, team, _ = _setup(monkeypatch)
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
        runner = threading.Thread(target=server.run, daemon=True)
        runner.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(.05)
            assert server.started
            origin = f"http://127.0.0.1:{port}"
            with playwright.chromium.launch(executable_path=chromium, args=["--no-sandbox"]) as browser:
                owner_page = browser.new_page(viewport={"width": 360, "height": 780}, is_mobile=True, has_touch=True)
                owner_page.context.add_cookies([
                    {"name": name, "value": value, "url": origin} for name, value in owner.cookies.items()
                ])
                owner_page.goto(origin + "/bots/lab")
                owner_page.get_by_role("link", name="Доступ к обслуживанию").click()
                owner_page.get_by_role("checkbox", name="Разрешаю команде обслуживания", exact=False).check()
                owner_page.get_by_role("button", name="Выдать разрешение").click()
                owner_page.get_by_role("button", name="Отозвать доступ").wait_for()
                assert owner_page.evaluate("document.documentElement.scrollWidth === innerWidth")
                ops = browser.new_page(viewport={"width": 360, "height": 780}, is_mobile=True, has_touch=True)
                ops.context.add_cookies([{"name": name, "value": value, "url": origin}
                                         for name, value in team.cookies.items()])
                ops.goto(origin + TEAM)
                ops.get_by_role("link", name="Карточка · Облако").click()
                ops.get_by_role("button", name="Проверить состояние в Railway").wait_for()
                assert ops.evaluate("document.documentElement.scrollWidth === innerWidth")
                if shot := os.getenv("OMNI_CLIENT_CLOUD_SCREENSHOT"):
                    ops.screenshot(path=shot)
                owner_page.get_by_role("button", name="Отозвать доступ").click()
                owner_page.get_by_role("button", name="Выдать разрешение").wait_for()
                assert ops.reload().status == 404
        finally:
            server.should_exit = True
            runner.join(5)
