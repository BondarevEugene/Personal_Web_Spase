"""Finance-role, reconciliation, left-open decisions and closed-period safeguards."""
from datetime import datetime

from fastapi.testclient import TestClient
from sqlalchemy import select
from test_creative_content_studio import csrf, db_ready, operator, registered  # noqa: F401

from portal.accounting_register import AccountingBook, AccountingOperation, aggregate
from portal.db import session_factory
from portal.models import Customer, Invoice, PaymentRecord, uuid
from server import app

PATH = "/admin/analytics"
MONTH = "2026-01"


def finance(monkeypatch):
    client = operator(monkeypatch)
    with session_factory()() as db:
        user = db.scalar(select(Customer).where(Customer.username == "creativeowner"))
        monkeypatch.setenv("OMNI_FINANCE_OPERATOR_IDS", user.id)
    return client


def post(client, path, payload):
    return client.post(path, data={**payload, "csrf_token": csrf(client, PATH)}, follow_redirects=False)


def book(client, name="ФОП Тест"):
    assert post(client, PATH + "/books", {"name": name}).status_code == 303
    with session_factory()() as db:
        return db.scalar(select(AccountingBook.id).where(AccountingBook.name == name))


def entry(client, book_id, kind, amount, document, **more):
    response = post(client, f"{PATH}/{book_id}/entries", dict(
        request_id=uuid(), occurred="2026-01-10", currency="UAH", kind=kind,
        amount=amount, direction="Food_Porn", document=document, **more,
    ))
    return response


def identifier(document):
    with session_factory()() as db:
        return db.scalar(select(AccountingOperation.id).where(
            AccountingOperation.document == document, AccountingOperation.reverses_id.is_(None),
        ))


def test_finance_access_and_navigation(db_ready, monkeypatch):  # noqa: F811
    client = operator(monkeypatch)
    assert TestClient(app).get(PATH).status_code == 401
    assert client.get(PATH).status_code == 403
    assert PATH not in client.get("/admin").text
    with session_factory()() as db:
        account = db.scalar(select(Customer).where(Customer.username == "creativeowner"))
        monkeypatch.setenv("OMNI_FINANCE_OPERATOR_IDS", account.id)
    assert PATH in client.get("/admin").text
    assert client.get(PATH).status_code == 200
    assert registered("unrelated").get(PATH).status_code == 403
    assert client.post(PATH + "/books", data={"name": "Invalid CSRF"}).status_code == 403


def test_register_tax_closure_and_csv(db_ready, monkeypatch):  # noqa: F811
    client = finance(monkeypatch)
    book_id = book(client)
    other = book(client, "Другой ФОП")
    assert entry(client, book_id, "sale", "1000,50", "Sale-1").status_code == 303
    sale_id = identifier("Sale-1")
    assert entry(client, book_id, "sale", "1000,50", "Sale-1").status_code == 409
    assert entry(client, book_id, "payout", "975,50", "Bank-1", related=sale_id).status_code == 303
    assert entry(client, book_id, "fee", "25", "Fee-1", related=sale_id).status_code == 303
    assert entry(client, other, "refund", "5", "Other", related=sale_id).status_code == 422
    assert entry(client, book_id, "tax_paid", "100", "Tax-1", tax_period=MONTH).status_code == 303
    assert entry(client, book_id, "expense", "9", "=SUM(1+1)").status_code == 303
    close_path = f"{PATH}/{book_id}/close"
    close_form = {"period": MONTH, "confirm": "yes"}
    assert post(client, close_path, close_form).status_code == 409
    assert post(client, f"{PATH}/{book_id}/{sale_id}/tax", {
        "decision": "include", "reason": "Сверено по отчёту провайдера",
    }).status_code == 303
    assert post(client, f"{PATH}/{book_id}/{sale_id}/reverse", {"reason": "Ошибка"}).status_code == 409
    expense_id = identifier("=SUM(1+1)")
    assert post(client, f"{PATH}/{book_id}/{expense_id}/reverse", {"reason": "Ошибочный расход"}).status_code == 303
    assert post(client, f"{PATH}/{book_id}/{expense_id}/reverse", {"reason": "Повтор"}).status_code == 409
    with session_factory()() as db:
        from datetime import date

        totals = aggregate(db, book_id, date(2026, 1, 1), date(2026, 2, 1))["UAH"]
        assert totals["sale"] == 100050
        assert totals["payout"] == 97550
        assert totals["fee"] == 2500
        assert totals["result"] == 97550
        assert totals["tax_paid"] == 10000
        assert totals["tax_sales"] == 100050
    assert post(client, close_path, close_form).status_code == 303
    assert entry(client, book_id, "expense", "10", "Locked write").status_code == 409
    page = client.get(PATH, params={"month": MONTH, "book": book_id})
    assert page.status_code == 200 and "Период закрыт" in page.text
    exported = client.get(f"{PATH}/{book_id}/export.csv", params={"month": MONTH})
    assert exported.status_code == 200 and "'=SUM(1+1)" in exported.text
    assert "Сверено по отчёту" in exported.text
    assert "no-store" in exported.headers["cache-control"]
    assert client.get(f"{PATH}/{other}/export.csv", params={"month": MONTH}).text.count("Sale-1") == 0


