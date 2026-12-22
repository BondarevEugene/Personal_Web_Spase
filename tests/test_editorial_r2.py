"""Private R2 media contract, with actual route flow and provider stubs only."""
from __future__ import annotations

import io
import json

import pytest
from botocore.exceptions import ClientError
from botocore.response import StreamingBody
from botocore.stub import Stubber
from fastapi.testclient import TestClient
from test_dynamic_editorial_entries import (
    EDIT,
    PUBLIC,
    SLUG,
    action,
    edit_fields,
    media_path,
    payload,
    png_bytes,
    public_image,
    upload_image,
)
from test_public_content_control_seo import (  # noqa: F401
    csrf,
    db_ready,
    operator_account,
    register,
)

from omni_site import editorial_media as images
from omni_site import editorial_storage as storage
from portal.db import session_factory
from portal.models import PublicArticleRevision
from server import app

TEST_ENDPOINT = "https://" + "a" * 32 + ".r2.cloudflarestorage.com"
TEST_BUCKET = "isolated-media-test"


def configure(monkeypatch):
    monkeypatch.setenv(storage.ENV["endpoint"], TEST_ENDPOINT)
    monkeypatch.setenv(storage.ENV["bucket"], TEST_BUCKET)
    monkeypatch.setenv(storage.ENV["access_key"], "test-only-access-" + "a" * 16)
    monkeypatch.setenv(storage.ENV["secret_key"], "test-only-secret-" + "b" * 32)
    monkeypatch.setenv(storage.ENV["region"], "auto")


@pytest.fixture(autouse=True)
def no_live_r2(monkeypatch):
    # The app's real environment may be configured on deployment; tests are isolated.
    for name in storage.ENV.values():
        monkeypatch.delenv(name, raising=False)


class FakeS3:
    """A minimal private bucket; no AWS/Cloudflare I/O."""
    def __init__(self):
        self.objects = {}
        self.calls = []
        self.fail_put = False
        self.fail_get = False

    def list_objects_v2(self, **kwargs):
        self.calls.append(("list", kwargs))
        assert kwargs["Bucket"] == TEST_BUCKET and kwargs["Prefix"] == storage.PREFIX
        assert kwargs["MaxKeys"] == 1000
        return {"Contents": [{"Key": key, "Size": len(value)}
                             for key, value in self.objects.items() if key.startswith(storage.PREFIX)]}

    def put_object(self, **kwargs):
        self.calls.append(("put", kwargs["Key"]))
        assert kwargs["Bucket"] == TEST_BUCKET
        assert kwargs["IfNoneMatch"] == "*" and kwargs["ContentType"] == "image/jpeg"
        assert kwargs["CacheControl"] == "private, no-store"
        assert kwargs["Key"] not in self.objects
        if self.fail_put:
            raise ClientError({"Error": {"Code": "AccessDenied", "Message": "secret-provider-error"}}, "PutObject")
        self.objects[kwargs["Key"]] = kwargs["Body"]
        return {"ETag": "test"}

    def get_object(self, **kwargs):
        self.calls.append(("get", kwargs["Key"]))
        assert kwargs["Bucket"] == TEST_BUCKET
        if self.fail_get or kwargs["Key"] not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey", "Message": "not public"}}, "GetObject")
        blob = self.objects[kwargs["Key"]]
        return {"ContentLength": len(blob), "Body": io.BytesIO(blob)}


def fake_configured(monkeypatch):
    configure(monkeypatch)
    fake = FakeS3()
    monkeypatch.setattr(storage, "_client", lambda config: fake)
    return fake


def snapshot():
    with session_factory()() as db:
        row = db.get(PublicArticleRevision, SLUG)
        return row.draft_sections, row.published_sections, row.published_at


