import socket

import httpx
import pytest
from pydantic import ValidationError

from scripts.studio_intake_pilot import SYNTHETIC, simulate_pilot


@pytest.fixture(autouse=True)
def forbid_network(monkeypatch):
    def denied(*_args, **_kwargs):
        pytest.fail("The constructor pilot must not initiate external connections")

    monkeypatch.setattr(socket, "getaddrinfo", denied)
    monkeypatch.setattr(httpx.Client, "stream", denied)


def test_synthetic_intake_runs_both_engines_but_only_previews_writes():
    result = simulate_pilot(inputs=SYNTHETIC, choices={"welcome": 0, "consent": 0})
    assert result["dialog"]["steps"] == 7
    assert result["crm"]["status"] == "validated_not_saved"
    assert result["crm"]["payload"]["consent"] is True
    assert result["sheets"]["status"] == "dry_run"
    assert result["sheets"]["workflow_status"] == "completed"
    assert result["sheets"]["rows"] == [[SYNTHETIC[k] for k in ("name", "contact", "topic", "brief")]]
    assert result["external_writes"] is False


@pytest.mark.parametrize(("choices", "inputs", "status", "last"), [
    ({}, {}, "awaiting_choice", "welcome"),
    ({"welcome": 1}, {}, "completed", "cancel"),
    ({"welcome": 0}, {}, "awaiting_input", "name"),
    ({"welcome": 0}, {"name": "  "}, "invalid_input", "name"),
    ({"welcome": 0}, SYNTHETIC, "awaiting_choice", "consent"),
    ({"welcome": 0, "consent": 1}, SYNTHETIC, "completed", "cancel"),
])
def test_no_preview_before_confirmation_or_after_cancel(choices, inputs, status, last):
    result = simulate_pilot(inputs=inputs, choices=choices)
    assert result["dialog"]["status"] == status
    assert result["dialog"]["trace"][-1]["id"] == last
    assert result["crm"] is None
    assert result["sheets"] is None


def test_crm_schema_can_reject_dialog_input_even_after_confirmation():
    with pytest.raises(ValidationError, match="contact"):
        simulate_pilot(
            inputs={**SYNTHETIC, "contact": "x"}, choices={"welcome": 0, "consent": 0},
        )


def test_editor_import_and_simulate_endpoints_accept_pilot():
    import json

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.simple_builder import router
    from scripts.studio_intake_pilot import EXAMPLE

    app = FastAPI()
    app.include_router(router)
    scenario = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    with TestClient(app) as client:
        root = "/api/v1/builder/simple"
        validated = client.post(f"{root}/validate", json=scenario)
        assert validated.status_code == 200
        assert validated.json()["ok"] is True
        replay = client.post(f"{root}/simulate", json={
            "scenario": scenario, "inputs": SYNTHETIC,
            "choices": {"welcome": 0, "consent": 0},
        })
        assert replay.status_code == 200
        assert replay.json()["trace"][-1]["id"] == "preview"
