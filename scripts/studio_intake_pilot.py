"""Run the constructor intake pilot offline. Never persist or send a lead."""
from __future__ import annotations

import json
from pathlib import Path

from api.simple_builder import Scenario, SimulationRequest, simulate_scenario
from automation.engine import WorkflowDefinition, execute, substitute
from omni_site.telegram_leads import StudioLead

EXAMPLE = Path(__file__).resolve().parents[1] / "omni_site/static/examples/studio-intake-pilot.json"
SYNTHETIC = {
    "name": "Анна Демо",
    "contact": "demo@example.invalid",
    "topic": "Сайт",
    "brief": "Нужен сайт для студии с формой заявки.",
}


def simulate_pilot(*, inputs: dict[str, str], choices: dict[str, int]) -> dict:
    dialog = simulate_scenario(SimulationRequest(
        scenario=Scenario.model_validate_json(EXAMPLE.read_text(encoding="utf-8")),
        inputs=inputs,
        choices=choices,
    ))
    result = {"dialog": dialog, "crm": None, "sheets": None, "external_writes": False}
    if dialog["status"] != "completed" or dialog["trace"][-1]["id"] != "preview":
        return result

    values = dialog["variables"]
    lead = StudioLead(
        name=values["name"].strip(),
        contact=values["contact"].strip(),
        topic=values["topic"].strip(),
        message=values["message"].strip(),
        consent=True,
        utm_source="telegram",
        utm_medium="bot",
        utm_campaign="builder_pilot",
    )
    result["crm"] = {"status": "validated_not_saved", "payload": lead.model_dump()}

    sheet_configuration = {
        "action": "append",
        "spreadsheet_id": "SYNTHETIC_SHEET_NOT_CONFIGURED",
        "range": "Pilot!A:D",
        "rows": [["{{name}}", "{{contact}}", "{{topic}}", "{{message}}"]],
    }
    workflow = WorkflowDefinition.model_validate({
        "name": "Пилот · таблица заявок",
        "start": "append",
        "nodes": [
            {"id": "append", "kind": "google_sheets", "next": "end",
             "config": sheet_configuration},
            {"id": "end", "kind": "end"},
        ],
    })
    sheet_run = execute(workflow, lead.model_dump(), live=False)
    result["sheets"] = {
        "status": sheet_run.trace[0]["outcome"],
        "workflow_status": sheet_run.status,
        "range": sheet_configuration["range"],
        "rows": substitute(sheet_configuration["rows"], lead.model_dump()),
    }
    return result


def main() -> None:
    result = simulate_pilot(inputs=SYNTHETIC, choices={"welcome": 0, "consent": 0})
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["crm"]["status"] != "validated_not_saved" or result["sheets"]["status"] != "dry_run":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
