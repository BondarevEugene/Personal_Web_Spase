"""Fixed RailQL provider contract, missing-data semantics and owner-only page."""
import io
from datetime import UTC, date, datetime
from decimal import Decimal

from fastapi import HTTPException
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select
from test_creative_content_studio import csrf, db_ready, operator  # noqa: F401

from portal import reporting_railway as rail
from portal import reporting_railway_routes as routes
from portal.db import session_factory
from portal.models import Customer
from portal.reporting_schema import Period
from server import app

PERIOD = Period(date(2026, 1, 1), date(2026, 1, 1), datetime(2026, 1, 2, tzinfo=UTC))


def source(values, unit, warnings=(), labels=()):
    return {"railqlQuery": {"unit": unit, "timestamps": [1767225600 + i*3600 for i in range(len(values))],
                            "stepSeconds": 3600, "warnings": list(warnings),
                            "series": [{"values": values, "labels": list(labels)}]}}


def test_provider_fixture_no_zero_invention_and_cost():
    zero = rail.parse_series(source([0], "{requests}"), "{requests}", 0)
    assert zero.single == 0 and not zero.partial
    none = rail.parse_series(source([None], "{requests}"), "{requests}", 0)
    assert none.single is None and none.partial
    partial = rail.parse_series(source([5], "{logs}", [{"code": "W_RANGE_CLAMPED"}]), "{logs}", 0)
    assert partial.partial and partial.single == 5
    metrics = {name: rail.Metric() for name in rail.specs(rail.TARGETS["omni"][-1])}
    def m(v):
        return rail.Metric((Decimal(v),), (1767225600,), False, "Измерено")
    metrics.update(requests=m(100), errors=m(5), cpu=m(2592000),
                   ram=m(2592000 * 2**30), egress=m(2**30), latency=m(1200))
    tables = rail.report(PERIOD, "omni", metrics, [("2026-01-01T10:00:00Z", "FAILED")], "Ограничено")
    assert tables[1].rows[4][1] == Decimal("5.00")
    assert tables[2].rows[-1][3] == Decimal("30.0500")
    assert any("доля ошибок" in row[0] for row in tables[0].rows)
    metrics["ram"] = rail.Metric()
    assert rail.report(PERIOD, "omni", metrics, [], "")[2].rows[-1][3] is None


def test_queries_fixed_and_provider_result_validation(monkeypatch):
    calls = []
    def query(token, operation, vars):
        assert token == "test-token"
        assert operation == rail.QUERY
        assert vars["environmentId"] == rail.WEB[1]
        assert vars["startDate"].endswith("Z")
        calls.append(vars["query"])
        return source([11], "{requests}")
    monkeypatch.setattr(rail, "_query", query)
    expr = rail.specs(rail.TARGETS["omni"][-1])["requests"][0]
    assert rail.query_metric("test-token", rail.WEB[1], expr, PERIOD, "{requests}").single == 11
    assert rail.query_metric("test-token", rail.WEB[1], expr, PERIOD, "ms").single is None
    assert len(calls) == 2


def test_railway_report_routes_and_export(db_ready, monkeypatch):  # noqa: F811
    guest = TestClient(app)
    assert guest.get(routes.PATH, follow_redirects=False).status_code == 303
    client = operator(monkeypatch)
    assert client.get(routes.PATH).status_code == 403
    with session_factory()() as db:
        uid = db.scalar(select(Customer.id).where(Customer.username == "creativeowner"))
    monkeypatch.setenv("OMNI_NEXUS_OWNER_ID", uid)
    page = client.get(routes.PATH)
    assert page.status_code == 200 and "Эксплуатация и затраты" in page.text
    assert "private, no-store" == page.headers["cache-control"]
    def data(mode="preview"):
        return {"service": "omni", "days": 1, "format": mode, "csrf_token": csrf(client, routes.PATH)}
    def no_connection(*_):
        raise HTTPException(409)
    monkeypatch.setattr(routes, "authorized_connection", no_connection)
    assert "обновите Railway OAuth" in client.post(routes.PATH, data=data()).text
    monkeypatch.setattr(routes, "authorized_connection", lambda *_: "test-token")
    def fake_fetch(token, key, period):
        assert token == "test-token" and key == "omni"
        metrics = {name: rail.Metric() for name in rail.specs(rail.TARGETS[key][-1])}
        metrics["requests"] = rail.Metric((Decimal(100),), (1767225600,), False, "Измерено")
        metrics["errors"] = rail.Metric((Decimal(5),), (1767225600,), False, "Измерено")
        return metrics, [], "История недоступна"
    monkeypatch.setattr(routes, "fetch", fake_fetch)
    res = client.post(routes.PATH, data=data())
    assert res.status_code == 200 and "Высокая доля ошибок 5xx" in res.text
    assert "test-token" not in res.text and "Неполные данные затрат" in res.text
    xlsx = client.post(routes.PATH, data=data("xlsx"))
    assert xlsx.status_code == 200
    wb = load_workbook(io.BytesIO(xlsx.content))
    assert any(cell.value == "Доля 5xx" for sheet in wb for row in sheet for cell in row)
    assert client.post(routes.PATH, data={**data(), "service": "other"}).status_code == 422
    assert client.post(routes.PATH, data={**data(), "csrf_token": "bad"}).status_code == 403
