"""Single optional control-plane write, not a deployment or generic API proxy."""

from automation.railway_inspection import RailwayInspectError, _query

UPSERT_LOG_LEVEL = """mutation OmnifactoryLogLevel($input: VariableUpsertInput!) {
  variableUpsert(input: $input)
}"""


def stage_log_level(token: str, target: dict[str, str], level: str) -> None:
    """Set one non-secret variable without triggering a deployment.

    Reference: https://docs.railway.com/integrations/api/manage-variables
    The caller reserves the operation before contacting Railway and never retries it.
    """
    if level not in {"INFO", "WARNING", "ERROR"}:
        raise ValueError("Unsupported log level")
    data = _query(token, UPSERT_LOG_LEVEL, {"input": {
        "projectId": target["project_id"], "environmentId": target["environment_id"],
        "serviceId": target["service_id"], "name": "LOG_LEVEL", "value": level, "skipDeploys": True,
    }})
    if data.get("variableUpsert") is not True:
        raise RailwayInspectError("Railway did not confirm the change")
