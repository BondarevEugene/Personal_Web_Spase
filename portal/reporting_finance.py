"""Read-only financial/accounting views over the existing signed register.

The register and operational payment source are intentionally not combined:
one payment may be represented by both, and currency totals must never be
added across currencies. The output is a management view, not a tax return.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy import and_, case, extract, func, or_, select
from sqlalchemy.orm import aliased

from portal.accounting_register import (
    KYIV,
    TAX_KINDS,
    TAX_STATES,
    AccountingBook,
    AccountingMonthClose,
    AccountingOperation,
    AccountingTaxDecision,
    effective_decision,
    month_end,
)
from portal.accounting_sources import verified_payment
from portal.models import Invoice, PaymentRecord
from portal.reporting_schema import Period, Table

DIRECTION_LIMIT = 250
MONEY_BASIS = (
    "Даты проводок по Киеву, границы включены; отрицательные сторно учтены. "
    "Каждая книга и валюта отдельно, без конвертации. "
    "Продажи − возвраты − расходы − комиссии = результат реестра до налогов; "
    "выплаты и переводы не являются дополнительным доходом. "
    "Это не банковский баланс и не нормативная финансовая отчётность."
)


def _table(section, title, source, basis, columns, rows):
    rows = tuple(tuple(r) for r in rows)
    if len(rows) > 1500:
        basis += f" Показаны первые 1500 из {len(rows)} строк; уточните книгу или период."
    return Table(section, title, source, basis, tuple(columns), rows[:1500])


def _money(value, currency):
    value = int(value or 0)
    return value if currency == "XTR" else Decimal(value).scaleb(-2)


def _scope(book_id):
    return (AccountingOperation.book_id == book_id,) if book_id is not None else ()


def _dated(period):
    op = AccountingOperation
    return op.occurred_on >= period.first, op.occurred_on < period.end_day


def _signed_columns(*kinds):
    op = AccountingOperation
    return tuple(func.sum(case((op.kind == kind, op.amount_minor), else_=0)).label(kind) for kind in kinds)


def _books(db, book_id):
    stmt = select(AccountingBook.id, AccountingBook.name).order_by(AccountingBook.name, AccountingBook.id)
    if book_id is not None:
        stmt = stmt.where(AccountingBook.id == book_id)
    return db.execute(stmt).all()


def _months(period):
    month = period.first.replace(day=1)
    while month <= period.last:
        yield month
        month = month_end(month)


def financial_tables(db, period: Period, book_id: str | None = None) -> list[Table]:
    op = AccountingOperation
    kinds = ("sale", "refund", "expense", "fee", "tax_paid", "payout", "transfer")
    month_year, month_no = extract("year", op.occurred_on), extract("month", op.occurred_on)
    monthly = db.execute(
        select(
            op.book_id, AccountingBook.name, op.currency, month_year.label("year"),
            month_no.label("month"), *_signed_columns(*kinds), func.count(op.id),
        )
        .join(AccountingBook, AccountingBook.id == op.book_id)
        .where(*_dated(period), *_scope(book_id))
        .group_by(op.book_id, AccountingBook.name, op.currency, month_year, month_no)
        .order_by(AccountingBook.name, op.book_id, op.currency, month_year, month_no)
    ).all()
    total_by_key = defaultdict(lambda: [0] * 8)
    months_by_key = {}
    for bid, name, currency, year, month, *figures in monthly:
        key = bid, name, currency
        figures = [int(f or 0) for f in figures]
        months_by_key[key, int(year), int(month)] = figures
        total_by_key[key] = [a + b for a, b in zip(total_by_key[key], figures, strict=True)]

    def financial_figures(currency, figures):
        sales, refunds, expenses, fees, tax, payout, transfer, count = figures
        result = sales - refunds - expenses - fees
        return (
            *(_money(value, currency) for value in (sales, refunds, expenses, fees, result, tax, payout, transfer)),
            count,
        )

    columns = (
        "Книга", "Валюта", "Продажи", "Возвраты", "Расходы", "Комиссии",
        "Результат до налогов", "Налоги (кассовая дата)", "Выплаты", "Переводы", "Проводок",
    )
    totals = [
        (name, currency, *financial_figures(currency, figures))
        for (_, name, currency), figures in total_by_key.items()
    ]
    # A book without postings has no observed currency; never invent a currency
    # or claim the account balance is zero.
    observed = {key[0] for key in total_by_key}
    totals.extend(
        (name, "Нет проводок", *([None] * 8), 0)
        for bid, name in _books(db, book_id)
        if bid not in observed
    )

    monthly_rows = []
    for key in total_by_key:
        _, name, currency = key
        for month in _months(period):
            figures = months_by_key.get((key, month.year, month.month), [0] * 8)
            monthly_rows.append((name, month.strftime("%Y-%m"), currency, *financial_figures(currency, figures)))

    grouped = db.execute(
        select(AccountingBook.name, op.direction, op.currency, *_signed_columns("sale", "refund", "expense", "fee"))
        .join(AccountingBook, AccountingBook.id == op.book_id)
        .where(*_dated(period), *_scope(book_id), op.kind.in_(("sale", "refund", "expense", "fee")))
        .group_by(op.book_id, AccountingBook.name, op.direction, op.currency)
        .order_by(AccountingBook.name, op.direction, op.currency, op.book_id)
        .limit(DIRECTION_LIMIT + 1)
    ).all()
    direction_rows = [
        (
            name, direction, currency, *(_money(value, currency) for value in amounts),
            _money(amounts[0] - amounts[1] - amounts[2] - amounts[3], currency),
        )
        for name, direction, currency, *amounts in grouped[:DIRECTION_LIMIT]
    ]
    direction_basis = MONEY_BASIS + (
        f" Показаны первые {DIRECTION_LIMIT} групп в порядке книги, направления и валюты; остальные опущены."
        if len(grouped) > DIRECTION_LIMIT else
        " Полный разрез направления продаж, возвратов, расходов и комиссий."
    )
    return [
        _table("finance", "Результат по книгам и валютам", "Финансовый реестр", MONEY_BASIS, columns, totals),
        _table(
            "finance", "Помесячная динамика", "Финансовый реестр",
            MONEY_BASIS + " Первый и последний месяцы могут быть неполными. Нули означают отсутствие проводок выбранной валюты.",
            (columns[0], "Месяц", *columns[1:]), monthly_rows,
        ),
        _table(
            "finance", "Результат по направлениям", "Финансовый реестр", direction_basis,
            ("Книга", "Направление учёта", "Валюта", *columns[2:7]), direction_rows,
        ),
    ]


def accounting_tables(db, period: Period, book_id: str | None = None) -> list[Table]:
    op = AccountingOperation
    decision = effective_decision()
    tax_rows = db.execute(
        select(AccountingBook.name, op.currency, decision.label("decision"), op.kind,
               func.sum(op.amount_minor), func.count(op.id))
        .join(AccountingBook, AccountingBook.id == op.book_id)
        .outerjoin(AccountingTaxDecision, AccountingTaxDecision.operation_id == func.coalesce(op.reverses_id, op.id))
        .where(*_dated(period), *_scope(book_id), op.kind.in_(TAX_KINDS))
        .group_by(op.book_id, AccountingBook.name, op.currency, decision, op.kind)
        .order_by(AccountingBook.name, op.currency, decision, op.kind)
    ).all()
    assessed = [
        (name, currency, TAX_STATES.get(state, state), "Продажа" if kind == "sale" else "Возврат",
         _money(amount, currency), int(count))
        for name, currency, state, kind, amount, count in tax_rows
    ]

    months = tuple(_months(period))
    closed_map = {
        (bid, month): created_at for bid, month, created_at in db.execute(
            select(AccountingMonthClose.book_id, AccountingMonthClose.month, AccountingMonthClose.created_at)
            .where(AccountingMonthClose.month.in_(months),
                   *((AccountingMonthClose.book_id == book_id,) if book_id else ()))
        )
    }
    # Same "pending" definition as the month-close guard: an active original
    # sale/refund without decision, excluding XTR. Count whole months rather
    # than the date selection's partial slices.
    correction = aliased(op)
    pending_months = db.execute(
        select(op.book_id, extract("year", op.occurred_on), extract("month", op.occurred_on), func.count(op.id))
        .where(
            op.occurred_on >= months[0], op.occurred_on < month_end(months[-1]),
            *_scope(book_id), op.kind.in_(TAX_KINDS), op.currency != "XTR", op.reverses_id.is_(None),
            ~select(correction.id).where(correction.reverses_id == op.id).exists(),
            ~select(AccountingTaxDecision.operation_id).where(AccountingTaxDecision.operation_id == op.id).exists(),
        )
        .group_by(op.book_id, extract("year", op.occurred_on), extract("month", op.occurred_on))
    ).all()
    pending_map = {(bid, date(int(year), int(month), 1)): int(count) for bid, year, month, count in pending_months}
    today = period.now.astimezone(KYIV).date()
    closures = []
    for bid, name in _books(db, book_id):
        for month in months:
            stamp = closed_map.get((bid, month))
            status = "Закрыт" if stamp else "Открыт" if month_end(month) <= today else "Текущий"
            closures.append(
                (name, month.strftime("%Y-%m"), status, pending_map.get((bid, month), 0),
                 stamp.isoformat(timespec="seconds") + "Z" if stamp else None)
            )

    in_cash_period = and_(*_dated(period))
    allocations = db.execute(
        select(
            AccountingBook.name, op.tax_period, op.currency,
            func.sum(case((in_cash_period, op.amount_minor), else_=0)),
            func.sum(case((~in_cash_period, op.amount_minor), else_=0)),
        )
        .join(AccountingBook, AccountingBook.id == op.book_id)
        .where(
            *_scope(book_id), op.kind == "tax_paid", op.occurred_on <= today,
            or_(in_cash_period, op.tax_period.in_(months)),
        )
        .group_by(op.book_id, AccountingBook.name, op.tax_period, op.currency)
        .order_by(AccountingBook.name, op.tax_period, op.currency)
    ).all()
    taxes = [
        (name, month.strftime("%Y-%m") if month else "Не указан", currency,
         _money(cash, currency), _money(other, currency))
        for name, month, currency, cash, other in allocations
    ]
    return [
        _table(
            "accounting", "Налоговые отметки реестра", "Финансовый реестр",
            "Действующие отметки по продажам/возвратам, включая подписанные сторно, "
            "по точной дате проводки. Не расчёт налогов и не налоговая декларация. "
            "XTR не классифицируется как налоговый доход.",
            ("Книга", "Валюта", "Отметка", "Вид", "Сумма", "Записей (включая сторно)"), assessed,
        ),
        _table(
            "accounting", "Закрытие месяцев и незавершённая сверка", "Финансовый реестр",
            "Текущий статус полных месяцев, пересекающих выбранный период. "
            "Неразобранные продажи/возвраты — активные записи без решения, без XTR и без сторнированных оригиналов.",
            ("Книга", "Месяц", "Статус", "Без налоговой отметки", "Закрыто (UTC)"), closures,
        ),
        _table(
            "accounting", "Уплата налогов: кассовая дата и назначенный месяц", "Финансовый реестр",
            "Уплаты по кассовой дате выбранного периода и уплаты за пересекающиеся налоговые "
            "месяцы вне диапазона дат (известные на момент отчёта), включая сторно. "
            "Не расчёт задолженности и не подача декларации.",
            ("Книга", "Налоговый месяц", "Валюта", "В диапазоне кассовых дат", "Вне диапазона кассовых дат"), taxes,
        ),
        _payment_reconciliation(db, period),
    ]


def _payment_reconciliation(db, period):
    op = AccountingOperation
    correction = aliased(op)
    payment = PaymentRecord
    # One import per source_ref globally (register constraint), one correction
    # per reverses_id. A payment appears in exactly one classification.
    state = case(
        (Invoice.id.is_(None), "Счёт не согласован с источником"),
        (payment.currency.not_in(("UAH", "USD", "EUR")), "Валюта не поддерживает импорт"),
        (op.id.is_(None), "Не импортировано"),
        (or_(op.currency != payment.currency, op.amount_minor != payment.amount_minor, op.kind != "sale"),
         "Расхождение параметров импорта"),
        (correction.id.is_not(None), "Импорт сторнирован"),
        (or_(op.occurred_on < period.first, op.occurred_on >= period.end_day), "Импорт вне периода проводок"),
        else_="Импортировано в периоде проводок",
    )
    query = (
        select(payment.currency, state.label("state"), func.count(payment.id), func.sum(payment.amount_minor))
        .select_from(payment)
        .outerjoin(Invoice, and_(Invoice.id == payment.invoice_id, Invoice.org_id == payment.org_id))
        .outerjoin(op, and_(op.source == "portal_payment", op.source_ref == payment.id))
        .outerjoin(correction, correction.reverses_id == op.id)
        .where(
            *verified_payment(), payment.verified_at >= period.start_utc, payment.verified_at < period.end_utc,
        )
        .group_by(payment.currency, state)
        .order_by(payment.currency, state)
    )
    rows = []
    for currency, label, count, amount in db.execute(query):
        known = currency in ("UAH", "USD", "EUR", "XTR")
        # Unrecognized unit's precision is not assumed; show the stored minor
        # units for all records, and don't expose arbitrary invalid text.
        valid_code = len(currency) == 3 and currency.isascii() and currency.isupper() and currency.isalpha()
        rows.append((currency if valid_code else "Некорректный код", label, int(count),
                     int(amount) if valid_code else None, _money(amount, currency) if known else None))
    return _table(
        "accounting", "Сверка подтверждённых платежей портала с реестром", "Платёжный источник / финансовый реестр",
        "Глобальный срез, независимо от фильтра книги: подтверждённые положительные оплаты по дате проверки UTC "
        "(границы периода по Киеву). Состояние импорта на момент отчёта. Каждый платёж классифицирован ровно один раз. "
        "Это сверка, суммы нельзя повторно добавлять к результату реестра. Не включает платежи внешних сервисов.",
        ("Валюта", "Сверка", "Платежей", "Сумма в единицах источника (minor)", "Сумма в валюте"), rows,
    )
