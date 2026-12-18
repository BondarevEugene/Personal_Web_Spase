"""Private canvas runtime: file, wait, same ticket and safe replay."""
import base64
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_builder_projects import csrf, db_ready, register  # noqa: F401

from automation.integration_catalog import PROVIDERS
from automation.process_pilot import pilot_template
from portal.db import session_factory
from portal.models import GrowthLead, utcnow
from server import app

PATH = "/automation/canvas/pilot"


def make_payload(**changes):
    return {
        "canvas": pilot_template().model_dump(), "contact": "known", "fail_once": False,
        "event": {"type": "document", "filename": "пример.txt", "text": "Нужна помощь",
                  "file_b64": base64.b64encode(b"first example").decode()},
        **changes,
    }


def launch(owner, headers, **changes):
    result = owner.post(PATH, headers=headers, json=make_payload(**changes))
    assert result.status_code == 200, result.text
    return f"{PATH}/{result.json()['id']}", result.json()


def test_catalog_structured_twenty_without_installation():
    assert len(PROVIDERS) == len({p.key for p in PROVIDERS}) == 20
    assert all(p.auth and p.python and p.components and all(c.fields for c in p.components) for p in PROVIDERS)


def test_saved_file_and_second_turn_safe_on_reload(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.setattr("socket.getaddrinfo", lambda *a, **k: pytest.fail("External network lookup"))
    owner = register("pilot_operator", "pilot-operator@test.invalid")
    other = register("pilot_other", "pilot-other@test.invalid")
    headers = csrf(owner)
    path, started = launch(owner, headers)
    ticket = started["ticket"]
    assert started["status"] == "waiting" and ticket["organization"] == "Студия Демо"
    assert ticket["attachment"] == "пример.txt"
    assert owner.get(path).json() == started
    assert TestClient(app).get(path).status_code == 401
    assert other.get(path).status_code == other.get(path + "/attachment").status_code == 404
    assert other.post(path, headers=csrf(other), json={"turn": 1, "action": "retry"}).status_code == 404
    attachment = owner.get(path + "/attachment")
    assert attachment.content == b"first example"
    assert attachment.headers["content-disposition"].startswith("attachment;")
    assert attachment.headers["x-content-type-options"] == "nosniff"
    reply = {"turn": 1, "action": "answer", "event": {"type": "message", "text": "После обеда"}}
    assert owner.post(path, json=reply).status_code == 403
    result = owner.post(path, headers=headers, json=reply).json()
    assert result["status"] == "completed" and result["ticket"]["id"] == ticket["id"]
    assert result["ticket"]["notes"] == [{"type": "message", "text": "После обеда"}]
    assert owner.post(path, headers=headers, json=reply).status_code == 409
    with session_factory()() as db:
        assert db.scalar(select(GrowthLead)) is None


def test_crm_decline_retry_and_timeout_keep_same_state(db_ready, monkeypatch):  # noqa: F811
    owner = register("pilot_retry", "pilot-retry@test.invalid")
    headers = csrf(owner)
    path, failed = launch(owner, headers, fail_once=True, contact="guest")
    assert failed["status"] == "failed" and failed["retry"] and failed["ticket"] is None
    assert failed["operator"] and owner.get(path + "/attachment").status_code == 404
    retry = {"turn": failed["turn"], "action": "retry"}
    result = owner.post(path, headers=headers, json=retry).json()
    assert result["status"] == "waiting" and result["ticket"]["organization"] == ""
    assert owner.post(path, headers=headers, json=retry).status_code == 409
    monkeypatch.setattr("portal.process_canvas_routes.utcnow", lambda: utcnow() + timedelta(hours=1))
    timeout = owner.post(path, headers=headers, json={"turn": result["turn"], "action": "check"}).json()
    assert timeout["status"] == "timed_out" and timeout["ticket"] == result["ticket"]
    assert timeout["trace"][-2]["node"] == "timeout"
    assert owner.delete(path, headers=headers).status_code == 200
    assert owner.get(path + "/attachment").status_code == 404


def test_pilot_pins_edited_graph_and_web_only(db_ready):  # noqa: F811
    owner = register("pilot_graph", "pilot-graph@test.invalid")
    hdr = csrf(owner)
    canvas = pilot_template().model_dump()
    confirm = next(b for b in canvas["blocks"] if b["id"] == "confirm")
    confirm["value"] = "Пользовательский ответ {{ticket}}"
    confirm["links"]["next"] = "return_file"
    canvas["blocks"].append({
        "id": "return_file", "kind": "send_file", "value": "attachment", "x": 2000, "y": 500,
        "links": {"next": "done"},
    })
    path, started = launch(owner, hdr, canvas=canvas)
    confirm["value"] = "Новая правка не меняет начатый процесс"
    result = owner.post(path, headers=hdr, json={
        "turn": started["turn"], "action": "answer", "event": {"type": "button", "text": "Утром"},
    }).json()
    assert result["messages"][-2]["text"].startswith("Пользовательский ответ")
    assert result["messages"][-1]["file"] is True
    assert result["ticket"]["notes"][0]["type"] == "button"
    canvas["blocks"][0]["value"] = "telegram"
    assert owner.post(PATH, headers=hdr, json=make_payload(canvas=canvas)).status_code == 422


def test_pilot_rejects_unsafe_file_and_large_requests(db_ready):  # noqa: F811
    owner = register("pilot_files", "pilot-files@test.invalid")
    hdr = csrf(owner)
    for name in ("../sample.txt", "test.html", "sample.pdf"):
        data = make_payload()
        data["event"]["filename"] = name
        assert owner.post(PATH, headers=hdr, json=data).status_code == 422
    assert owner.post(PATH, headers=hdr, content=b"x"*400_001).status_code == 413
    assert owner.get(PATH).json() == {"runs": []}
