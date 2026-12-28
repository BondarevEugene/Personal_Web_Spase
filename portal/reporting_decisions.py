"""Explainable decision brief over verified reports. No AI calls or invented benchmarks."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, timedelta
from decimal import Decimal

from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import aliased

from portal.accounting_register import AccountingBook, AccountingOperation
from portal.accounting_sources import verified_payment
from portal.models import ClientProject, ClientProjectTask, Invoice, PaymentRecord
from portal.project_finance import ProjectFinanceEntry, ProjectFinancePlan
from portal.project_schedule import forecast_context
from portal.reporting_exports import display
from portal.reporting_schema import KYIV, Period, Table, amount

ACTIVE_PROJECTS = ("requested", "planning", "in_progress", "review", "paused")
LEVELS = {"act": "Требует решения", "review": "Проверить", "data": "Нужны данные", "ok": "Наблюдение"}
PRIORITY = {"act": 0, "review": 1, "data": 2, "ok": 3}


@dataclass(frozen=True)
class Decision:
    area: str
    level: str
    title: str
    fact: str
    impact: str
    action: str
    href: str
    source: str


def money(value, unit):
    return f"{display(value)} {unit}"


def pct(n, d):
    return (Decimal(n) * 100 / Decimal(d)).quantize(Decimal("0.1")) if d > 0 else None


def _rows(tables, title):
    return next((t.rows for t in tables if t.title == title), ())


def _count_rows(tables, title):
    return {r[0]: r[1] for r in _rows(tables, title)}


def current_receivables(db, period: Period):
    """Current outstanding pending invoices, never a bank balance or promised cash."""
    now = period.now.astimezone(UTC).replace(tzinfo=None)
    invoice, payment = Invoice, PaymentRecord
    paid = (
        select(payment.invoice_id, payment.org_id, payment.currency, func.sum(payment.amount_minor).label("paid"))
        .where(*verified_payment(), payment.verified_at <= now)
        .group_by(payment.invoice_id, payment.org_id, payment.currency).subquery()
    )
    outstanding = invoice.amount_minor - func.coalesce(paid.c.paid, 0)
    age = case((invoice.due_at.is_(None), "Срок не задан"),
               (invoice.due_at >= now, "Срок не наступил"),
               (invoice.due_at >= now - timedelta(days=30), "До 30 дней"),
               (invoice.due_at >= now - timedelta(days=60), "31–60 дней"),
               (invoice.due_at >= now - timedelta(days=90), "61–90 дней"),
               else_="Свыше 90 дней")
    rows = db.execute(
        select(invoice.currency, age.label("age"), func.count(), func.sum(outstanding))
        .outerjoin(paid, and_(paid.c.invoice_id == invoice.id, paid.c.org_id == invoice.org_id,
                              paid.c.currency == invoice.currency))
        .where(invoice.status == "pending", invoice.created_at <= now,
               invoice.currency.in_(("UAH", "USD", "EUR", "XTR")), outstanding > 0)
        .group_by(invoice.currency, age).order_by(invoice.currency, age)
    ).all()
    return Table("accounting", "Счета к получению — состояние сейчас", "Счета портала / подтверждённые оплаты",
                 "Только текущие pending-счета, независимо от выбранного периода и книги. "
                 "Из суммы счета вычтены совпадающие по организации, счету и валюте подтверждённые оплаты. "
                 "Это ожидаемые поступления, не банковский остаток; внешние счета и обязательства не включены.",
                 ("Валюта", "Срок", "Счетов", "Остаток"), tuple((c, a, n, amount(v, c)) for c, a, n, v in rows))


def project_budgets(db, period: Period):
    """Active projects' lifetime booked actuals vs their current approved/input plan."""
    plan, entry, project = ProjectFinancePlan, ProjectFinanceEntry, ClientProject
    today = period.now.astimezone(KYIV).date()
    actuals = select(entry.project_id,
                     func.sum(case((entry.kind == "revenue", entry.amount_minor), else_=0)).label("income"),
                     func.sum(case((entry.kind != "revenue", entry.amount_minor), else_=0)).label("cost"),
                     func.count().label("entries")).where(entry.occurred_on <= today).group_by(entry.project_id).subquery()
    rows = db.execute(select(project.id, plan.currency, plan.revenue_minor, plan.cost_minor,
                             actuals.c.income, actuals.c.cost, actuals.c.entries)
                      .select_from(project).outerjoin(plan, plan.project_id == project.id)
                      .outerjoin(actuals, actuals.c.project_id == project.id)
                      .where(project.status.in_(ACTIVE_PROJECTS), project.created_at <= period.now.astimezone(
                          UTC).replace(tzinfo=None))
                      .order_by(project.id).limit(251)).all()
    data = []
    for ident, cur, revenue, budget, inc, cost, count in rows[:250]:
        # Do not expose titles/contacts; the operator can open the authorized project queue.
        data.append((ident, cur, amount(revenue, cur) if revenue is not None else None,
                     amount(budget, cur) if budget is not None else None,
                     amount(inc, cur) if count else None, amount(cost, cur) if count else None,
                     amount(cost - budget, cur) if count and budget is not None else None))
    return Table("finance", "Бюджеты открытых проектов — состояние сейчас", "Проектный финансовый план и журнал",
                 "Все зарегистрированные факты до сегодняшней даты, включая сторно; не только выбранный интервал. "
                 "Без плановой базы и объективной оценки выполненного объёма EVM и прогноз полной стоимости не вычисляются. "
                 "Ручная оценка труда отдельно от фактических проводок."
                 + (" Первые 250 проектов." if len(rows) > 250 else ""),
                 ("Проект", "Валюта", "План дохода", "План затрат", "Доход записан", "Затраты записаны", "Превышение"), tuple(data))