def test_r2_ready_and_public_snapshot_storage(db_ready, monkeypatch):  # noqa: F811
    fake = fake_configured(monkeypatch)
    editor = operator_account(db_ready, monkeypatch)
    public = TestClient(app)
    assert editor.get("/support/content").status_code == 200
    assert fake.calls == []  # no provider request at page load
    check = editor.post("/support/content/media/check", data={"csrf_token": csrf(editor, "/support/content")})
    assert check.status_code == 200
    assert "доступ на чтение подтверждён" in check.text
    assert "0 объектов" in check.text
    assert fake.calls[0][0] == "list"
    assert editor.post("/support/content/entries", data=payload(editor), follow_redirects=False).status_code == 303
    assert upload_image(editor, png_bytes("#224466")).status_code == 303
    raw, _, _ = snapshot()
    item = json.loads(raw)["media"]["0"]
    assert item["storage"] == "r2" and "data" not in item
    assert item["key"] == f"editorial/v1/{SLUG}/{item['sha256']}.jpg"
    assert len(fake.objects) == 1
    assert any(call[0] == "put" for call in fake.calls) and any(call[0] == "get" for call in fake.calls)
    old = media_path(editor)
    assert editor.get(old).status_code == 200
    assert public.get(public_image(old)).status_code == 404
    outsider = register("r2outside")
    before = len(fake.calls)
    assert outsider.get(old).status_code == 403
    assert public.get(public_image(old)).status_code == 404
    assert len(fake.calls) == before  # forbidden clients never reach provider
    assert action(editor, "publish").status_code == 303
    old_blob = public.get(public_image(old)).content
    assert old_blob.startswith(b"\xff\xd8")
    assert upload_image(editor, png_bytes("#335577")).status_code == 303
    new = media_path(editor)
    assert new != old
    assert public.get(public_image(new)).status_code == 404
    assert public.get(public_image(old)).content == old_blob
    assert action(editor, "archive").status_code == 303
    assert public.get(public_image(old)).status_code == 404
    assert len(fake.objects) == 2  # no automatic deletion
    assert action(editor, "publish").status_code == 303
    assert public.get(public_image(new)).status_code == 200
    assert public.get(PUBLIC).status_code == 200
    # Object bytes altered externally: verified proxy never returns bad data.
    current = json.loads(snapshot()[1])["media"]["0"]
    fake.objects[current["key"]] = b"tampered"
    assert public.get(public_image(new)).status_code == 503


def test_partial_and_unavailable_provider_fail_closed(db_ready, monkeypatch):  # noqa: F811
    editor = operator_account(db_ready, monkeypatch)
    assert editor.post("/support/content/entries", data=payload(editor), follow_redirects=False).status_code == 303
    original = snapshot()
    monkeypatch.setenv(storage.ENV["endpoint"], TEST_ENDPOINT)
    response = upload_image(editor, png_bytes("#224466"))
    assert response.status_code == 503
    assert snapshot() == original
    fake = fake_configured(monkeypatch)
    fake.fail_put = True
    response = upload_image(editor, png_bytes("#224466"))
    assert response.status_code == 503
    assert "secret-provider-error" not in response.text
    assert snapshot() == original
    fake.fail_put = False
    monkeypatch.setattr(storage, "MAX_PREFIX_BYTES", 1)
    assert upload_image(editor, png_bytes("#224466")).status_code == 503
    assert snapshot() == original
    assert not fake.objects


def test_migration_preserves_both_snapshots_and_archive(db_ready, monkeypatch):  # noqa: F811
    editor = operator_account(db_ready, monkeypatch)
    guest = TestClient(app)
    assert editor.post("/support/content/entries", data=payload(editor), follow_redirects=False).status_code == 303
    assert upload_image(editor, png_bytes("#224466")).status_code == 303
    old = media_path(editor)
    assert action(editor, "publish").status_code == 303
    original_blob = guest.get(public_image(old)).content
    assert upload_image(editor, png_bytes("#558844")).status_code == 303
    new = media_path(editor)
    before = snapshot()
    assert "data" in json.loads(before[0])["media"]["0"]
    assert guest.get(public_image(new)).status_code == 404
    fake = fake_configured(monkeypatch)
    # No confirmation: no writes and no DB changes.
    res = editor.post(EDIT + "/media/migrate", data=edit_fields(editor))
    assert res.status_code == 422 and snapshot() == before and not fake.objects
    fake.fail_put = True
    res = editor.post(EDIT + "/media/migrate", data={**edit_fields(editor), "confirm": "yes"})
    assert res.status_code == 503 and snapshot() == before
    fake.fail_put = False
    assert editor.post(EDIT + "/media/migrate", data={**edit_fields(editor), "confirm": "yes"},
                       follow_redirects=False).status_code == 303
    after = snapshot()
    assert after[2] == before[2]
    assert "data" not in json.loads(after[0])["media"]["0"]
    assert "data" not in json.loads(after[1])["media"]["0"]
    assert new == media_path(editor)
    assert guest.get(public_image(old)).content == original_blob
    assert guest.get(public_image(new)).status_code == 404
    assert len(fake.objects) == 2

    assert action(editor, "archive").status_code == 303
    assert guest.get(public_image(old)).status_code == 404
    assert guest.get(PUBLIC).status_code == 404
    assert editor.get(new).status_code == 200


