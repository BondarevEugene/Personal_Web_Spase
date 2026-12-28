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
    rows, economics, budgets, models = [], [], [], []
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
        # The source returns year-wide monthly profitability and budget even
        # for a month request. Select only intersecting complete source months.
        if result.source.bot_key == "food_porn":
            economics.extend(_economics(report, period))
            budgets.extend(_budgets(report, period, title))
            models.extend(_scenarios(report))
    out = [Table("finance", "Финансы Mini CRM · отдельные источники", "Подписанный финансовый API", basis, columns, tuple(rows))]
    if economics:
        out.append(Table("finance", "Экономика продуктов Mini CRM", "Подписанный Food_Porn Finance API",
                         "Месячные результаты источника, включая текущий неполный месяц. "
                         "Стоимость на отслеживаемый заказ использует число заказов с AI-учётом, не число оплат. "
                         "Локальные оценки и распределённые расходы, без гарантии полноты. Не сумма с реестром.",
                         ("Продукт", "Месяц", "Оплат", "С AI-учётом", "Выручка UAH", "Прямой AI UAH", "Распределено UAH",
                          "Учтённые затраты UAH", "На отслеживаемый заказ UAH", "Результат UAH", "Маржа %"), tuple(economics)))
    if budgets:
        out.append(Table("finance", "Бюджет Mini CRM: план и факт", "Подписанный Food_Porn Finance API",
                         "План ручных расходов на полный месяц и зарегистрированный факт; AI отдельно. "
                         "Отклонение источника: план минус факт. Текущий месяц неполный.",
                         ("Источник", "Месяц", "Валюта", "План", "Факт", "Отклонение"), tuple(budgets)))
    if models:
        out.append(Table("finance", "Месячные сценарии безубыточности", "Подписанный Food_Porn Finance API",
                         "Настроенная модель, а не прогноз продаж. Вклад = цена минус переменные затраты; "
                         "не подставляем неизвестные значения. UAH, месяц.",
                         ("Продукт", "Цена", "Переменные", "Постоянные", "Вклад", "Продаж для безубыточности", "Выручка"), tuple(models)))
    return out


def _number(raw):
    return Decimal(raw) if NUMBER.fullmatch(raw) else None


def _month(raw, period):
    if not raw.isascii() or not raw.isdigit() or not 1 <= int(raw) <= 12:
        return None
    month = date(period.first.year, int(raw), 1)
    return month.strftime("%Y-%m") if period.first <= month <= period.last else None


def _economics(report, period):
    cols = ["Месяц", "Продукт", "Оплаты", "Заказы с AI-учётом", "Выручка UAH", "Прямой AI UAH",
            "Распределённые расходы UAH", "Полная стоимость UAH", "Стоимость заказа UAH",
            "Результат после расходов UAH", "Маржа после расходов %", "AI на заказ UAH",
            "Маржинальный доход UAH", "Маржинальный доход %"]
    table = next((t for t in report.tables if t.title == "Рентабельность продуктов" and t.columns == cols), None)
    if table is None:
        return []
    rows, seen = [], set()
    for month, product, paid, tracked, *raw in table.rows:
        selected = _month(month, period)
        if not selected or product not in {"Меню для любимого", "Карта желаний", "Little Legend"}:
            continue
        if (selected, product) in seen:
            return []  # duplicate source rows cannot establish reliable economics
        seen.add((selected, product))
        paid, tracked = _number(paid), _number(tracked)
        if any(n is None or n < 0 or n != n.to_integral_value() for n in (paid, tracked)):
            continue
        values = tuple(_number(x) for x in raw[:7])
        # Do not substitute missing direct costs or recorded results with zero.
        if any(x is None for x in values[:4]) or values[5] is None:
            continue
        rows.append((product, selected, int(paid), int(tracked), *values))
    return rows


def _budgets(report, period, title):
    columns = ["Месяц", "Валюта", "План", "Факт", "Отклонение"]
    table = next((t for t in report.tables if t.title == "Бюджет: план и факт" and t.columns == columns), None)
    if table is None:
        return []
    rows, seen = [], set()
    for month, cur, *raw in table.rows:
        selected = _month(month, period)
        if not selected or cur not in {"UAH", "USD", "EUR"}:
            continue
        if (selected, cur) in seen:
            return []
        seen.add((selected, cur))
        values = tuple(_number(x) for x in raw)
        if any(v is None for v in values):
            continue
        rows.append((title, selected, cur, *values))
    return rows


def _scenarios(report):
    cols = ["Продукт", "Цена UAH", "Переменные UAH", "Постоянные UAH", "Вклад UAH", "Продаж", "Выручка UAH"]
    table = next((t for t in report.tables if t.title == "Точка безубыточности" and t.columns == cols), None)
    if not table:
        return []
    return [(product, *(_number(v) for v in values)) for product, *values in table.rows
            if product in {"Меню для любимого", "Карта желаний", "Little Legend"}]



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

    rows, channels, receipts = [], [], []
    for result in product_marketing.read_reports(period.first, period.last):
        title = product_marketing.PRODUCTS[result.product]
        if result.report is None:
            rows.append((title, "", None, "", None, "Нет проверенного ответа"))
            continue
        report = result.report
        for c in report.campaigns:
            channels.append((title, c.code, product_marketing.CHANNELS[c.channel], product_marketing.OFFERINGS[c.offering],
                             c.starts, c.actions, c.orders, c.paid_orders, c.buyers, c.first_buyers, c.repeat_buyers))
            receipts.extend((result.product, c.code, a.currency, a.minor) for a in c.gross)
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
    out = [Table("finance", "Оплаты продуктов · отдельные источники", "Marketing API", basis, columns, tuple(rows))]
    if channels:
        out.append(Table("finance", "Кампании: наблюдаемые события и покупки", "Marketing API",
                         "События одной кампании за период, но не обязательно одни и те же люди/заказы. "
                         "Начала не являются уникальными посетителями; не выводим конверсию воронки из этих чисел. "
                         "Повторные покупатели только при наличии счётчика источника. Не суммировать покупателей между кампаниями.",
                         ("Продукт", "Код", "Канал", "Предложение", "Начала", "Действия", "Заказы", "Оплаты",
                          "Покупателей", "Впервые", "Повторно"), tuple(channels)))
    if receipts:
        out.append(Table("finance", "Кампании: суммы по валютам", "Marketing API",
                         "Валовые подтверждённые суммы в исходных минимальных единицах; не прибыль и не подтверждённая банковская выплата.",
                         ("Код продукта", "Кампания", "Валюта", "Сумма minor"), tuple(receipts)))
    return out
