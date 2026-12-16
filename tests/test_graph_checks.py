"""Offline workflow checks are owner-scoped and revision-pinned."""

import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from test_builder_projects import BASE, csrf, db_ready, register  # noqa: F401

from api.simple_builder import Scenario
from portal.db import session_factory
from portal.graph_checks import parse_check, run_check
from portal.models import BuilderProjectCheck, CloudDeployment, CloudProvisionJob
from server import app

SCRIPT = {
    "name": "Synthetic Studio intake", "start": "consent",
    "nodes": [
        {"id": "consent", "kind": "choice", "text": "Согласны?",
         "options": [{"label": "Да", "target": "name"}, {"label": "Нет", "target": "stop"}]},
        {"id": "name", "kind": "input", "text": "Как вас зовут?", "variable": "person", "next": "done"},
        {"id": "done", "kind": "end", "text": "Принято, {{person}}"},
        {"id": "stop", "kind": "end", "text": "Без заявки"},
    ],
}


def test_synthetic_contracts_cover_choice_text_and_missing_steps():
    scenario = Scenario.model_validate(SCRIPT)
    good = parse_check("completed", "consent, name, done", "consent=1", "name=Тестовый клиент", "Принято")
    assert run_check(good, scenario)["passed"]
    refusal = parse_check("completed", "consent stop", "consent=2", "", "Без заявки")
    assert run_check(refusal, scenario)["passed"]
    waiting = parse_check("awaiting_input", "consent name", "consent=1", "", "")
    assert run_check(waiting, scenario)["passed"]
    wrong = parse_check("completed", "consent name done", "consent=2", "name=Тестовый клиент", "")
    result = run_check(wrong, scenario)
    assert not result["passed"]
    assert result["step"] == (2, "name", "stop") and result["unused"] == ["name"]
    wrong_text = parse_check("completed", "consent stop", "consent=2", "", "Не было")
    assert not run_check(wrong_text, scenario)["passed"]
    with pytest.raises(ValueError):
        parse_check("completed", "consent stop", "consent=0", "", "")


def test_saved_checks_show_failed_step_and_export_selected_passing_version(db_ready):  # noqa: F811
    user = register("checks_owner", "checks-owner@builder.test")
    other = register("checks_other", "checks-other@builder.test")
    data = user.post(BASE, headers=csrf(user), json={"scenario": SCRIPT}).json()
    pid, rev = data["id"], data["revision"]
    page = f"/account/graph-project/{pid}/checks"
    versions = f"/account/graph-project/{pid}/versions"
    raw = f"{BASE}/{pid}"
    assert f'href="{page}"' in user.get(f"/account/graph-project/{pid}").text
    assert TestClient(app).get(page).status_code == 401
    assert other.get(page).status_code == 404
    assert user.get(page).headers["cache-control"] == "no-store"

    def post(path, data):
        assert user.get(page).status_code == 200
        return user.post(path, data={
            "csrf_token": user.cookies["omni_portal_csrf"], **data,
        }, follow_redirects=False)

    payload = {"name": "Успешная заявка", "expected": "completed", "path": "consent name done",
               "choices": "consent=1", "inputs": "name=Demo", "last_text": "Принято"}
    assert user.post(page, data=payload).status_code == 403
    assert post(page + "/run", {"revision": rev, "action": "export"}).status_code == 422
    assert post(versions, {"expected": rev, "label": "Зелёная версия"}).status_code == 303
    assert post(page, payload).status_code == 303
    good = post(page + "/run", {"revision": rev, "action": "run"})
    assert good.status_code == 200 and "Пройдено · Успешная заявка" in good.text

    changed_nodes = [
        {**SCRIPT["nodes"][0], "options": [{"label": "Нет", "target": "stop"}, {"label": "Да", "target": "name"}]},
        *SCRIPT["nodes"][1:],
    ]
    changed = user.put(raw, headers={**csrf(user), "If-Match": rev},
                       json={"scenario": {**SCRIPT, "nodes": changed_nodes}}).json()
    rev2 = changed["revision"]
    assert post(page + "/run", {"revision": rev, "action": "run"}).status_code == 409
    bad = post(page + "/run", {"revision": rev2, "action": "export"})
    assert bad.status_code == 422 and "Не пройдено · Успешная заявка" in bad.text
    assert "Шаг 2" in bad.text and 'filename=' not in bad.headers.get("content-disposition", "")

    zipped = post(page + "/run", {"revision": rev, "version": 1, "action": "export"})
    assert zipped.status_code == 200 and zipped.headers["X-Omni-Scenario-Checks"] == "1"
    assert zipped.headers["X-Omni-Project-Revision"] == rev
    with zipfile.ZipFile(io.BytesIO(zipped.content)) as bundle:
        assert json.loads(bundle.read("scenario.json"))["nodes"][0]["options"][0]["target"] == "name"
    with session_factory()() as db:
        check = db.scalars(select(BuilderProjectCheck)).one()
        cid, timestamp = check.id, check.updated_at.isoformat()
        assert db.scalar(select(func.count()).select_from(CloudDeployment)) == 0
        assert db.scalar(select(func.count()).select_from(CloudProvisionJob)) == 0
    assert post(page, {**payload, "check_id": cid, "expected_update": "old"}).status_code == 409
    assert post(page + f"/{cid}/remove", {"expected_update": timestamp}).status_code == 422
    assert user.delete(raw, headers=csrf(user)).status_code == 204
    with session_factory()() as db:
        assert db.scalar(select(func.count()).select_from(BuilderProjectCheck)) == 0
