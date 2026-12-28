"""Statement comparison treats uploaded data as independent, not auto-posted."""
import io
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import func, select
from test_accounting_admin import book, entry, identifier, post
from test_creative_content_studio import csrf, db_ready, operator  # noqa: F401

from portal.accounting_register import AccountingOperation
from portal.db import session_factory
from portal.models import Customer
from portal.reporting_bank import Entry, Line, compare, signed_minor, statement
from portal.reporting_schema import Period
from server import app

PATH = "/admin/reports/bank-reconciliation"
DAY = date(2026, 1, 10)
PERIOD = Period(DAY, DAY + timedelta(days=10), datetime(2026, 2, 1, tzinfo=UTC))
HEADER = b"date;reference;amount;currency\n"


def test_statement_precision_validation():
    lines = statement(HEADER + b"2026-01-10;BANK-1;+15,15;UAH\n2026-01-11;BANK-2;-0.09;UAH\n", PERIOD, "UAH")
    assert [r.minor for r in lines] == [1515, -9]
    assert statement(HEADER, PERIOD, "UAH") == []
    assert signed_minor("-10.01") == -1001
    for invalid in ("1.234", "1e9", "NaN", "1 000", "1000000000000", ""):
        with pytest.raises(ValueError):
            signed_minor(invalid)
    for invalid in (
        b"2026-01-10;BANK-1;1;UAH\n2026-01-11;bank-1;2;UAH\n",
        b"2026-01-10;BANK-1;1;USD\n",
        b"2025-01-10;BANK-1;1;UAH\n",
        b"2026-01-10;BANK-1;0;UAH\n",
        b"2026-01-10;name with spaces;1;UAH\n",
        b"2026-01-10;BANK-1;1;UAH;private\n",
        b'2026-01-10;"x;1;UAH\n',
        b"\xff",
    ):
        with pytest.raises(ValueError):
            statement(HEADER + invalid, PERIOD, "UAH")
    assert statement(b"date,reference,amount,currency\n2026-01-10,R,2.50,UAH\n", PERIOD, "UAH")[0].minor == 250


def test_comparison_does_not_reuse_or_guess():
    entries = [
        Entry("one", DAY, "sale", 100, frozenset({"r1", "r2"})),
        Entry("two", DAY, "expense", 200, frozenset({"r3"})),
        Entry("three", DAY, "transfer", 300, frozenset({"r4"})),
        Entry("four", DAY, "payout", 400, frozenset({"different"})),
        Entry("five", DAY, "sale", 500, frozenset({"r5"})),
    ]
    lines = [Line(DAY, "R1", 100), Line(DAY, "R2", 100), Line(DAY, "R3", 200),
             Line(DAY, "R4", -300), Line(DAY, "X", 400), Line(DAY, "R5", 500),
             Line(DAY, "Y", -999)]
    findings, unmatched = compare(lines, entries)
    assert [f.state for f in findings] == ["conflict", "conflict", "conflict", "conflict",
                                           "candidate", "exact", "missing"]
    assert [e.id for e in unmatched] == ["one", "two", "three", "four"]


def upload(client, bid, body, *, mode="preview", closing="1200", extra=None):
    data = {"book": bid, "currency": "UAH", "first": "2026-01-01", "last": "2026-01-31",
            "opening": "1000", "closing": closing, "format": mode,
            "csrf_token": csrf(client, PATH)}
    data.update(extra or {})
    return client.post(PATH, data=data, files={"statement": ("statement.csv", body, "text/csv")})


def test_bank_workbench_role_no_mutations_and_exports(db_ready, monkeypatch):  # noqa: F811
    guest = TestClient(app)
    assert guest.get(PATH, follow_redirects=False).status_code == 303
    assert guest.get(PATH + "/template.csv").status_code == 401
    assert guest.post(PATH, data={"book": "x"}).status_code == 401
    client = operator(monkeypatch)
    assert client.get(PATH).status_code == 403
    assert client.post(PATH, data={"book": "x"}).status_code == 403
    with session_factory()() as db:
        user_id = db.scalar(select(Customer.id).where(Customer.username == "creativeowner"))
    monkeypatch.setenv("OMNI_FINANCE_OPERATOR_IDS", user_id)
    bid = book(client)
    other = book(client, "Другой владелец")
    assert entry(client, bid, "payout", "250", "BANK-1").status_code == 303
    assert entry(client, bid, "expense", "50", "BANK-2").status_code == 303
    assert entry(client, bid, "expense", "17", "REVERSED").status_code == 303
    reversed_id = identifier("REVERSED")
    assert post(client, f"/admin/analytics/{bid}/{reversed_id}/reverse", {"reason": "Ошибка"}).status_code == 303
    assert entry(client, other, "expense", "9999", "OTHER").status_code == 303
    with session_factory()() as db:
        before = db.scalar(select(func.count()).select_from(AccountingOperation))
    body = HEADER + b"2026-01-10;BANK-1;250;UAH\n2026-01-10;BANK-2;-50;UAH\n"
    template = client.get(PATH + "/template.csv")
    assert template.status_code == 200 and template.content.decode("utf-8-sig") == HEADER.decode().replace("\n", "\r\n")
    response = upload(client, bid, body)
    assert response.status_code == 200, response.text[:500]
    assert response.headers["cache-control"] == "private, no-store"
    assert "Арифметика выписки сходится" in response.text and "Совпадают реквизиты" in response.text
    assert "BANK-1" in response.text and "9999" not in response.text and reversed_id not in response.text
    assert "Движение по одной выписке" in response.text
    discrepancy = upload(client, bid, body, closing="1201")
    assert discrepancy.status_code == 200 and "Остатки не сходятся" in discrepancy.text
    invalid = upload(client, bid, body, extra={"csrf_token": "invalid"})
    assert invalid.status_code == 403
    assert upload(client, bid, body, extra={"currency": "USD"}).status_code == 422
    assert upload(client, bid, body, extra={"first": ""}).status_code == 422
    # A user-controlled identifier resembling a formula must never be executed.
    formula = HEADER + b"2026-01-10;=1+1;200;UAH\n"
    csv = upload(client, bid, formula, mode="csv")
    assert csv.status_code == 200 and "'=1+1" in csv.content.decode("utf-8-sig")
    xlsx = upload(client, bid, formula, mode="xlsx")
    assert xlsx.status_code == 200
    wb = load_workbook(io.BytesIO(xlsx.content))
    cells = [cell for sheet in wb for row in sheet.iter_rows() for cell in row]
    assert any(c.value == "=1+1" and c.data_type == "s" for c in cells)
    assert not any(c.data_type == "f" for c in cells)
    assert upload(client, bid, b"x" * (280 * 1024)).status_code == 413
    with session_factory()() as db:
        assert db.scalar(select(func.count()).select_from(AccountingOperation)) == before