def test_provider_configuration_filters_endpoint_and_real_sdk_shape(monkeypatch):
    configure(monkeypatch)
    config = storage._config()
    assert config.endpoint == TEST_ENDPOINT
    assert "test-only" not in repr(config)
    client = storage._client(config)
    try:
        assert client.meta.endpoint_url == TEST_ENDPOINT
        assert client.meta.config.signature_version == "s3v4"
        assert client.meta.config.s3["addressing_style"] == "path"
        with Stubber(client) as stub:
            stub.add_response("list_objects_v2", {"IsTruncated": False, "KeyCount": 0},
                              {"Bucket": TEST_BUCKET, "Prefix": storage.PREFIX, "MaxKeys": 1000})
            assert storage.status(check=True)["state"] == "verified"
            item = images.normalise(png_bytes("#123456"), "image/png", "Тестовая схема")
            digest = item["sha256"]
            key = f"{storage.PREFIX}{SLUG}/{digest}.jpg"
            blob = images.read_blob(item, digest)
            stub.add_response("list_objects_v2", {"IsTruncated": False, "KeyCount": 0},
                              {"Bucket": TEST_BUCKET, "Prefix": storage.PREFIX, "MaxKeys": 1000})
            stub.add_response("put_object", {}, {
                "Bucket": TEST_BUCKET, "Key": key, "Body": blob, "ContentType": "image/jpeg",
                "CacheControl": "private, no-store", "Metadata": {"sha256": digest}, "IfNoneMatch": "*",
            })
            stub.add_response("get_object", {"ContentLength": len(blob),
                              "Body": StreamingBody(io.BytesIO(blob), len(blob))},
                              {"Bucket": TEST_BUCKET, "Key": key})
            reference = storage.persist(SLUG, item)
            assert reference["storage"] == "r2" and reference["key"] == key and "data" not in reference
            stub.assert_no_pending_responses()
    finally:
        storage._client.cache_clear()
    monkeypatch.setenv(storage.ENV["endpoint"], "https://example.com/")
    assert storage.status()["state"] == "unavailable"
    with pytest.raises(storage.StorageUnavailable):
        storage.persist(SLUG, images.normalise(png_bytes("#777777"), "image/png", "Тестовая схема"))



def test_archived_inline_migration_and_entry_quota(db_ready, monkeypatch):  # noqa: F811
    editor = operator_account(db_ready, monkeypatch)
    assert editor.post("/support/content/entries", data=payload(editor), follow_redirects=False).status_code == 303
    assert upload_image(editor, png_bytes("#224466")).status_code == 303
    old = media_path(editor)
    assert action(editor, "publish").status_code == 303
    assert action(editor, "archive").status_code == 303
    before = snapshot()
    fake = fake_configured(monkeypatch)
    assert editor.post(EDIT + "/media/migrate", data={**edit_fields(editor), "confirm": "yes"},
                       follow_redirects=False).status_code == 303
    after = snapshot()
    assert after[2] == before[2] and json.loads(after[0])["archived"] is True
    assert TestClient(app).get(public_image(old)).status_code == 404
    assert editor.get(old).status_code == 200
    assert len(fake.objects) == 1
    monkeypatch.setattr(storage, "MAX_ENTRY_OBJECTS", 1)
    assert upload_image(editor, png_bytes("#443322")).status_code == 503
    assert snapshot() == after
    assert len(fake.objects) == 1
