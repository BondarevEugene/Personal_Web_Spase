"""Independent statement comparison. No postings, bank credentials or retained files."""
from __future__ import annotations

import csv
import io
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import exists, select
from sqlalchemy.orm import aliased

from portal.accounting_register import AccountingOperation
from portal.reporting_schema import Period, Table, amount

MAX_BYTES = 256 * 1024
MAX_ROWS = 1000
MAX_LEDGER = 1500
CURRENCIES = ("UAH", "USD", "EUR")
HEADER = ("date", "reference", "amount", "currency")
STATES = {
    "exact": "Совпадают реквизиты",
    "candidate": "Возможное совпадение",
    "conflict": "Расхождение / неоднозначность",
    "missing": "Не найдено в реестре",
}
SIGN = {"sale": 1, "payout": 1, "refund": -1, "expense": -1, "fee": -1, "tax_paid": -1}
_REFERENCE = re.compile(r"[A-Za-z0-9_.:/#@+=-]{1,132}")


@dataclass(frozen=True)
class Line:
    day: date
    ref: str
    minor: int


@dataclass(frozen=True)
class Entry:
    id: str
    day: date
    kind: str
    minor: int
    refs: frozenset[str]


@dataclass(frozen=True)
class Finding:
    line: Line
    state: str
    candidates: tuple[Entry, ...]


def signed_minor(value: str) -> int:
    value = value.strip()
    # No thousands separators, scientific notation, rounding or ambiguous commas.
    if not re.fullmatch(r"[+-]?\d{1,12}(?:[.,]\d{1,2})?", value):
        raise ValueError("Сумма должна быть числом с точностью до двух знаков без разделителей тысяч.")
    return int(Decimal(value.replace(",", ".")) * 100)


def statement(raw: bytes, period: Period, currency: str) -> list[Line]:
    if len(raw) > MAX_BYTES or currency not in CURRENCIES:
        raise ValueError("Размер файла до 256 КБ; одна валюта UAH, USD или EUR.")
    try:
        data = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("Сохраните CSV в кодировке UTF-8.") from None
    if "\x00" in data:
        raise ValueError("Некорректный CSV.")
    delimiter = ";" if data.partition("\n")[0].count(";") == 3 else ","
    rows = csv.reader(io.StringIO(data, newline=""), delimiter=delimiter, strict=True)
    seen, lines = set(), []
    try:
        if tuple(next(rows, [])) != HEADER:
            raise ValueError("Заголовок CSV: date;reference;amount;currency. Скачайте шаблон.")
        for index, cells in enumerate(rows, 2):
            if not cells:
                continue
            if len(cells) != 4 or len(lines) >= MAX_ROWS:
                raise ValueError(f"Строка {index}: нужны четыре поля, максимум 1000 операций.")
            day_text, ref, raw_minor, cur = (cell.strip() for cell in cells)
            try:
                day = date.fromisoformat(day_text)
                minor = signed_minor(raw_minor)
            except ValueError:
                raise ValueError(f"Строка {index}: проверьте дату и сумму.") from None
            if (day.isoformat() != day_text or not period.first <= day <= period.last
                    or cur != currency or not minor or not _REFERENCE.fullmatch(ref)):
                raise ValueError(f"Строка {index}: неверный период, валюта, сумма или номер операции.")
            if ref.casefold() in seen:
                raise ValueError(f"Строка {index}: повтор номера операции. Проверьте дубликаты выписки.")
            seen.add(ref.casefold())
            lines.append(Line(day, ref, minor))
    except csv.Error:
        raise ValueError("Не удалось прочитать CSV. Проверьте разделители и кавычки.") from None
    return sorted(lines, key=lambda row: row.day)


def ledger(db, book_id: str, currency: str, period: Period) -> list[Entry]:
    op = AccountingOperation
    reversal = aliased(op)
    rows = db.scalars(
        select(op).where(op.book_id == book_id, op.currency == currency,
                         op.occurred_on >= period.first, op.occurred_on <= period.last,
                         op.reverses_id.is_(None),
                         ~exists(select(reversal.id).where(reversal.reverses_id == op.id)))
        .order_by(op.occurred_on, op.id).limit(MAX_LEDGER + 1)
    ).all()
    if len(rows) > MAX_LEDGER:
        raise ValueError("В реестре слишком много операций. Выберите более короткий период.")
    result = []
    prefix = book_id + ":ref:"
    for row in rows:
        refs = {row.document.strip().casefold()}
        if row.source_ref and row.source_ref.startswith(prefix):
            refs.add(row.source_ref[len(prefix):].casefold())
        result.append(Entry(row.id, row.occurred_on, row.kind, row.amount_minor, frozenset(refs)))
    return result


