from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from test_accounting_admin import book, finance, identifier, post
from test_creative_content_studio import db_ready  # noqa: F401
from test_reporting_finance import JAN, entry

from portal import bot_finance
from portal.db import session_factory
from portal.models import (
    ClientProject,
    ClientProjectTask,
    ClientProjectTaskTiming,
    Customer,
    Invoice,
    PaymentRecord,
    uuid,
)
from portal.project_finance import ProjectFinanceEntry, ProjectFinancePlan
from portal.reporting_decisions import (
    brief,
    campaign_finance_table,
    current_receivables,
    project_budgets,
    schedule_table,
    settlement_table,
)
from portal.reporting_schema import Period, Table
from portal.reporting_sources import _economics, source_period

PERIOD = Period(date(2026, 12, 1), date(2026, 12, 20), datetime(2026, 12, 20, 12, tzinfo=UTC))


def test_receivable_partial_wrong_currency_and_future(db_ready, monkeypatch):  # noqa: F811
    finance(monkeypatch)
    now = PERIOD.now.replace(tzinfo=None)
    with session_factory()() as db:
        user = db.scalar(select(Customer).where(Customer.username == "creativeowner"))
        invoice = Invoice(org_id=user.org_id, status="pending", amount_minor=100_00, currency="UAH",
                          due_at=now-timedelta(days=40), created_at=now-timedelta(days=50))
        db.add(invoice)
        db.flush()
        for n, status, currency, value, stamp in (
            (1, "confirmed", "UAH", 30_00, now-timedelta(days=1)),
            (2, "confirmed", "USD", 20_00, now-timedelta(days=1)),
            (3, "pending", "UAH", 10_00, now-timedelta(days=1)),
            (4, "confirmed", "UAH", 10_00, now+timedelta(days=1)),
        ):
            db.add(PaymentRecord(org_id=user.org_id, invoice_id=invoice.id, provider="test",
                                 external_id=str(n), status=status, currency=currency, amount_minor=value,
                                 verified_at=stamp, created_at=stamp))
        db.commit()
        report = current_receivables(db, PERIOD)
        assert report.rows == (("UAH", "31–60 дней", 1, Decimal(70)),)
        cards = brief([report], PERIOD, finance=True)
        assert any(c.level == "act" and "70,00" in c.fact for c in cards)


def test_linked_payout_reversal_and_book_filter(db_ready, monkeypatch):  # noqa: F811
    client = finance(monkeypatch)
    bid, other = book(client, "Книга A"), book(client, "Книга B")
    assert entry(client, bid, "sale", "100", "Sale").status_code == 303
    sid = identifier("Sale")
    assert entry(client, bid, "fee", "10", "Fee", related=sid).status_code == 303
    assert entry(client, bid, "payout", "80", "Payout", related=sid).status_code == 303
    assert entry(client, bid, "refund", "9", "Correction", related=sid).status_code == 303
    assert post(client, f"/admin/analytics/{bid}/{identifier('Correction')}/reverse",
                {"reason": "Исправить ошибку"}).status_code == 303
    with session_factory()() as db:
        assert settlement_table(db, JAN, bid).rows == (("Книга A", "UAH", "Остаток к сверке", 1, Decimal(10)),)
        assert not settlement_table(db, JAN, other).rows


def test_project_budget_uses_lifetime_actuals_and_preserves_currency(db_ready, monkeypatch):  # noqa: F811
    finance(monkeypatch)
    now = PERIOD.now.replace(tzinfo=None)
    with session_factory()() as db:
        user = db.scalar(select(Customer).where(Customer.username == "creativeowner"))
        project = ClientProject(org_id=user.org_id, created_by_id=user.id, title="private", brief="private",
                                status="in_progress", created_at=now-timedelta(days=40), updated_at=now)
        db.add(project)
        db.flush()
        db.add(ProjectFinancePlan(project_id=project.id, currency="USD", revenue_minor=50000, cost_minor=20000,
                                  updated_by_id=user.id, updated_at=now))
        db.flush()
        db.add(ProjectFinanceEntry(project_id=project.id, request_id=uuid(), actor_id=user.id,
                                   kind="direct_cost", amount_minor=25000, occurred_on=date(2026, 11, 25),
                                   note="private"))
        db.commit()
        t = project_budgets(db, PERIOD)
        assert t.rows == ((project.id, "USD", Decimal(500), Decimal(200), Decimal(0), Decimal(250), Decimal(50)),)
        cards = brief([t], PERIOD, finance=True)
        assert cards[0].level == "act" and "50,00 USD" in cards[0].fact
        assert "private" not in str(cards)


