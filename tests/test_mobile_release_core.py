"""Fast deterministic tests for immutable mobile release state and asset gates."""
import hashlib
import json

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from portal import mobile_releases as r

PIN = "1" * 64
TOKEN = "test-ingest-" + "a" * 40
APK = b"test apk bytes (not a real APK)"
SHA = hashlib.sha256(APK).hexdigest()


def receipt(code=4, **overrides):
    return {
        "schema": 1, "app": "gen-os", "platform": "android", "channel": "stable",
        "package": r.PACKAGE, "version_code": code, "version_name": f"0.3.{code}",
        "sha256": SHA, "signer_sha256": PIN, "bytes": len(APK),
        "url": r.REPO_URL + f"/releases/download/v0.3.{code}/GEN-OS.apk",
        "published_at": "2026-12-25T00:01:00Z", "notes": "Test release notes",
        "source_commit": "a" * 40, "run_id": 121, "signature_verified": True,
        "launch_verified": True, **overrides,
    }


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv(r.PIN_ENV, PIN)
    monkeypatch.setenv(r.TOKEN_ENV, TOKEN)


@pytest.fixture
def db_factory(tmp_path):
    engine = create_engine("sqlite:///" + (tmp_path / "mobile.sqlite3").as_posix())
    for model in (r.MobileReleaseChannel, r.MobileRelease, r.MobileReleaseAudit):
        model.__table__.create(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        db.add(r.MobileReleaseChannel(app=r.APP, revision=0, high_water=0))
        db.commit()
    yield factory
    engine.dispose()


def test_ci_receipt_strict_and_safe(configured):
    c = r.Candidate.model_validate(receipt())
    assert c.signer_sha256 == PIN and c.version_code == 4 and r.authorize_ingest("Bearer " + TOKEN)
    assert not r.authorize_ingest("Bearer other")
    for overwrite in (
        {"version_code": True}, {"schema": True}, {"launch_verified": 1}, {"signature_verified": False},
        {"bytes": r.MAX_APK_BYTES + 1}, {"sha256": "g" * 64}, {"url": "https://127.0.0.1/app.apk"},
        {"url": receipt()["url"] + "?token=secret"}, {"url": "https://github.com/else/GEN-OS/releases/download/v1/a.apk"},
        {"url": r.REPO_URL + "/actions/runs/12/artifacts"}, {"published_at": "2026-02-30T00:00:00Z"},
        {"notes": "x\x00y"}, {"unknown": 7},
    ):
        with pytest.raises(ValidationError):
            r.Candidate.model_validate(receipt(**overwrite))


def test_stage_publish_withdraw_and_no_downgrade(configured, db_factory, monkeypatch):
    with db_factory() as db:
        assert r.public_offer(db) is None
        row, new = r.stage(db, r.Candidate.model_validate(receipt()))
        assert new and row.status == "candidate" and r.channel(db).revision == 1
        assert r.public_offer(db) is None
        assert not r.stage(db, r.Candidate.model_validate(receipt()))[1]
        with pytest.raises(r.ReleaseError, match="immutable"):
            r.stage(db, r.Candidate.model_validate(receipt(notes="changed")))
        with pytest.raises(r.ReleaseError, match="conflict"):
            r.prepare_publish(db, 0, 4)
        r.publish(db, 1, 4, "owner", "repository")
        manifest = r.public_offer(db)
        expected = {k: v for k, v in receipt().items() if k not in {
            "signature_verified", "launch_verified", "source_commit", "run_id", "published_at",
        }}
        assert {k: v for k, v in manifest.items() if k != "published_at"} == expected
        assert r.channel(db).high_water == 4
        monkeypatch.setenv(r.PIN_ENV, "2" * 64)
        with pytest.raises(r.ReleaseError, match="unavailable"):
            r.public_offer(db)
        monkeypatch.setenv(r.PIN_ENV, PIN)
        r.withdraw(db, 2, 4, "owner")
        assert r.public_offer(db) is None and r.channel(db).high_water == 4
        with pytest.raises(r.ReleaseError, match="downgrade"):
            r.stage(db, r.Candidate.model_validate(receipt(3)))
        r.stage(db, r.Candidate.model_validate(receipt(5)))
        r.publish(db, 4, 5, "owner", "public")
        assert r.public_offer(db)["version_code"] == 5
        assert [a.result for a in db.scalars(select(r.MobileReleaseAudit).order_by(
            r.MobileReleaseAudit.id)).all()] == ["verified", "published", "withdrawn", "verified", "published"]


def test_ci_pin_and_superseding(configured, db_factory, monkeypatch):
    with db_factory() as db:
        with pytest.raises(r.ReleaseError, match="signer_mismatch"):
            r.stage(db, r.Candidate.model_validate(receipt(signer_sha256="2" * 64)))
        r.stage(db, r.Candidate.model_validate(receipt(4)))
        r.stage(db, r.Candidate.model_validate(receipt(5)))
        r.stage(db, r.Candidate.model_validate(receipt(6)))
        r.publish(db, 3, 5, "owner", "public")
        assert db.get(r.MobileRelease, 4).status == "superseded"
        r.publish(db, 4, 6, "owner", "public")
        assert db.get(r.MobileRelease, 5).status == "superseded"
        assert r.public_offer(db)["version_code"] == 6
        r.stage(db, r.Candidate.model_validate(receipt(7)))
        r.abandon(db, 6, 7, "owner")
        assert db.get(r.MobileRelease, 7).status == "withdrawn"
        assert r.public_offer(db)["version_code"] == 6


def test_exact_asset_verification_and_header_scope(configured, db_factory, monkeypatch):
    monkeypatch.setenv(r.GITHUB_TOKEN_ENV, "github_pat_" + "x" * 40)
    with db_factory() as db:
        row = r.stage(db, r.Candidate.model_validate(receipt()))[0]
        calls = []
        immutable = True
        source_commit = row.source_commit

        def fake(host, target, headers, limit, deadline, **kw):
            calls.append((host, target, dict(headers), limit, kw))
            if "/releases/tags/" in target:
                body = json.dumps({
                    "tag_name": "v0.3.4", "draft": False, "immutable": immutable,
                    "assets": [{"id": 42, "name": "GEN-OS.apk", "browser_download_url": row.url,
                                "size": len(APK), "state": "uploaded", "digest": "sha256:" + SHA}],
                }).encode()
                return "body", body, len(body)
            if "/commits/refs%2Ftags%2Fv0.3.4" in target:
                assert headers["Accept"] == "application/vnd.github.sha"
                return "body", source_commit.encode("ascii"), 40
            if "/releases/assets/" in target:
                return "redirect", r._redirect_url("https://release-assets.githubusercontent.com/a/b?secret=synthetic"), 0
            if host == "release-assets.githubusercontent.com":
                assert not headers
                return "body", SHA, len(APK)
            raise AssertionError(host)

        monkeypatch.setattr(r, "_read_http", fake)
        r.verify_asset(row, "repository")
        assert len(calls) == 4
        assert all("Authorization" in call[2] for call in calls[:3])
        assert calls[3][2] == {}
        assert all("Authorization" not in call[2] for call in calls if call[0] != "api.github.com")
        with pytest.raises(r.ReleaseError, match="asset_unavailable"):
            r._redirect_url("https://release-assets.githubusercontent.com.evil.test/a")
        source_commit = "b" * 40
        with pytest.raises(r.ReleaseError, match="source_mismatch"):
            r.verify_asset(row, "repository")
        immutable = False
        with pytest.raises(r.ReleaseError, match="asset_mutable"):
            r.verify_asset(row, "repository")
        monkeypatch.delenv(r.GITHUB_TOKEN_ENV)
        with pytest.raises(r.ReleaseError, match="repo_token_missing"):
            r.verify_asset(row, "repository")


def test_stream_hash_and_bound(monkeypatch):
    class Response:
        status = 200

        def __enter__(self):
            self.data = bytearray(APK)
            return self

        def __exit__(self, *_):
            return False

        def getheader(self, name, default=None):
            return str(len(APK)) if name == "Content-Length" else default

        def read1(self, amount):
            part = bytes(self.data[:amount])
            del self.data[:amount]
            return part

    class Connection:
        def __init__(self, host, timeout):
            assert host == "github.com"

        def set_debuglevel(self, level):
            assert level == 0

        def request(self, method, target, headers):
            assert method == "GET"

        def getresponse(self):
            return Response()

        def close(self):
            pass

    monkeypatch.setattr(r, "HTTPSConnection", Connection)
    assert r._read_http("github.com", "/x", {}, len(APK), r.monotonic() + 2, hash_body=True) == (
        "body", SHA, len(APK),
    )
    with pytest.raises(r.ReleaseError, match="asset_mismatch"):
        r._read_http("github.com", "/x", {}, len(APK) - 1, r.monotonic() + 2, hash_body=True)