def test_only_verified_portal_payment_can_enter_once(db_ready, monkeypatch):  # noqa: F811
    client = finance(monkeypatch)
    book_id = book(client)
    other = book(client, "Другая книга")
    with session_factory()() as db:
        user = db.scalar(select(Customer).where(Customer.username == "creativeowner"))
        inv = Invoice(org_id=user.org_id, status="paid", amount_minor=13000, currency="UAH",
                      created_at=datetime(2026, 1, 10))
        db.add(inv)
        db.flush()
        yes = PaymentRecord(org_id=user.org_id, invoice_id=inv.id, provider="internal-test", external_id="yes",
                            verified_at=datetime(2026, 1, 10, 9), status="confirmed",
                            amount_minor=13000, currency="UAH")
        no = PaymentRecord(org_id=user.org_id, invoice_id=inv.id, provider="internal-test", external_id="no",
                           verified_at=None, status="confirmed", amount_minor=13000,currency="UAH")
        db.add_all([yes, no])
        db.commit()
        yes_id, no_id = yes.id, no.id
    page = client.get(PATH, params={"tab": "sources", "month": MONTH, "book": book_id})
    assert page.status_code == 200 and yes_id in page.text and no_id not in page.text
    data = {"occurred": "2026-01-10", "document": "Квитанция №1", "payment_id": no_id}
    assert post(client, f"{PATH}/{book_id}/import-payment", data).status_code == 422
    data["payment_id"] = yes_id
    assert post(client, f"{PATH}/{book_id}/import-payment", data).status_code == 303
    assert post(client, f"{PATH}/{other}/import-payment", data).status_code == 409
    assert yes_id not in client.get(PATH, params={"tab":"sources","month":MONTH}).text


def test_foreign_currency_stars_and_tax_payment_period_remain_separate(db_ready, monkeypatch):  # noqa: F811
    from datetime import date

    client = finance(monkeypatch)
    book_id = book(client)
    assert post(client, f"{PATH}/{book_id}/entries", {
        "request_id": uuid(), "occurred": "2026-01-11", "currency": "XTR", "kind": "sale",
        "amount": "50", "direction": "Food_Porn", "document": "Stars order",
    }).status_code == 303
    assert post(client, f"{PATH}/{book_id}/entries", {
        "request_id": uuid(), "occurred": "2026-01-12", "currency": "USD", "kind": "sale",
        "amount": "12.34", "direction": "Food_Porn", "document": "USD order",
    }).status_code == 303
    assert post(client, f"{PATH}/{book_id}/entries", {
        "request_id": uuid(), "occurred": "2026-02-15", "currency": "UAH", "kind": "tax_paid",
        "amount": "100", "direction": "Налоги", "document": "Выписка банка", "tax_period": MONTH,
    }).status_code == 303
    assert post(client, f"{PATH}/{book_id}/{identifier('Stars order')}/tax", {
        "decision": "include", "reason": "Недопустимое назначение",
    }).status_code == 422
    with session_factory()() as db:
        jan = aggregate(db, book_id, date(2026, 1, 1), date(2026, 2, 1))
        assert set(jan) == {"USD", "XTR"}
        assert jan["USD"]["pending_sales"] == 1234
        assert jan["XTR"]["sale"] == 50
        assert jan["XTR"]["pending_sales"] == 0
    body = client.get(PATH, params={"month": MONTH, "book": book_id}).text
    assert "Уплачено за налоговый период 2026-01" in body
    assert "100,00 UAH" in body