def compare(lines: list[Line], entries: list[Entry]) -> tuple[list[Finding], list[Entry]]:
    """Only unique exact reference+signed amount+near date is a strong candidate.

    A ledger is a book, not a bank account. Transfers have no signed direction;
    settlements can be grouped. Never auto-post or call this a certified match.
    """
    by_ref, by_amount = defaultdict(list), defaultdict(list)
    for entry in entries:
        for ref in entry.refs:
            by_ref[ref].append(entry)
        by_amount[entry.minor].append(entry)
    findings = []
    for line in lines:
        def compatible(entry, days, line=line):
            return (abs((entry.day - line.day).days) <= days and
                    (SIGN.get(entry.kind) == (1 if line.minor > 0 else -1) or entry.kind == "transfer"))
        named = by_ref.get(line.ref.casefold(), [])
        if named:
            exact = [e for e in named if e.minor == abs(line.minor) and compatible(e, 3) and e.kind in SIGN]
            if len(named) == len(exact) == 1:
                findings.append(Finding(line, "exact", tuple(exact)))
            else:
                findings.append(Finding(line, "conflict", tuple(named)))
        else:
            possible = [e for e in by_amount.get(abs(line.minor), []) if compatible(e, 0)]
            state = "candidate" if len(possible) == 1 else "conflict" if possible else "missing"
            findings.append(Finding(line, state, tuple(possible)))
    # One ledger operation must not be presented as a strong match to multiple lines.
    uses = Counter(e.id for finding in findings for e in finding.candidates)
    findings = [Finding(f.line, "conflict", f.candidates)
                if f.state in ("exact", "candidate") and any(uses[e.id] > 1 for e in f.candidates)
                else f for f in findings]
    matched = {f.candidates[0].id for f in findings if f.state == "exact"}
    return findings, [e for e in entries if e.id not in matched]


def result_tables(period, currency, book_name, opening, closing, findings, unmatched):
    inflow = sum(max(f.line.minor, 0) for f in findings)
    outflow = sum(max(-f.line.minor, 0) for f in findings)
    computed = opening + inflow - outflow
    delta = closing - computed
    counts = Counter(f.state for f in findings)
    summary = (
        ("Книга учёта", book_name), ("Валюта счёта", currency),
        ("Начальный остаток по выписке", amount(opening, currency)),
        ("Поступления", amount(inflow, currency)), ("Списания", amount(outflow, currency)),
        ("Чистое движение", amount(inflow - outflow, currency)),
        ("Расчётный конечный остаток", amount(computed, currency)),
        ("Конечный остаток по выписке", amount(closing, currency)),
        ("Разница", amount(delta, currency)), ("Строк выписки", len(findings)),
        *((STATES[state], counts[state]) for state in STATES),
        ("Операций книги без сильного совпадения", len(unmatched)),
    )
    # Daily balance is derived from the uploaded statement, never from booked revenue.
    movement = defaultdict(lambda: [0, 0])
    for finding in findings:
        row = finding.line
        movement[row.day][0] += max(row.minor, 0)
        movement[row.day][1] += max(-row.minor, 0)
    balance, daily, day = opening, [], period.first
    while day <= period.last:
        inc, out = movement[day]
        balance += inc - out
        daily.append((day.isoformat(), amount(inc, currency), amount(out, currency), amount(balance, currency)))
        day += timedelta(days=1)
    def refs(entries):
        return ", ".join(e.id for e in entries[:5]) + (f" и ещё {len(entries)-5}" if len(entries) > 5 else "")
    exceptions = []
    for state, label in STATES.items():
        subset = [f.line for f in findings if f.state == state]
        action = {
            "exact": "Сверить оригинал документа; не создавать повторную запись.",
            "candidate": "Проверить номер документа и направление операции; не считать совпавшей.",
            "conflict": "Разобрать дубли, знак, дату, сумму и групповые выплаты.",
            "missing": "Установить назначение строки; внести только подтверждённую, отсутствующую операцию.",
        }[state]
        exceptions.append((label, len(subset), amount(sum(max(r.minor, 0) for r in subset), currency),
                           amount(sum(max(-r.minor, 0) for r in subset), currency), action))
    tables = [
        Table("accounting", "Движение по одной выписке", "Предоставленный CSV и остатки",
              "Проверка арифметики, не подтверждение подлинности выписки. Суммы в одной валюте; не прибыль.",
              ("Показатель", "Значение"), summary),
        Table("accounting", "Суммы по результатам сверки", "Строки предоставленной выписки",
              "Категории не повторяются. Это оборот по выписке, не убытки, не дополнительная выручка.",
              ("Статус", "Строк", "Поступления", "Списания", "Следующий шаг"), tuple(exceptions)),
        Table("accounting", "Календарь движения", "Предоставленный CSV",
              "Расчётный остаток на конец каждого дня. При неполной выписке результат неполный.",
              ("Дата", "Поступления", "Списания", "Остаток"), tuple(daily)),
        Table("accounting", "Сопоставление строк выписки", "CSV / действующие операции книги",
              "Реквизиты: уникальный номер, знак, сумма и дата ±3 дня. Возможное совпадение: сумма и дата, не доказательство; ничего не проводится.",
              ("Дата", "Номер операции", "Сумма со знаком", "Статус", "Кандидаты в реестре", "Число кандидатов"),
              tuple((f.line.day.isoformat(), f.line.ref, amount(f.line.minor, currency), STATES[f.state],
                     refs(f.candidates), len(f.candidates)) for f in findings)),
        Table("accounting", "Без сильного совпадения в выписке", "Действующие операции выбранной книги",
              "Книга не привязана к одному счёту: строки могут относиться к другим счетам или выплатам. Не считать ошибкой автоматически.",
              ("Дата", "ID записи", "Тип", "Сумма"),
              tuple((e.day.isoformat(), e.id, e.kind, amount(e.minor, currency)) for e in unmatched)),
    ]
    return tables, delta, counts, daily
