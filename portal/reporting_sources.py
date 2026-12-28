"""Separate first-party source statements, never posted or merged into the register."""
from datetime import UTC, date, timedelta
from decimal import Decimal

from portal import bot_finance
from portal.bot_finance_view import CALENDAR, METRICS, NUMBER
from portal.reporting_schema import KYIV, Period, Table

METRICS_ALLOWED = {
    "Выручка": {"UAH"}, "Поступления Stars": {"Stars"}, "AI-расходы": {"UAH"},
    "Расходы всего": {"UAH"}, "Финансовый результат": {"UAH"}, "Ручные расходы": {"UAH", "USD", "EUR"},
}


def source_period(period: Period):
    """Match supported source-calendar periods; never approximate arbitrary dates."""
    start = period.first
    today = period.now.astimezone(KYIV).date()
    if start.day != 1:
        return None
    for months, kind, index in ((1, "month", start.month), (3, "quarter", (start.month - 1) // 3 + 1),
                                (6, "half", (start.month - 1) // 6 + 1), (12, "year", 1)):
        if (start.month - 1) % months:
            continue
        total = start.year * 12 + start.month - 1 + months
        end = date(total // 12, total % 12 + 1, 1) - timedelta(days=1)
        if period.last == min(today, end):
            return bot_finance.Period(kind=kind, year=start.year, index=index)
    return None


def source_tables(period: Period):
    """Aggregate-only safe extraction of the actual signed finance calendar."""
    columns = ("Продукт", "Показатель", "Валюта", "Значение", "Состояние")
    basis = ("Отдельный календарный срез Mini CRM, не проводки OmniFactory; "
             "границы источника могут отличаться от календаря Киева. Не суммировать с реестром, "
             "книгами или другими валютами. Нет запроса к рекламным системам.")
    target = source_period(period)
    if target is None:
        return [Table("finance", "Финансы Mini CRM", "Финансовый API", basis, columns,
                      (("Все", "Выберите месяц, квартал, полугодие или год", "", None, "Период не поддержан источником"),))]
    try:
        sources = bot_finance.source_configuration()
    except (ValueError, TypeError):
        sources = ()
    if not sources:
        return [Table("finance", "Финансы Mini CRM", "Финансовый API", basis, columns,
                      (("Все", "", "", None, "Нет настроенного источника"),))]
    rows = []
    for result in bot_finance.read_reports(sources, target):
        title = result.source.title
        report = result.report
        table = next((item for item in report.tables if item.title == CALENDAR and item.columns == METRICS), None) if report else None
        if table is None:
            rows.append((title, "", "", None, "Нет проверенного отчёта"))
            continue
        metadata = {name: value for name, value, _ in table.rows
                    if name in ("Начало периода UTC", "Конец, не включая UTC")}
        state = f"Срез {result.generated_label}; начало {metadata.get('Начало периода UTC', '—')}; конец {metadata.get('Конец, не включая UTC', '—')}"
        seen = set()
        for label, raw, unit in table.rows:
            if unit not in METRICS_ALLOWED.get(label, ()) or not NUMBER.fullmatch(raw) or (label, unit) in seen:
                continue
            value = Decimal(raw)
            if unit == "Stars" and value != value.to_integral_value():
                continue
            seen.add((label, unit))
            rows.append((title, label, unit, int(value) if unit == "Stars" else value, state))
        if not seen:
            rows.append((title, "", "", None, "В отчёте нет подтверждённых показателей"))
    return [Table("finance", "Финансы Mini CRM · отдельные источники", "Подписанный финансовый API", basis, columns, tuple(rows))]


def web_snapshot_tables(db, period: Period):
    """Existing explicit website/railway snapshots; no claims about historic uptime."""
    from portal.control_mobile_snapshot import _site
    from portal.managed_web import GENOS_TARGET, NUMEROLOGY_TARGET

    names = {"recent": "Недавняя", "stale": "Устарела", "not_checked": "Нет проверки", "unavailable": "Недоступно"}
    api_names = {"ok": "Ответ подтверждён", "unconfigured": "Не настроен", "unsupported": "Не поддержан",
                 "unauthorized": "Нет доступа", "unavailable": "Недоступен", "not_checked": "Нет проверки",
                 "conflict": "Конфликт", "invalid": "Некорректный ответ"}
    rows = []
    for key, label, target in (("gen-os", "GEN-OS", GENOS_TARGET),
                               ("numerology", "NumerologyPortal", NUMEROLOGY_TARGET)):
        try:
            value = _site(db, key, label, target, period.now.astimezone(UTC).replace(tzinfo=None))
            rows.append((label, value["checked_at"], names.get(value["freshness"], "Неизвестно"),
                         value["http_status"], value["duration_ms"], api_names.get(value["api_state"], "Неизвестно"),
                         value["railway_state"], value["railway_checked_at"],
                         names.get(value["railway_freshness"], "Неизвестно")))
        except (ValueError, TypeError, KeyError, RecursionError):
            rows.append((label, None, "Недоступно", None, None, "Неизвестно", None, None, "Неизвестно"))
    return [Table("technical", "Веб-продукты · последняя сохранённая проверка",
                  "SITES & PORTALS / Railway resource snapshot",
                  "Последние явные наблюдения, не проверка в реальном времени. Устаревание после 15 минут. "
                  "Один ответ HTTP или статус деплоя не доказывает доступность за период.",
                  ("Продукт", "HTTP проверен UTC", "Свежесть", "HTTP", "Ответ, мс", "API",
                   "Railway статус", "Railway проверен UTC", "Свежесть Railway"), tuple(rows))]


def product_receipt_tables(period: Period):
    """Use a later marketing integration when already deployed; never infer missing reports."""
    import importlib.util

    columns = ("Продукт", "Состав данных", "Оплат (все валюты)", "Валюта", "Подтверждённая сумма", "Источник")
    basis = ("Отдельные операционные агрегаты продукта по датам Киева; не складывать с реестром или Mini CRM. "
             "Food_Porn: датированные атрибутированные оплаты, валовые поступления без сверки возвратов; "
             "Numerology: веб-платежи с действующими правами, без Stars. "
             "Количество оплат повторяется для каждой валюты, не суммировать. "
             "Сведения не подтверждают перечисление денег банком.")
    if period.days > 90 or importlib.util.find_spec("portal.product_marketing") is None:
        reason = "Поддерживается до 90 дней" if period.days > 90 else "Источник атрибуции не установлен"
        return [Table("finance", "Оплаты продуктов · отдельные источники", "Marketing API", basis, columns,
                      (("Все", "", None, "", None, reason),))]
    from portal import product_marketing
    from portal.reporting_schema import amount

    rows = []
    for result in product_marketing.read_reports(period.first, period.last):
        title = product_marketing.PRODUCTS[result.product]
        if result.report is None:
            rows.append((title, "", None, "", None, "Нет проверенного ответа"))
            continue
        report = result.report
        groups = [("С меткой кампании", sum(c.paid_orders for c in report.campaigns),
                   [m for c in report.campaigns for m in c.gross])]
        if report.unattributed:
            groups.append(("Без метки", report.unattributed.paid_orders, report.unattributed.gross))
        for label, count, values in groups:
            totals = {}
            for value in values:
                totals[value.currency] = totals.get(value.currency, 0) + value.minor
            if not totals:
                rows.append((title, label, count, "", None, "Отчёт без подтверждённой суммы"))
            for currency, value in sorted(totals.items()):
                rows.append((title, label, count, currency, amount(value, currency), report.generated_at))
    return [Table("finance", "Оплаты продуктов · отдельные источники", "Marketing API", basis, columns, tuple(rows))]