def settlement_table(db, period, book_id):
    """Only explicitly linked provider operations; reversals have no related_id."""
    sale, child, reversal = AccountingOperation, aliased(AccountingOperation), aliased(AccountingOperation)
    today = period.now.astimezone(KYIV).date()
    active_child = ~select(reversal.id).where(reversal.reverses_id == child.id).exists()
    linked = (
        select(child.related_id.label("sale_id"), child.book_id, child.currency,
               *(func.sum(case((child.kind == kind, child.amount_minor), else_=0)).label(kind)
                 for kind in ("refund", "fee", "payout")))
        .where(child.related_id.is_not(None), child.reverses_id.is_(None),
               child.kind.in_(("refund", "fee", "payout")), child.occurred_on <= today, active_child)
        .group_by(child.related_id, child.book_id, child.currency).subquery()
    )
    balance = sale.amount_minor - linked.c.refund - linked.c.fee - linked.c.payout
    condition = case((balance > 0, "Остаток к сверке"), (balance < 0, "Выплаты выше расчёта"), else_="Сошлось по реестру")
    rows = db.execute(
        select(AccountingBook.name, sale.currency, condition.label("state"), func.count(), func.sum(balance))
        .join(AccountingBook, AccountingBook.id == sale.book_id)
        .join(linked, and_(linked.c.sale_id == sale.id, linked.c.book_id == sale.book_id,
                           linked.c.currency == sale.currency))
        .where(sale.kind == "sale", sale.reverses_id.is_(None), sale.currency != "XTR",
               sale.occurred_on >= period.first, sale.occurred_on < period.end_day,
               ~select(reversal.id).where(reversal.reverses_id == sale.id).exists(),
               (linked.c.fee > 0) | (linked.c.payout > 0),
               *((sale.book_id == book_id,) if book_id else ()))
        .group_by(sale.book_id, AccountingBook.name, sale.currency, condition)
        .order_by(AccountingBook.name, sale.currency, condition)
    ).all()
    return Table("accounting", "Связанные выплаты и комиссии", "Подтверждающие проводки реестра",
                 "Активные продажи периода с явно связанными комиссией или выплатой. "
                 "Их зарегистрированные возвраты, комиссии и выплаты до текущей даты вычитаются из продажи. "
                 "Сторнированные операции исключены. Не включает наличные без связи, неподписанные выплаты, "
                 "агрегированные выплаты или независимую банковскую выписку; остаток не означает доказанный долг.",
                 ("Книга", "Валюта", "Состояние", "Продаж", "Разница"), tuple(
                     (name, cur, state, count, amount(value, cur)) for name, cur, state, count, value in rows))


