"""Accounting-register reporting: exact date/currency/book and source boundaries."""
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import select
from test_accounting_admin import book, finance, identifier, post
from test_creative_content_studio import db_ready  # noqa: F401

from portal.accounting_register import AccountingOperation
from portal.db import session_factory
from portal.models import Customer, Invoice, PaymentRecord, uuid
from portal.reporting_finance import accounting_tables, financial_tables
from portal.reporting_schema import Period

PATH = "/admin/analytics"
JAN = Period(date(2026, 1, 10), date(2026, 1, 31), datetime(2026, 12, 26, tzinfo=UTC))


def entry(client, book_id, kind, amount, document, **overrides):
    return post(client, f"{PATH}/{book_id}/entries", {
        "request_id": uuid(), "occurred": "2026-01-10", "currency": "UAH",
        "kind": kind, "amount": amount, "direction": "Food_Porn", "document": document, **overrides,
    })


def test_financial_exact_range_currency_book_and_reversals(db_ready, monkeypatch):  # noqa: F811
    client = finance(monkeypatch)
    bid = book(client, "Книга A")
    other = book(client, "Книга B")
    empty = book(client, "Книга C")
    # Existing register's posting handlers enforce relevant validation.
    assert entry(client, bid, "sale", "1000.50", "Sale A").status_code == 303
    assert entry(client, bid, "refund", "100", "Refund A").status_code == 303
    assert entry(client, bid, "expense", "40.15", "Expense A").status_code == 303
    assert entry(client, bid, "fee", "10", "Fee A").status_code == 303
    assert entry(client, bid, "payout", "700", "Payout A").status_code == 303
    assert entry(client, bid, "transfer", "100", "Transfer A").status_code == 303
    assert entry(client, bid, "tax_paid", "50", "Tax A", tax_period="2026-01").status_code == 303
    assert entry(client, bid, "expense", "999", "Reversed expense").status_code == 303
    assert post(client, f"{PATH}/{bid}/{identifier('Reversed expense')}/reverse", {"reason": "Исправлено"}).status_code == 303
    assert entry(client, bid, "sale", "20", "USD A", currency="USD").status_code == 303
    assert entry(client, bid, "sale", "7", "XTR A", currency="XTR").status_code == 303
    assert entry(client, bid, "sale", "123", "Before period", occurred="2026-01-09").status_code == 303
    assert entry(client, bid, "sale", "321", "Next period", occurred="2026-02-01").status_code == 303
    assert entry(client, other, "sale", "5", "Sale B").status_code == 303

    with session_factory()() as db:
        result, monthly, directions = financial_tables(db, JAN, None)
        rows = {(r[0], r[1]): r for r in result.rows}
        uah = rows["Книга A", "UAH"]
        assert uah[2:10] == tuple(Decimal(v) for v in (
            "1000.50", "100", "40.15", "10", "850.35", "50", "700", "100"
        ))
        assert uah[10] == 9  # includes original and its balancing reversal
        assert rows["Книга A", "USD"][2] == Decimal(20)
        assert rows["Книга A", "XTR"][2] == 7
        assert rows["Книга B", "UAH"][2] == Decimal(5)
        assert rows["Книга C", "Нет проводок"][2] is None
        assert ("Книга A", "2026-01", "UAH") in {r[:3] for r in monthly.rows}
        assert {r[1] for r in directions.rows} == {"Food_Porn"}
        assert all(r[0] == "Книга B" for t in financial_tables(db, JAN, other) for r in t.rows)
        assert financial_tables(db, JAN, empty)[0].rows[0][1] == "Нет проводок"
        assert not any("Sale A" in str(row) or "Before period" in str(row) for t in (result, monthly, directions) for row in t.rows)


