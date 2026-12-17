"""Private per-bot financial reports rendered without recomputing the source."""

import hashlib
import hmac
import json
import os
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from test_creative_content_studio import db_ready, operator, registered  # noqa: F401

from portal.bot_finance import (
    MAX_RESPONSE,
    period_from_form,
    read_report,
    source_configuration,
)
from server import app

KEY = "7" * 64
ORIGIN = "https://food.test"
PERIOD = period_from_form("half-2", 2026)
REPORT_PATH = "/admin/finance?year=2026&bucket=half-2"


def payload(**overrides):
    return {
        "version": 1, "bot_key": "food_porn", "generated_at": datetime.now(UTC).isoformat(),
        "period": PERIOD.model_dump(), "tables": [{
            "title": "Выручка", "columns": ["Продукт", "UAH", "Stars"],
            "rows": [["Меню для любимого", "324.54", "7"], ["Little Legend", "124.02", "—"]],
        }],
        **overrides,
    }


def configure(monkeypatch):
    monkeypatch.setenv("OMNI_BOT_FINANCE_SOURCES", json.dumps([
        {"bot_key": "food_porn", "title": "Food_Porn", "origin": ORIGIN, "read_key": KEY},
        {"bot_key": "another_bot", "title": "Другой бот", "origin": "https://other.test", "read_key": "8" * 64},
    ]))


def test_source_bound_to_bot_and_period_and_does_not_leak_secrets(monkeypatch):
    configure(monkeypatch)
    food, _ = source_configuration()

    def mock(req):
        q = "/internal/omni/v1/finance?period=half&year=2026&index=2"
        assert req.url.raw_path.decode() == q
        signed = f"{req.headers['X-Omni-Timestamp']}.GET.{q}".encode()
        assert hmac.compare_digest(hmac.new(KEY.encode(), signed, hashlib.sha256).hexdigest(),
                                   req.headers["X-Omni-Signature"])
        return httpx.Response(200, json=payload())

    with httpx.Client(transport=httpx.MockTransport(mock)) as client:
        result = read_report(client, food, PERIOD)
    assert result.report.tables[0].rows[0][1:] == ["324.54", "7"]
    assert KEY not in repr(food)
    for overrides in (
        {"bot_key": "other"}, {"period": {**PERIOD.model_dump(), "index": 1}},
        {"generated_at": (datetime.now(UTC) - timedelta(days=1)).isoformat()},
        {"tables": [{"title": "Broken", "columns": ["a", "b"], "rows": [["a"]]}]},
    ):
        data = payload(**overrides)
        with httpx.Client(transport=httpx.MockTransport(lambda _, data=data: httpx.Response(200, json=data))) as c:
            assert read_report(c, food, PERIOD).report is None
    with httpx.Client(transport=httpx.MockTransport(
        lambda _: httpx.Response(200, headers={"content-type": "application/json"}, content=b"x" * (MAX_RESPONSE + 1)),
    )) as c:
        assert read_report(c, food, PERIOD).report is None
    with pytest.raises(ValueError):
        period_from_form("half-3", 2026)
    with pytest.raises(ValueError):
        period_from_form("year-2", 2026)


def test_finance_requires_separate_authorization_and_is_read_only(db_ready, monkeypatch):  # noqa: F811
    staff = operator(monkeypatch)
    monkeypatch.delenv("OMNI_FINANCE_OPERATOR_IDS", raising=False)
    assert staff.get(REPORT_PATH).status_code == 403
    assert 'href="/admin/finance"' not in staff.get("/admin").text
    assert TestClient(app).get(REPORT_PATH).status_code == 401
    visitor = registered("visfinance")
    assert visitor.get(REPORT_PATH).status_code == 403


    monkeypatch.setenv("OMNI_FINANCE_OPERATOR_IDS", os.environ["OMNI_SUPPORT_OPERATOR_IDS"])
    monkeypatch.delenv("OMNI_BOT_FINANCE_SOURCES", raising=False)
    assert "Mini CRM ещё не подключена" in staff.get(REPORT_PATH).text
    assert 'href="/admin/finance"' in staff.get("/admin").text
    assert staff.get("/admin/finance?year=2026&bucket=month-13").status_code == 422
    response = staff.post("/admin/finance")
    assert response.status_code == 405