def schedule_table(db, period):
    """Reuse the project workbench's dependency-aware forecast, not task-count EVM."""
    today = period.now.astimezone(KYIV).date()
    projects = db.execute(select(ClientProject.id, ClientProject.due_date)
                          .where(ClientProject.status.in_(ACTIVE_PROJECTS))
                          .order_by(ClientProject.due_date.is_(None), ClientProject.due_date, ClientProject.id)
                          .limit(31)).all()
    rows = []
    for ident, due in projects[:30]:
        tasks = db.scalars(select(ClientProjectTask).where(ClientProjectTask.project_id == ident)
                           .order_by(ClientProjectTask.id).limit(201)).all()
        target = due.date() if due else None
        base, forecast_date, delta, base_delta = None, None, None, None
        state = "Нет полного расписания"
        if tasks and len(tasks) <= 200:
            try:
                ctx = forecast_context(db, ident, tasks, today, target)
                forecast = ctx.get("schedule")
                baseline = ctx.get("schedule_baseline")
                if baseline:
                    base = baseline.finish.isoformat()
                if forecast and forecast.finish and not forecast.incomplete and all(row.finish for row in forecast.rows.values()) and not (
                        ctx.get("schedule_level") and forecast.unassigned):
                    forecast_date = forecast.finish.isoformat()
                    delta, base_delta = ctx.get("schedule_delta"), ctx.get("schedule_baseline_delta")
                    state = "Расчёт по введённому плану"
            except (ValueError, TypeError, KeyError, OverflowError):
                state = "План требует проверки"
        rows.append((ident, target.isoformat() if target else None, base, forecast_date, delta, base_delta, state))
    return Table("management", "Прогноз сроков активных проектов", "Календарь проекта / зависимости / базовый план",
                 "Текущий прогноз по введённым длительностям, зависимостям, календарю и оставшимся работам; "
                 "без полного графика дата не вычисляется. Дни отклонения календарные. Не обещание клиенту."
                 + (" Первые 30 активных проектов по сроку; остальные в очереди." if len(projects) > 30 else ""),
                 ("Проект", "Срок", "База", "Расчётный финиш", "К сроку, дней", "К базе, дней", "Состояние"), tuple(rows))


def campaign_finance_table(db, tables, period):
    """Only exact campaign directions and same-currency receipts, no inferred attribution."""
    from portal.marketing_campaigns import (
        NUMEROLOGY_DESTINATION,
        MarketingCampaign,
        cost_per_lead,
    )
    from portal.product_marketing import PRODUCTS, accounting_rows, direction, ratio

    campaign_rows = _rows(tables, "Кампании: наблюдаемые события и покупки")
    gross = {(key, code, currency): minor for key, code, currency, minor in _rows(
        tables, "Кампании: суммы по валютам")}
    if not campaign_rows:
        return None
    product_codes = {title: code for code, title in PRODUCTS.items()}
    registry = {c.product_campaign_code: c.direction for c in db.scalars(
        select(MarketingCampaign).where(MarketingCampaign.destination == NUMEROLOGY_DESTINATION))}
    directions = {}
    for title, code, *_ in campaign_rows:
        key = product_codes[title]
        directions[key, code] = (registry.get(code) if key == "numerology" else None) or direction(key, code)
    ledger = accounting_rows(db, set(directions.values()), period.first, period.last)
    rows = []
    for title, code, channel, offering, starts, actions, orders, paid, buyers, first, repeat in campaign_rows:
        key = product_codes[title]
        costs = [r for r in ledger.get(directions[key, code], ()) if "expense" in r]
        if not costs:
            if starts or paid:
                rows.append((title, code, channel, offering, None, None, None, None, None, None))
            continue
        for row in costs:
            cur, spend = row["currency"], row["expense"]
            unambiguous = sum(r["currency"] == cur for r in costs) == 1
            revenue = gross.get((key, code, cur)) if unambiguous else None
            # CPA per paid order uses source count across currencies, so do
            # not calculate unless the only recorded receipts are in this currency.
            only_currency = {c for k, cd, c in gross if k == key and cd == code} == {cur}
            cpa = cost_per_lead(spend, paid) if unambiguous and only_currency and spend > 0 else None
            roas = ratio(revenue, spend) if unambiguous else None
            rows.append((title, code, channel, offering, row["book"], cur, amount(spend, cur),
                         amount(revenue, cur) if revenue is not None else None,
                         amount(cpa, cur) if cpa is not None else None,
                         Decimal(roas) if roas is not None else None))
    return Table("finance", "Кампании: расходы и отдача", "Реестр / Marketing API",
                 "Расходы по точному коду, без свободного текста. Валовая отдача = поступления / затраты на рекламу в одной валюте "
                 "и одной однозначной книге. Не ROI, не чистая прибыль; возвраты и себестоимость отдельно. "
                 "Расход на оплату только когда источник сообщает суммы в одной совпадающей валюте.",
                 ("Продукт", "Кампания", "Канал", "Предложение", "Книга", "Валюта", "Расход", "Валовые поступления",
                  "Расход на оплату", "Валовая отдача"), tuple(rows[:1500]))