def test_accounting_closure_tax_allocations_and_payment_matching(db_ready, monkeypatch):  # noqa: F811
    client = finance(monkeypatch)
    bid = book(client, "Книга A")
    other = book(client, "Книга B")
    assert entry(client, bid, "sale", "100", "Sale included").status_code == 303
    assert post(client, f"{PATH}/{bid}/{identifier('Sale included')}/tax", {
        "decision": "include", "reason": "Сверено",
    }).status_code == 303
    assert entry(client, bid, "sale", "30", "Pending excluded-date", occurred="2026-01-09").status_code == 303
    assert entry(client, other, "sale", "3", "Other").status_code == 303
    assert post(client, f"{PATH}/{other}/{identifier('Other')}/tax", {
        "decision": "exclude", "reason": "Отдельная операция",
    }).status_code == 303
    assert post(client, f"{PATH}/{other}/close", {"period": "2026-01", "confirm": "yes"}).status_code == 303
    # Paid in February, allocated to January; another payment in January relates to December.
    assert entry(client, bid, "tax_paid", "25", "January tax", occurred="2026-02-15", tax_period="2026-01").status_code == 303
    assert entry(client, bid, "tax_paid", "30", "December tax", tax_period="2025-12").status_code == 303

    # Only verified payments are part of the source comparison, with no identity in the report.
    with session_factory()() as db:
        user = db.scalar(select(Customer).where(Customer.username == "creativeowner"))
        inv = Invoice(org_id=user.org_id, status="paid", amount_minor=10000, currency="UAH",
                      created_at=datetime(2026, 1, 10))
        db.add(inv)
        db.flush()
        ids = {}
        for code, when, minor in (
            ("mapped", datetime(2026, 1, 10), 10000),
            ("unmapped", datetime(2026, 1, 11), 2000),
            ("reversed", datetime(2026, 1, 12), 5000),
            ("outside", datetime(2026, 1, 15), 4000),
            ("unknown", None, 99900),
            ("boundary", datetime(2026, 1, 9, 22, 0), 8000),
            ("too-early", datetime(2026, 1, 9, 21, 59, 59), 77700),
        ):
            row = PaymentRecord(org_id=user.org_id, invoice_id=inv.id, provider="internal-test", external_id=code,
                                verified_at=when, status="confirmed", amount_minor=minor, currency="UAH")
            db.add(row)
            db.flush()
            ids[code] = row.id
        db.commit()

    for code, occurred in (("mapped", "2026-01-12"), ("reversed", "2026-01-13"), ("outside", "2026-02-01")):
        assert post(client, f"{PATH}/{bid}/import-payment", {
            "payment_id": ids[code], "occurred": occurred, "document": f"Import {code}",
        }).status_code == 303
    assert post(client, f"{PATH}/{bid}/{identifier('Import reversed')}/reverse", {"reason": "Сторно"}).status_code == 303

    with session_factory()() as db:
        before = db.scalar(select(AccountingOperation.id).limit(1))
        tax, closes, allocations, recon = accounting_tables(db, JAN, bid)
        assert before == db.scalar(select(AccountingOperation.id).limit(1))
        assert all(r[0] == "Книга A" for t in (tax, closes, allocations) for r in t.rows)
        assert closes.rows[0][2:4] == ("Открыт", 2)  # before selection + active import; reversed ignored
        assert accounting_tables(db, JAN, other)[1].rows[0][2:4] == ("Закрыт", 0)
        assert ("Книга A", "2026-01", "UAH", Decimal(0), Decimal(25)) in allocations.rows
        assert ("Книга A", "2025-12", "UAH", Decimal(30), Decimal(0)) in allocations.rows
        states = {r[1]: (r[2], r[3]) for r in recon.rows}
        assert states == {
            "Импортировано в периоде проводок": (1, 10000),
            "Импорт сторнирован": (1, 5000),
            "Импорт вне периода проводок": (1, 4000),
            "Не импортировано": (2, 10000),
        }
        assert recon == accounting_tables(db, JAN, other)[-1]
        assert all(i not in str(recon.rows) for i in ids.values())
