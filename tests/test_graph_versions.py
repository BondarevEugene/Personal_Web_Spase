"""Owner-only immutable graph snapshots, version-pinned export and local restore."""

import io
import json
import zipfile

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from test_builder_projects import BASE, SCENARIO, csrf, db_ready, register  # noqa: F401

from portal.db import session_factory
from portal.models import BuilderProjectVersion, CloudDeployment, CloudProvisionJob
from server import app


def token(client, page):
    assert client.get(page).status_code == 200
    return client.cookies["omni_portal_csrf"]


def test_version_history_pins_graph_zip_and_restores_without_cloud_actions(db_ready):  # noqa: F811
    owner = register("versions_owner", "versions-owner@builder.test")
    stranger = register("versions_other", "versions-other@builder.test")
    original = {"scenario": SCENARIO, "positions": {"hello": {"x": 10, "y": 20}}}
    created = owner.post(BASE, headers=csrf(owner), json=original)
    assert created.status_code == 201
    pid, rev = created.json()["id"], created.json()["revision"]
    saved = f"{BASE}/{pid}"
    history = f"/account/graph-project/{pid}/versions"
    assert f'href="{history}"' in owner.get(f"/account/graph-project/{pid}").text
    assert TestClient(app).get(history).status_code == 401
    assert stranger.get(history).status_code == 404
    assert stranger.get(history + "/1/export").status_code == 404
    assert owner.get(history).headers["cache-control"] == "no-store"

    def post(path, expected, **payload):
        return owner.post(path, data={
            "expected": expected, "csrf_token": token(owner, history), **payload,
        }, follow_redirects=False)

    assert owner.post(history, data={"expected": rev, "label": "No CSRF"}).status_code == 403
    assert post(history, "0" * 64, label="Stale").status_code == 409
    assert post(history, rev, label="Первая версия").headers["location"] == history + "?version=1&result=saved"
    assert post(history, rev, label="Дубликат").headers["location"] == history + "?version=1&result=saved"

    edited = {
        "scenario": {
            **SCENARIO, "name": "Changed bot",
            "nodes": [{**SCENARIO["nodes"][0], "text": "Сценарий обновлён"}, SCENARIO["nodes"][1]],
        },
        "positions": {"hello": {"x": 70, "y": 110}},
        "groups": [{"id": "group2", "title": "Edited layout", "node_ids": ["done"]}],
    }
    updated = owner.put(saved, headers={**csrf(owner), "If-Match": rev}, json=edited)
    assert updated.status_code == 200
    rev2 = updated.json()["revision"]
    view = owner.get(history + "?version=1").text
    assert "Изменённые блоки: hello" in view and "Позиции или группы: изменились" in view

    archive = owner.get(history + "/1/export")
    assert archive.status_code == 200 and archive.headers["x-omni-project-revision"] == rev
    with zipfile.ZipFile(io.BytesIO(archive.content)) as file:
        assert json.loads(file.read("scenario.json"))["name"] == SCENARIO["name"]
        assert file.read(".env.example").decode().strip() == "BOT_TOKEN=YOUR_BOTFATHER_TOKEN"

    assert post(history + "/1/restore", rev2).status_code == 422
    assert post(history + "/1/restore", rev, confirm="yes").status_code == 409
    assert post(history + "/1/restore", rev2, confirm="yes").status_code == 303
    current = owner.get(saved).json()
    assert current["revision"] == rev and current["positions"] == original["positions"]
    restored_later = post(history + "/2/restore", rev, confirm="yes")
    assert restored_later.status_code == 303 and owner.get(saved).json()["groups"] == edited["groups"]

    with session_factory()() as db:
        assert db.scalar(select(func.count()).select_from(BuilderProjectVersion)) == 2
        assert db.scalar(select(func.count()).select_from(CloudDeployment)) == 0
        assert db.scalar(select(func.count()).select_from(CloudProvisionJob)) == 0

    assert owner.delete(saved, headers=csrf(owner)).status_code == 204
    assert owner.get(history).status_code == 404
    with session_factory()() as db:
        assert db.scalar(select(func.count()).select_from(BuilderProjectVersion)) == 0


def test_unfinished_graph_can_be_snapshotted_but_not_exported(db_ready):  # noqa: F811
    owner = register("version_open", "version-open@builder.test")
    unfinished = {**SCENARIO, "nodes": [{"id": "hello", "kind": "message", "text": "Нет окончания"}]}
    fresh = owner.post(BASE, headers=csrf(owner), json={"scenario": unfinished}).json()
    page = f"/account/graph-project/{fresh['id']}/versions"
    assert owner.post(page, data={
        "expected": fresh["revision"], "csrf_token": token(owner, page), "label": "Черновик",
    }, follow_redirects=False).status_code == 303
    assert "не готова к экспорту" in owner.get(page).text
    assert owner.get(page + "/1/export").status_code == 422
