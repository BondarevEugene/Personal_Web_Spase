"""Separate private Control release channel, shared scoped token and owner manifest."""
import json

from fastapi.testclient import TestClient
from sqlalchemy import select
from test_control_mobile import _approve, _headers, _owner, _redeem, _start
from test_creative_content_studio import db_ready  # noqa: F401
from test_mobile_release_core import receipt as genos_receipt

from portal import control_releases as ctl
from portal import mobile_releases as gen
from portal.db import session_factory
from routers import control_mobile as mobile_routes
from server import app

PIN = "2" * 64
TOKEN = "test-control-ingest-" + "x" * 36
GEN_PIN = "1" * 64
GEN_TOKEN = "test-gen-ingest-" + "y" * 36
READ_TOKEN = "test-fine-grained-" + "r" * 32
ROOT = "/admin/sites/mobile/control"


def receipt(code=4, **kwargs):
    return {
        "schema": 1, "app": "omni-control", "platform": "android", "channel": "stable",
        "package": ctl.PACKAGE, "version_code": code, "version_name": "0.2.0",
        "sha256": "a" * 64, "signer_sha256": PIN, "bytes": 1234,
        "url": ctl.REPO_URL + f"/releases/download/control-android-c{code}/OmniFactory-Control.apk",
        "published_at": "2026-12-25T00:00:00Z", "notes": "Private synthetic fixture",
        "source_commit": "b" * 40, "release_commit": "c" * 40, "run_id": 123,
        "signature_verified": True, "launch_verified": True, **kwargs,
    }


def configure(monkeypatch):
    monkeypatch.setenv(ctl.PIN_ENV, PIN)
    monkeypatch.setenv(ctl.TOKEN_ENV, TOKEN)
    monkeypatch.setenv(gen.PIN_ENV, GEN_PIN)
    monkeypatch.setenv(gen.TOKEN_ENV, GEN_TOKEN)
    monkeypatch.delenv(gen.GITHUB_TOKEN_ENV, raising=False)
    monkeypatch.delenv(ctl.GITHUB_TOKEN_ENV, raising=False)
    monkeypatch.setenv(gen.SHARED_GITHUB_TOKEN_ENV, READ_TOKEN)


def test_closed_channel_with_owner_bearer_and_independent_history(db_ready, monkeypatch):  # noqa: F811
    configure(monkeypatch)
    mobile_routes._RATE.clear()
    owner = _owner(monkeypatch)
    guest = TestClient(app)
    assert guest.get(ROOT, follow_redirects=False).status_code == 303
    assert guest.get(ctl.MANIFEST_PATH, headers={"X-Omni-Control": "1"}).status_code == 401
    assert guest.get("/mobile/releases/omni-control/android/stable.json").status_code == 404
    assert guest.post(ctl.INGEST_PATH, headers={"Authorization": "Bearer " + GEN_TOKEN},
                      json=receipt()).status_code == 401
    auth = {"Authorization": "Bearer " + TOKEN}
    assert guest.post(ctl.INGEST_PATH, headers=auth, json=receipt(url=gen.REPO_URL + "/releases/download/v1/A.apk")).status_code == 422
    assert guest.post(ctl.INGEST_PATH, headers=auth, json=receipt(version_code=3)).status_code == 422
    assert guest.post(ctl.INGEST_PATH, headers=auth, json=receipt()).status_code == 201
    assert guest.post(ctl.INGEST_PATH, headers=auth, json=receipt()).json()["created"] is False
    assert guest.post(ctl.INGEST_PATH, headers=auth, json=receipt(release_commit="d" * 40)).status_code == 409
    # Equal version codes in other app are independent.
    assert guest.post(gen.INGEST_PATH, headers={"Authorization": "Bearer " + GEN_TOKEN},
                      json=genos_receipt(4, signer_sha256=GEN_PIN)).status_code == 201
    with session_factory()() as db:
        assert ctl.channel(db).revision == 1 and gen.channel(db).revision == 1
    page = owner.get(ROOT)
    assert page.status_code == 200
    assert "Закрытый APK" in page.text and 'name="visibility" value="repository"' in page.text
    assert 'value="public"' not in page.text
    pair = _start(guest)
    _approve(owner, pair)
    token = _redeem(guest, pair).json()["token"]
    assert guest.get(ctl.MANIFEST_PATH, headers=_headers(token)).status_code == 404
    calls = []
    monkeypatch.setattr(ctl, "verify_asset", lambda row, mode: calls.append((row.version_code, mode)))
    form = {"csrf_token": owner.cookies["omni_portal_csrf"], "revision": 1, "version_code": 4,
            "visibility": "repository", "confirm": "publish"}
    assert owner.post(ROOT + "/publish", data={**form, "csrf_token": "bad"}).status_code == 403
    assert owner.post(ROOT + "/publish", data={**form, "visibility": "public"}).status_code == 422
    assert not calls
    page = owner.get(ROOT)
    form["csrf_token"] = owner.cookies["omni_portal_csrf"]
    assert owner.post(ROOT + "/publish", data=form).status_code == 200
    assert calls == [(4, "repository")]
    response = guest.get(ctl.MANIFEST_PATH, headers=_headers(token))
    assert response.status_code == 200 and response.json()["app"] == "omni-control"
    assert response.json()["url"] == receipt()["url"]
    assert "release_commit" not in response.json() and "source_commit" not in response.json()
    assert response.headers["cache-control"] == "private, no-store"
    assert guest.get(gen.MANIFEST_PATH).status_code == 404
    snapshot = guest.get(mobile_routes.API + "/snapshot", headers=_headers(token)).json()
    assert snapshot["control_releases"]["active_code"] == 4 and snapshot["releases"]["active_code"] is None
    owner.get(ROOT)
    assert owner.post(ROOT + "/withdraw", data={"csrf_token": owner.cookies["omni_portal_csrf"],
        "revision": 2, "version_code": 4, "confirm": "withdraw"}).status_code == 200
    assert guest.get(ctl.MANIFEST_PATH, headers=_headers(token)).status_code == 404
    assert guest.post(ctl.INGEST_PATH, headers=auth, json=receipt(3)).status_code == 409
    with session_factory()() as db:
        assert ctl.channel(db).high_water == 4 and gen.channel(db).high_water == 0
        assert len(db.scalars(select(ctl.MobileReleaseAudit)).all()) == 3
        assert len(db.scalars(select(gen.MobileReleaseAudit)).all()) == 1