def test_source_profitability_selects_month_and_preserves_missing_unit_cost():
    period = Period(date(2026, 11, 1), date(2026, 11, 30), PERIOD.now)
    cols = ["Месяц", "Продукт", "Оплаты", "Заказы с AI-учётом", "Выручка UAH", "Прямой AI UAH",
            "Распределённые расходы UAH", "Полная стоимость UAH", "Стоимость заказа UAH",
            "Результат после расходов UAH", "Маржа после расходов %", "AI на заказ UAH",
            "Маржинальный доход UAH", "Маржинальный доход %"]
    rows = [[month, "Little Legend", "3", "0", "100", "15", "20", "35", "—", "65", "65", "—", "85", "85"]
            for month in ("10", "11", "12")]
    report = bot_finance.Report(version=1, bot_key="food_porn", generated_at=PERIOD.now.isoformat(),
                                period=source_period(period),
                                tables=[bot_finance.Table(title="Рентабельность продуктов", columns=cols, rows=rows)])
    result = _economics(report, period)
    assert len(result) == 1 and result[0][:4] == ("Little Legend", "2026-11", 3, 0)
    assert result[0][8] is None and result[0][9] == 65
    report.tables[0].rows.append(rows[1])
    assert not _economics(report, period)


def test_campaign_roas_uses_only_exact_currency_and_explicit_direction(db_ready, monkeypatch):  # noqa: F811
    client = finance(monkeypatch)
    bid = book(client, "Книга A")
    code = "AD_0123456789xyz"
    assert entry(client, bid, "expense", "120", "Ads", direction="ads:food:" + code).status_code == 303
    assert entry(client, bid, "expense", "999", "Other ads", direction="Instagram").status_code == 303
    campaign = Table("finance", "Кампании: наблюдаемые события и покупки", "source", "basis",
                     tuple(str(i) for i in range(11)),
                     (("Food_Porn", code, "Instagram", "Меню", 20, 10, 9, 2, None, None, None),))
    receipts = Table("finance", "Кампании: суммы по валютам", "source", "basis", ("a", "b", "c", "d"),
                     (("food_porn", code, "UAH", 6000), ("food_porn", code, "XTR", 50)))
    with session_factory()() as db:
        t = campaign_finance_table(db, [campaign, receipts], JAN)
        assert t.rows[0][5:] == ("UAH", Decimal(120), Decimal(60), None, Decimal("0.5"))
        cards = brief([t], JAN, finance=True)
        assert any(c.level == "act" and "0,50×" in c.fact for c in cards)

def test_project_schedule_uses_remaining_duration_and_missing_input(db_ready, monkeypatch):  # noqa: F811
    finance(monkeypatch)
    now = PERIOD.now.replace(tzinfo=None)
    with session_factory()() as db:
        user = db.scalar(select(Customer).where(Customer.username == "creativeowner"))
        project = ClientProject(org_id=user.org_id, created_by_id=user.id, title="private", brief="private",
                                status="in_progress", created_at=now-timedelta(days=40), updated_at=now,
                                due_date=now+timedelta(days=1))
        db.add(project)
        db.flush()
        task = ClientProjectTask(project_id=project.id, status="in_progress", title="private", created_at=now)
        db.add(task)
        db.commit()
        assert schedule_table(db, PERIOD).rows[0][3] is None
        db.add(ClientProjectTaskTiming(task_id=task.id, remaining_days=4))
        db.commit()
        t = schedule_table(db, PERIOD)
        assert t.rows[0][3] is not None and t.rows[0][4] > 0
        assert any(c.level == "act" and c.area == "management" for c in brief([t], PERIOD, finance=False))