def brief(tables, period: Period, *, finance: bool, book_filtered: bool = False):
    cards = []

    def add(area, level, title, fact, impact, action, href, source):
        cards.append(Decision(area, level, title, fact, impact, action, href, source))

    # Current workflow exceptions, not period-dependent.
    queue = _count_rows(tables, "Операционная очередь — состояние сейчас")
    for key, title, impact, action, href in (
        ("Без ответа 24 ч и более", "Клиенты ждут ответа больше суток", "Задержка обслуживания; это не договорный SLA.",
         "Откройте очередь, ответьте или назначьте ответственного.", "/support/desk"),
        ("Просрочен следующий шаг CRM", "Просрочены контакты по заявкам", "Есть риск потерять уже полученные заявки.",
         "Назначьте ближайший шаг, срок и ответственного.", "/support/growth"),
        ("Проекты с истёкшим сроком", "Проекты вышли за срок", "Срок уже прошёл; прогноз завершения требует календаря задач.",
         "Уточните оставшиеся работы и согласуйте новый срок.", "/support/projects"),
        ("Просроченные задачи", "Незавершённые задачи после срока", "Возможна задержка зависимых работ.",
         "Разберите просроченные задачи и зависимости.", "/support/projects"),
        ("Активные заявки CRM без даты следующего шага", "Заявки без плана следующего контакта",
         "Эти заявки могут остаться без движения.", "Установите следующий шаг и дату.", "/support/growth"),
    ):
        if queue.get(key, 0):
            add("management", "act" if key != "Активные заявки CRM без даты следующего шага" else "review",
                title, f"{queue[key]} · {key.lower()}.", impact, action, href, "Операционная очередь, сейчас")

    for ident, target, baseline, forecast, delta, base_delta, state in _rows(tables, "Прогноз сроков активных проектов"):
        if (delta is not None and delta > 0) or (base_delta is not None and base_delta > 0):
            add("management", "act", "Расчётный срок проекта сдвигается",
                f"Расчётный финиш {forecast}; срок {target or 'не задан'}; базовый план {baseline or 'не закреплён'}."
                + (f" Отставание от срока {delta} дн." if delta is not None and delta > 0 else "")
                + (f" Отставание от базы {base_delta} дн." if base_delta is not None and base_delta > 0 else ""),
                "При сохранении введённых сроков и зависимостей потребуется пересмотр графика.",
                "Проверьте критические работы, оставшиеся длительности и доступность исполнителей.",
                f"/support/projects/{ident}", "Расчёт календаря проекта, сейчас")
        elif forecast is None:
            add("management", "data", "Нет полного прогноза проекта",
                f"Срок {target or 'не задан'}; {state.lower()}.", "Невозможно оценить риск опоздания до наступления срока.",
                "Уточните календарь, зависимости и оставшиеся работы.", f"/support/projects/{ident}", "Календарь проекта")

    cohort = _count_rows(tables, "Когорта заявок CRM: текущие этапы")
    if cohort:
        total = sum(cohort.values())
        won, lost = cohort.get("Выиграна", 0), cohort.get("Без сделки", 0)
        active = sum(cohort.get(k, 0) for k in ("Новая", "На разборе", "Связались", "Квалифицирована"))
        if total:
            conversion = pct(won, won + lost)
            add("management", "review" if active else "ok", "Что происходит с новыми заявками",
                f"Из {total} заявок периода: выиграно {won}, без сделки {lost}, активны {active}."
                + (f" Доля побед среди закрытых: {display(conversion)}%." if conversion is not None else " Нет закрытых сделок."),
                "Это текущий итог одной когорты, не конверсия между этапами и не денежная выручка.",
                "Разберите открытые заявки и причины закрытия без сделки; сравнивайте одинаковые когорты.",
                "/support/growth", "CRM: заявки, созданные за период")
        else:
            add("management", "data", "Нет новых заявок в CRM", "В выбранном периоде не зарегистрировано ни одной заявки.",
                "Нет выборки для оценки воронки; это не доказательство отсутствия посетителей.",
                "Проверьте входящий канал и регистрацию заявки с тестового аккаунта.", "/support/growth", "CRM")

    for name, state, seen, delivered, failed in _rows(tables, "Сигналы двух собственных ботов — состояние сейчас"):
        if state != "Сигнал получен":
            add("technical", "act" if state == "Деградация Telegram" else "data", f"{name}: {state.lower()}",
                f"Последний сигнал: {seen or 'не получен'}.", "Нельзя подтвердить работоспособность бот-сценария по этому сигналу.",
                "Откройте карточку бота, проверьте polling, heartbeat и пробный сценарий.", "/admin/fleet", "Доверенный heartbeat")
        elif failed:
            add("technical", "review", f"{name}: ошибки выдачи PDF",
                f"Экземпляр сообщил {failed} ошибок; выдано {delivered} PDF.",
                "Счётчики накопительные, не доля ошибок за выбранный период.",
                "Проверьте последние ошибки генерации и повторите выдачу на тестовом аккаунте.",
                "/admin/fleet", "Доверенный heartbeat")
    for name, checked, freshness, status, ms, api, railway, _, railfresh in _rows(
            tables, "Веб-продукты · последняя сохранённая проверка"):
        deploy_failed = railfresh == "Недавняя" and railway in {"FAILED", "CRASHED", "failed", "crashed"}
        api_failed = freshness == "Недавняя" and api in {"Недоступен", "Нет доступа", "Некорректный ответ", "Конфликт"}
        if freshness != "Недавняя" or (status is None or status >= 400) or railfresh != "Недавняя" or deploy_failed or api_failed:
            add("technical", "act" if deploy_failed or (freshness == "Недавняя" and status is not None and status >= 500) else "review" if api_failed else "data",
                f"{name}: проверка доступности", f"HTTP {status if status is not None else 'неизвестен'}; {freshness.lower()}; API: {api}; Railway: {railway or 'неизвестно'} ({railfresh.lower()}).",
                "Снимок не измеряет uptime; старый статус нельзя считать текущим отказом.",
                "Обновите диагностику продукта, затем проверьте клиентский маршрут.", "/admin/sites", f"Проверка: {checked or 'нет'}")

    if any(t.section == "technical" for t in tables):
        add("technical", "data", "Надёжность релизов и стоимость обслуживания",
            "Доступны отдельные heartbeat и сохранённые проверки, но нет полной истории уникальных деплоев, запросов и затрат на успешный заказ.",
            "Нельзя рассчитывать DORA, p95 времени ответа, uptime или реальную стоимость инфраструктуры на заказ по текущему снимку.",
            "Проверьте привязки мониторинга и полноту замеров; сопоставляйте расходы с завершёнными заказами из одного периода.",
            "/admin/fleet", "Ограничения SRE / FinOps")

    if finance:
        for name, currency, sales, refunds, expenses, fees, result, tax, payouts, transfers, count in _rows(
                tables, "Результат по книгам и валютам"):
            if count == 0:
                add("finance", "data", f"{name}: нет проводок", "В выбранном периоде книга не содержит операций.",
                    "Нельзя рассчитывать результат бизнеса или остаток денег.", "Сверьте источники и занесите подтверждённые операции.",
                    "/admin/analytics", "Финансовый реестр")
                continue
            net = sales - refunds
            margin = pct(result, net)
            add("finance", "act" if result < 0 else "review", f"{name} · {currency}: результат реестра",
                f"Чистые продажи {money(net, currency)}; расходы и комиссии {money(expenses + fees, currency)}; "
                f"результат до налогов {money(result, currency)}."
                + (f" Маржа записанных операций {display(margin)}%." if margin is not None else ""),
                "Это разница записанных проводок, не полная прибыль и не денежный остаток.",
                "Разберите отрицательные направления и проверьте полноту расходов и расчётов."
                if result < 0 else "Проверьте, все ли прямые, постоянные расходы и возвраты отражены.",
                "/admin/analytics", "Финансовый реестр за период")

        direction_rows = _rows(tables, "Результат по направлениям")
        for name, direction, cur, sales, refunds, costs, fees, result in sorted(direction_rows, key=lambda r: (r[2], r[-1])):
            if result < 0:
                add("finance", "review", f"Отрицательное направление: {direction}",
                    f"{name} · {money(result, cur)} до налогов; затраты и комиссии {money(costs + fees, cur)}.",
                    "Отрицательный результат учтённых операций; возможна неполная классификация доходов.",
                    "Проверьте привязку расходов к продукту, цену и фактическую себестоимость.", "/admin/analytics", "Направления реестра")

        for product, month, paid, tracked, revenue, ai, allocated, full_cost, unit_cost, result, margin in _rows(
                tables, "Экономика продуктов Mini CRM"):
            if result is None or not (paid or tracked or full_cost):
                continue
            add("finance", "review" if result >= 0 else "act", f"{product} · {month}",
                f"Оплат {paid}; заказов с AI-учётом {tracked}; выручка {money(revenue, 'UAH')}; "
                f"результат после распределённых расходов {money(result, 'UAH')}."
                + (f" Учтённые затраты на отслеживаемый заказ {money(unit_cost, 'UAH')}." if unit_cost is not None else ""),
                "Это экономика по методике Mini CRM, не полная фактическая прибыль: учёт AI и распределение расходов могут быть неполными.",
                "Проверьте цену, себестоимость и лимит AI на заказ; не повышайте рекламный бюджет по одному показателю.",
                "/admin/finance", "Подписанный Mini CRM, календарный месяц")
        for product, price, variable, fixed, contribution, orders, revenue in _rows(tables, "Месячные сценарии безубыточности"):
            if contribution is not None and contribution <= 0 and price is not None:
                add("finance", "act", f"{product}: модель цены не покрывает переменные затраты",
                    f"Цена {money(price, 'UAH')}, вклад после переменных затрат {money(contribution, 'UAH')}.",
                    "При указанных параметрах дополнительные продажи не покроют постоянные расходы.",
                    "Проверьте модель себестоимости, настройте цену или уменьшите переменные затраты.", "/admin/finance", "Модель Mini CRM")
            elif orders is not None and contribution is not None and contribution > 0:
                add("finance", "review", f"{product}: план безубыточности",
                    f"При настроенных цене и затратах требуется {display(orders)} продаж за месяц; вклад {money(contribution, 'UAH')} на продажу.",
                    "Модель по введённым параметрам, не прогноз спроса.",
                    "Сопоставьте достижимый объём и реальную стоимость заказа.", "/admin/finance", "Модель Mini CRM")
        for product, code, channel, offering, starts, actions, orders, paid, buyers, first, repeat in _rows(
                tables, "Кампании: наблюдаемые события и покупки"):
            if starts and not paid:
                add("finance", "review", f"{product} · {channel} · {offering}: нет отмеченных оплат",
                    f"Кампания {code}: начал {starts}, заказов {orders}, оплат {paid}.",
                    "Проверить оформление, цену и платежи; события не составляют единую когорту, причина не установлена.",
                    "Проверьте путь по рекламной ссылке до оплаты и расходы кампании.", "/support/growth/performance", "Marketing API")
            elif buyers is not None and buyers > 0 and repeat is not None:
                add("finance", "ok", f"{product} · {channel} · {offering}: повторы",
                    f"Кампания {code}: {repeat} из {buyers} покупателей повторные ({display(pct(repeat, buyers))}%).",
                    "Это состав покупателей кампании, не retention всей клиентской базы.",
                    "Сравните повторные покупки и стоимость привлечения именно этой кампании.", "/support/growth/performance", "Marketing API")
        for product, month, currency, planned, actual, variance in _rows(tables, "Бюджет Mini CRM: план и факт"):
            if actual is not None and planned is not None and actual > planned:
                add("finance", "review", f"{product}: превышен бюджет {month}",
                    f"План {money(planned, currency)}, факт {money(actual, currency)}, сверх плана {money(actual-planned, currency)}.",
                    "Превышение касается зарегистрированных ручных расходов, AI отдельно.",
                    "Уточните причину превышения и пересмотрите оставшиеся статьи.", "/admin/finance", "Mini CRM, бюджет")
        for title, code, channel, offering, book, cur, spend, gross, cpa, roas in _rows(tables, "Кампании: расходы и отдача"):
            if spend is None:
                add("finance", "data", f"{title} · {channel}: нет связанных рекламных затрат",
                    f"Кампания {code}, {offering}.", "Нельзя оценить отдачу рекламы без её стоимости.",
                    "Внесите подтверждённые расходы с точным кодом кампании.", "/support/growth/performance", "Marketing API / реестр")
            elif roas is not None:
                add("finance", "act" if gross < spend else "review", f"{title} · {channel} · {offering}: отдача рекламы",
                    f"Кампания {code}; {book}; расходы {money(spend, cur)}, валовые поступления {money(gross, cur)}; отдача {display(roas)}×.",
                    "Даже валовые поступления ниже затрат на рекламу." if gross < spend else
                    "Валовые поступления покрывают рекламные расходы, но не доказывают прибыльность.",
                    "Проверьте атрибуцию и приостановку/пересмотр бюджета до масштабирования." if gross < spend else
                    "Выведите чистый вклад после себестоимости, комиссий и возвратов перед увеличением бюджета.",
                    "/support/growth/performance", "Точный код кампании, одна валюта и книга")
            elif spend > 0:
                add("finance", "data", f"{title} · {channel}: отдача не определена",
                    f"Кампания {code}: расходы {money(spend, cur)}.",
                    "Нет однозначной совпадающей суммы поступлений в этой валюте/книге.",
                    "Проверьте связанные поступления и распределение затрат.", "/support/growth/performance", "Marketing API / реестр")
        for ident, cur, plan_rev, budget, revenue, cost, variance in _rows(tables, "Бюджеты открытых проектов — состояние сейчас"):
            if variance is not None and variance > 0:
                add("finance", "act", "Проект превысил план затрат", f"План {money(budget, cur)}, факт {money(cost, cur)}; превышение {money(variance, cur)}.",
                    "Записанные затраты уже выше полной плановой суммы, до оценки оставшихся работ.",
                    "Откройте бюджет проекта, уточните остаток работ и согласуйте изменения.", f"/support/projects/{ident}/finance", "Проектный финансовый журнал, сейчас")
        budgets = _rows(tables, "Бюджеты открытых проектов — состояние сейчас")
        if missing := sum(cur is None for _, cur, *_ in budgets):
            add("finance", "data", "Проекты без финансового плана", f"{missing} открытых проектов без заданного бюджета.",
                "Невозможно оценить перерасход.", "Сохраните план доходов и затрат в карточке проекта.", "/support/projects", "Проектные бюджеты")
        for currency, age, count, value in _rows(tables, "Счета к получению — состояние сейчас"):
            if age not in ("Срок не задан", "Срок не наступил"):
                add("accounting", "act", f"Просроченные счета · {currency} · {age}",
                    f"{count} счетов к получению, остаток {money(value, currency)}.",
                    "Эти деньги ещё не подтверждены как полученные; нельзя считать их доступным остатком.",
                    "Сверьте статус счетов и подтверждения оплат, уточните сроки расчётов.", "/admin/analytics", "Счета портала, сейчас")
            elif age == "Срок не задан":
                add("accounting", "data", f"Счета без установленного срока · {currency}", f"{count} счетов, остаток {money(value, currency)}.",
                    "Нельзя определить просрочку.", "Уточните договорный срок оплаты.", "/admin/analytics", "Счета портала, сейчас")
        for currency, state, count, minor, value in _rows(tables, "Сверка подтверждённых платежей портала с реестром"):
            if state != "Импортировано в периоде проводок" and count:
                add("accounting", "review" if state == "Импорт вне периода проводок" else "act", state + " · " + currency,
                    f"{count} подтверждённых оплат" + (f" на {money(value, currency)}." if value is not None else "."),
                    "Нужна сверка источника и реестра; не проводите повторно до проверки.",
                    "Разберите исходные платежи и существующие проводки.", "/admin/analytics", "Платежи портала и реестр")
        for name, currency, state, count, value in _rows(tables, "Связанные выплаты и комиссии"):
            if state != "Сошлось по реестру":
                add("accounting", "review", f"{name}: {state.lower()} · {currency}",
                    f"{count} продаж; не сведено по связанным проводкам {money(value, currency)}.",
                    "Разница может объясняться задержкой выплаты, возвратом, неполным учётом или ошибкой связи. Не банковский долг.",
                    "Сопоставьте подтверждение провайдера, реестр и выписку банка.", "/admin/reports/bank-reconciliation", "Связанные операции реестра")
        for name, month, status, pending, _ in _rows(tables, "Закрытие месяцев и незавершённая сверка"):
            if pending:
                add("accounting", "review", f"{name}: сверка за {month}", f"{pending} активных продаж/возвратов без налоговой отметки.",
                    "Закрытие требует проверки; это не сумма налога.", "Классифицируйте операции и согласуйте с бухгалтером.",
                    "/admin/analytics", "Финансовый реестр")
        if any(t.title == "Финансы Mini CRM" or t.title.startswith("Финансы Mini CRM ·") for t in tables):
            mini = _rows(tables, "Экономика продуктов Mini CRM")
            if not mini:
                add("finance", "data", "Нет сопоставимой экономики продуктов", "Перечень оплат сам по себе не раскрывает себестоимость.",
                    "Нельзя сравнить прибыль меню, книги и карты желаний.",
                    "Выберите календарный месяц/квартал, проверьте Mini CRM и учёт прямых затрат.", "/admin/finance", "Подписанный финансовый API")
        add("accounting", "data", "Кассовый разрыв и сверка банковских выплат",
            "В отчёт не поступают подтверждённые остатки всех счетов, сроки обязательств и банковские выписки.",
            "Нельзя достоверно оценить свободные деньги, сверить выплаты или прогнозировать кассовый разрыв.",
            "Откройте сверку выписок, проверьте остатки; обязательства учитывайте отдельно. Не считайте выручку остатком банка.",
            "/admin/reports/bank-reconciliation", "Граница покрытия источников")
        if book_filtered:
            add("finance", "data", "Глобальные источники вне фильтра книги",
                "Mini CRM, проекты, счета и сверка платежей не относятся к выбранной книге автоматически.",
                "Их суммы нельзя включать в результат выбранной книги.", "Используйте их только для независимой проверки.",
                "/admin/analytics", "Область отчёта")

    # Stable deterministic priority. Limit brief, retain all detailed tables below.
    return sorted(cards, key=lambda c: PRIORITY[c.level])


def decision_table(cards, section):
    return Table(section, "Что требует решения сегодня", "Проверяемые правила OmniFactory",
                 "Факт → последствие или ограничение → действие. Текущие очереди независимы от выбранных дат; "
                 "исторические суммы подписаны источником. Не медицинская, правовая или налоговая консультация.",
                 ("Приоритет", "Вопрос", "Факт", "Значение для бизнеса", "Следующий шаг", "Источник"),
                 tuple((LEVELS[c.level], c.title, c.fact, c.impact, c.action, c.source) for c in cards[:1500]))
