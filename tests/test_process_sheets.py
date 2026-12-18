"""The pilot reaches the external adapter only by explicit owner confirmation."""
import json

import httpx
import pytest
from test_builder_projects import csrf, db_ready, register  # noqa: F401

from automation.process_pilot import pilot_template
from automation.process_sheets import (
    HEADERS,
    SheetsExportError,
    Target,
    configured_target,
    export_row,
)
from portal.db import session_factory
from portal.models import Customer

PATH = "/automation/canvas/pilot"
TARGET = Target("Abcd012345678901234567890", "pilot@project.iam.gserviceaccount.com", "private")


def test_provider_uses_fixed_host_raw_put_and_retries_same_row(monkeypatch):
    monkeypatch.setattr("automation.process_sheets._access_token", lambda target: "fake")
    stored = []
    calls = []

    def google(request):
        assert request.url.host == "sheets.googleapis.com"
        assert request.headers["authorization"] == "Bearer fake"
        calls.append((request.method, request.url.path))
        if request.url.path.endswith("A1:D1"):
            return httpx.Response(200, json={"values": [HEADERS]})
        assert request.url.path.endswith("OmniPilot!A2:D2")
        if request.method == "PUT":
            assert request.url.params["valueInputOption"] == "RAW"
            stored.extend(json.loads(request.content)["values"])
            return httpx.Response(200, json={"updatedRows": 1, "updatedColumns": 4})
        return httpx.Response(200, json={"values": stored})

    transport = httpx.MockTransport(google)
    row = ["PILOT-test", "TEST", "support", "2026-12-18T04:21:00Z"]
    assert export_row(TARGET, 2, row, transport=transport) == "OmniPilot!A2:D2"
    assert export_row(TARGET, 2, row, transport=transport) == "OmniPilot!A2:D2"
    assert [method for method, _ in calls].count("PUT") == 1
    with pytest.raises(SheetsExportError, match="Строка занята"):
        export_row(TARGET, 2, ["different", *row[1:]], transport=transport)


def test_write_confirmed_on_retry_when_first_response_is_lost(monkeypatch):
    monkeypatch.setattr("automation.process_sheets._access_token", lambda target: "fake")
    cells = ["PILOT-test", "TEST", "support", "2026-12-18T04:21:00Z"]
    values = []
    writes = 0

    def google(request):
        nonlocal writes
        if request.url.path.endswith("A1:D1"):
            return httpx.Response(200, json={"values": [HEADERS]})
        if request.method == "PUT":
            writes += 1
            values.extend(json.loads(request.content)["values"])
            raise httpx.ReadTimeout("lost response", request=request)
        return httpx.Response(200, json={"values": values})

    transport = httpx.MockTransport(google)
    with pytest.raises(SheetsExportError, match="Не удалось подтвердить"):
        export_row(TARGET, 2, cells, transport=transport)
    assert export_row(TARGET, 2, cells, transport=transport) == "OmniPilot!A2:D2"
    assert writes == 1


def test_destination_bound_to_owner_and_fixed_token_endpoint(monkeypatch):
    monkeypatch.setenv("OMNI_PROCESS_SHEETS_OWNER_ID", "customer")
    monkeypatch.setenv("OMNI_PROCESS_SHEETS_SPREADSHEET_ID", TARGET.spreadsheet)
    monkeypatch.setenv("OMNI_PROCESS_SHEETS_SERVICE_ACCOUNT_JSON", json.dumps({
        "type": "service_account", "client_email": TARGET.service_email,
        "private_key": "-----BEGIN PRIVATE KEY----- mock", "token_uri": "https://untrusted.example",
    }))
    assert configured_target("other") is None
    assert configured_target("customer").spreadsheet == TARGET.spreadsheet
    assert "untrusted" not in repr(configured_target("customer"))
    assert "PRIVATE KEY" not in repr(configured_target("customer"))


def test_owner_export_is_manual_private_and_retries_reserved_row(db_ready, monkeypatch):  # noqa: F811
    owner = register("sheets_owner", "sheets-owner@test.invalid")
    other = register("sheets_other", "sheets-other@test.invalid")
    headers = csrf(owner)
    with session_factory()() as db:
        owner_id = db.query(Customer).filter_by(username="sheets_owner").one().id

    target = [None]
    calls = []

    def mock_export(info, position, cells):
        calls.append((info, position, cells))
        if len(calls) == 1:
            raise SheetsExportError("Тестовый сбой транспорта")
        return f"OmniPilot!A{position}:D{position}"

    monkeypatch.setattr("portal.process_canvas_routes.configured_target",
                        lambda uid: target[0] if uid == owner_id else None)
    monkeypatch.setattr("portal.process_canvas_routes.export_row", mock_export)
    started = owner.post(PATH, headers=headers, json={
        "canvas": pilot_template(sheets=True).model_dump(),
        "contact": "known", "event": {"type": "message", "text": "НЕ ПЕРЕДАВАТЬ"},
    })
    assert started.status_code == 200, started.text
    path = f"{PATH}/{started.json()['id']}"
    advanced = owner.post(path, headers=headers, json={
        "turn": started.json()["turn"], "action": "answer", "event": {"type": "message", "text": "СЕКРЕТ"},
    }).json()
    assert advanced["status"] == "export_ready"
    assert not calls
    endpoint = path + "/sheets"
    request = {"turn": advanced["turn"], "confirm": True}
    assert owner.post(endpoint, headers=headers, json=request).status_code == 409
    target[0] = TARGET
    assert other.post(endpoint, headers=csrf(other), json=request).status_code == 404
    assert owner.post(endpoint, headers=headers, json={**request, "confirm": False}).status_code == 422
    assert owner.post(endpoint, json=request).status_code == 403
    assert not calls
    failed = owner.post(endpoint, headers=headers, json=request).json()
    assert failed["status"] == "export_failed" and "Тестовый сбой" in str(failed["trace"])
    assert failed["operator"]
    target[0] = Target("Other012345678901234567890", TARGET.service_email, TARGET.key)
    request["turn"] = failed["turn"]
    assert owner.post(endpoint, headers=headers, json=request).status_code == 409
    target[0] = TARGET
    completed = owner.post(endpoint, headers=headers, json=request).json()
    assert completed["status"] == "completed" and completed["export_address"] == "OmniPilot!A2:D2"
    assert owner.post(endpoint, headers=headers, json=request).json() == completed
    assert calls[0] == calls[1] and len(calls) == 2
    assert calls[0][2][:3] == [advanced["ticket"]["id"], "TEST", "support"]
    assert "НЕ ПЕРЕДАВАТЬ" not in str(calls) and "СЕКРЕТ" not in str(calls)