def test_private_asset_repo_tag_and_credential_scope(db_ready, monkeypatch):  # noqa: F811
    configure(monkeypatch)
    assert gen.repo_read_configured() and ctl.repo_read_configured()
    monkeypatch.setenv(gen.GITHUB_TOKEN_ENV, "dedicated-gen-" + "g" * 30)
    assert gen.github_read_token(gen.GITHUB_TOKEN_ENV) != ctl.github_read_token(ctl.GITHUB_TOKEN_ENV)
    with session_factory()() as db:
        row = ctl.stage(db, ctl.Candidate.model_validate(receipt()))[0]
    calls = []
    private = True
    tag_commit = row.release_commit

    def fake(host, target, headers, limit, deadline, **kw):
        calls.append((host, target, dict(headers)))
        if target == "/repos/" + ctl.REPO:
            raw = json.dumps({"private": private, "full_name": ctl.REPO}).encode()
            return "body", raw, len(raw)
        if "/releases/tags/" in target:
            raw = json.dumps({
                "tag_name": "control-android-c4", "draft": False, "immutable": True,
                "assets": [{"id": 321, "name": "OmniFactory-Control.apk", "browser_download_url": row.url,
                            "size": row.size_bytes, "state": "uploaded", "digest": "sha256:" + row.sha256}],
            }).encode()
            return "body", raw, len(raw)
        if "/commits/refs%2Ftags%2Fcontrol-android-c4" in target:
            return "body", tag_commit.encode(), 40
        if "/releases/assets/" in target:
            return "redirect", gen._redirect_url("https://release-assets.githubusercontent.com/a?synthetic=1"), 0
        if host == "release-assets.githubusercontent.com":
            assert not headers
            return "body", row.sha256, row.size_bytes
        raise AssertionError(target)

    monkeypatch.setattr(ctl, "_read_http", fake)
    ctl.verify_asset(row, "repository")
    assert len(calls) == 5 and all(call[2].get("Authorization") == "Bearer " + READ_TOKEN for call in calls[:4])
    assert calls[-1][2] == {}
    private = False
    try:
        ctl.verify_asset(row, "repository")
    except ctl.ReleaseError as exc:
        assert exc.code == "repo_not_private"
    else:
        raise AssertionError("public repository was accepted")
    private = True
    tag_commit = row.source_commit
    try:
        ctl.verify_asset(row, "repository")
    except ctl.ReleaseError as exc:
        assert exc.code == "source_mismatch"
    else:
        raise AssertionError("public source commit accepted as private tag target")