def test_per_bot_tables_and_graceful_partial_failure(db_ready, monkeypatch):  # noqa: F811
    staff = operator(monkeypatch)

    monkeypatch.setenv("OMNI_FINANCE_OPERATOR_IDS", os.environ["OMNI_SUPPORT_OPERATOR_IDS"])
    configure(monkeypatch)
    monkeypatch.setattr(
        "routers.admin.read_reports", lambda sources, period: [
            read_report(c, source, period) for source in sources
        ],
    )
    with httpx.Client(transport=httpx.MockTransport(lambda request: (
        httpx.Response(200, json=payload()) if request.url.host == "food.test" else httpx.Response(503)
    ))) as c:
        result = staff.get(REPORT_PATH)
        assert result.status_code == 200
        assert result.headers["cache-control"] == "no-store"
        assert result.headers["x-robots-tag"] == "noindex"
        assert 'href="/admin/finance" aria-current="page"' in result.text
        assert "Food_Porn" in result.text and "Другой бот" in result.text
        assert "324,54" in result.text and "Little Legend" in result.text
        assert "Данные этого бота сейчас недоступны" in result.text
        assert KEY not in result.text
        isolated = staff.get(REPORT_PATH + "&bot=food_porn")
        assert "id=\"bot-finance-2\"" not in isolated.text
        assert staff.get(REPORT_PATH + "&bot=absent").status_code == 404


def test_statement_puts_source_totals_first_and_keeps_other_periods_separate(db_ready, monkeypatch):  # noqa: F811
    staff = operator(monkeypatch)
    monkeypatch.setenv("OMNI_FINANCE_OPERATOR_IDS", os.environ["OMNI_SUPPORT_OPERATOR_IDS"])
    configure(monkeypatch)
    tables = [
        {"title": "Сводка и AI-расходы за 30 дней", "columns": ["Показатель", "Значение", "Единица"],
         "rows": [["Расходы всего", "99999.99", "UAH"], ["AI-операции", "161", "шт."]]},
        {"title": "Календарная сводка", "columns": ["Показатель", "Значение", "Единица"],
         "rows": [["Выручка", "1234.50", "UAH"], ["Расходы всего", "1500.00", "UAH"],
                  ["AI-расходы", "1400.00", "UAH"], ["Ручные расходы", "100.00", "UAH"],
                  ["Ручные расходы", "7.50", "USD"], ["Поступления Stars", "28", "Stars"],
                  ["Финансовый результат", "-265.50", "UAH"]]},
        {"title": "Журнал расходов за выбранный период", "columns": ["Продукт", "Категория", "Сумма"],
         "rows": [["Меню", "Хостинг", "100.00"]]},
        {"title": "Налоговая сводка по месяцам", "columns": ["Месяц", "Уплачено, грн"], "rows": [["2026-07", "0.00"]]},
    ]
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload(tables=tables)))) as client:
        monkeypatch.setattr("routers.admin.read_reports", lambda sources, period: [
            read_report(client, source, period) for source in sources
        ])
        result = staff.get(REPORT_PATH + "&bot=food_porn")
    assert result.status_code == 200
    statement, detail = result.text.split('id="finance-1-expenses"', 1)
    assert "Отчёт о финансовом результате" in statement
    assert "2-е полугодие 2026" in statement and "Сумма, грн" in statement
    assert "1\u202f234,50" in statement and "(265,50)" in statement
    assert "7,50 USD" in statement and "28 Stars" in statement
    assert "AI-операции" not in statement
    assert "Журнал расходов за выбранный период" in detail
    assert "Налоговая сводка по месяцам" in detail and "AI-операции" in detail
    assert "99\u202f999,99 грн" in detail


def test_statement_does_not_infer_missing_totals():
    from portal.bot_finance import Report
    from portal.bot_finance_view import presentation

    report = Report.model_validate(payload(tables=[
        {"title": "Календарная сводка", "columns": ["Показатель", "Значение", "Единица"],
         "rows": [["Выручка", "1234.50", "UAH"], ["Расходы всего", "0.00", "UAH"]]},
    ]))
    view = presentation(report)
    assert view.statement is None
    assert view.sections[0][2] == tuple(report.tables)


def test_report_waits_for_source_and_distinguishes_timeout(monkeypatch):
    import portal.bot_finance as finance

    configure(monkeypatch)
    source, other = source_configuration()
    client_class = httpx.Client

    def handler(request):
        config = request.extensions["timeout"]
        assert config["connect"] == 3
        assert config["read"] == 20
        if request.url.host == "other.test":
            raise httpx.ReadTimeout("synthetic timeout", request=request)
        return httpx.Response(200, json=payload())

    def test_client(**kwargs):
        assert not kwargs["follow_redirects"] and not kwargs["trust_env"]
        return client_class(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(finance.httpx, "Client", test_client)
    valid, failure = finance.read_reports((source, other), PERIOD)
    assert valid.report and not valid.timed_out
    assert failure.report is None and failure.timed_out
