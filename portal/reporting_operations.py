"""Bounded, local, privacy-preserving operations and technical reporting.

Event counts are from persisted timestamps. Statuses are current observations;
we deliberately do not reconstruct historical statuses or uptime from them.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import case, func, select

from portal import control_releases, fleet_direct, mobile_releases, numerologics_monitor
from portal.bot_lab_runtime_signal import FRESH_FOR
from portal.db import lead_intake_configured
from portal.models import (
    BotSecurityAudit,
    ClientProject,
    ClientProjectEvent,
    ClientProjectTask,
    ClientProjectTimeEntry,
    CloudProvisionEvent,
    CloudProvisionJob,
    CloudRailwayBinding,
    CloudRailwayCheck,
    CloudReleaseReview,
    CloudRuntimeSignal,
    Customer,
    GrowthLead,
    GrowthLeadProject,
    GrowthLeadRecord,
    RegistrationEvent,
    SupportEvent,
    SupportTicket,
)
from portal.platform_roles import PlatformRole, PlatformRoleEvent, config_ids
from portal.reporting_schema import KYIV, Period, Table
from portal.support_attention import support_reply_queue
from portal.telegram_service_models import TelegramCase

LEAD_STATUS = {
    "new": "Новая", "review": "На разборе", "contacted": "Связались",
    "qualified": "Квалифицирована", "won": "Выиграна", "lost": "Без сделки",
}
PROJECT_STATUS = {
    "requested": "Новый запрос", "planning": "Планирование", "in_progress": "В разработке",
    "review": "Ожидает приёмки", "accepted": "Принят клиентом", "paused": "Приостановлен",
    "cancelled": "Отменён",
}
SUPPORT_STATUS = {
    "new": "Новая", "review": "На рассмотрении", "approved": "Согласована", "in_progress": "В работе",
    "waiting_customer": "Ожидает клиента", "resolved": "Решена", "closed": "Закрыта",
}
TASK_STATUS = {"planned": "Запланирована", "in_progress": "В работе", "completed": "Завершена"}
PROVISION_STATUS = {"awaiting_review": "Ожидает проверки", "queued": "В очереди", "running": "В работе",
                    "simulated": "Симуляция завершена", "failed": "Ошибка", "cancelled": "Отменена"}
PROVISION_EVENTS = {
    "queued": "Поставлена в очередь", "claimed": "Зарезервирована обработчиком",
    "manifest_verified": "Манифест проверен", "provider_preflight": "Предварительная проверка",
    "budget_not_quoted": "Стоимость провайдера не подтверждена", "secrets_not_injected": "Без передачи секретов",
    "simulation_complete": "Симуляция завершена", "validation_failed": "Ошибка валидации",
    "worker_timeout": "Превышено время выполнения", "cancelled": "Отменена",
}
RAILWAY_CHECKS = {
    "deployed": "Развёртывание успешно", "failed": "Ошибка развёртывания", "crashed": "Сбой приложения",
    "in_progress": "Операция выполняется", "approval_needed": "Требуется подтверждение",
    "removed": "Удалено", "sleeping": "Спящий сервис", "skipped": "Пропущено",
    "no_deployment": "Нет развёртывания", "provider_unavailable": "Провайдер недоступен", "unknown": "Неизвестно",
}
PROJECT_EVENTS = {
    "request": "Запрос проекта", "status": "Изменение статуса", "acceptance": "Приёмка клиентом",
    "revision_requested": "Запрошена доработка", "assignment": "Назначение исполнителя",
    "milestone": "Изменение этапа", "task": "Задача: создание / изменение", "worklog": "Запись трудозатрат",
    "project_calendar": "Изменение календаря", "project_baseline": "Фиксация базового плана",
    "task_schedule": "Уточнение графика", "project_message": "Сообщение по проекту", "document": "Документ",
    "document_approval": "Согласование документа", "specification_revision_requested": "Доработка спецификации",
    "attachment": "Вложение",
}
BOT_AUDIT = {
    "credential_added": "Добавлена учётная запись бота", "credential_rotated": "Заменены реквизиты",
    "credential_deleted": "Удалены реквизиты", "telegram_verified": "Telegram подтверждён",
    "telegram_verification_failed": "Telegram не подтверждён", "invitation_created": "Создано приглашение",
    "invitation_accepted": "Приглашение принято", "invitation_cancelled": "Приглашение отменено",
    "access_revoked": "Доступ отозван", "release_review_requested": "Запрошена проверка релиза",
    "release_review_cancelled": "Проверка релиза отменена",
}
ROLE_AUDIT = {
    "grant": "Предоставлена роль", "revoke": "Отозвана роль", "invite": "Создано приглашение",
    "mail": "Событие доставки приглашения", "cancel": "Приглашение отменено", "accepted": "Приглашение принято",
    "account-data-review": "Проверка запроса данных аккаунта",
}
RELEASE_OPERATIONS = {"stage": "Кандидат проверен и зарегистрирован", "publish": "Опубликован",
                      "withdraw": "Отозван", "discard": "Кандидат снят"}


def _count(db, model, *conditions):
    return int(db.scalar(select(func.count()).select_from(model).where(*conditions)) or 0)


def _sum(db, model, column, *conditions):
    return int(db.scalar(select(func.coalesce(func.sum(column), 0)).select_from(model).where(*conditions)) or 0)


def _interval(column, start, end):
    return column >= start, column < end


def _comparison(period):
    duration = period.end_utc - period.start_utc
    return ((period.start_utc, period.end_utc), (period.start_utc - duration, period.start_utc))


def _comparison_basis(period):
    previous, current = _comparison(period)[1], _comparison(period)[0]
    fmt = "%d.%m.%Y %H:%M:%S"
    return (f"Интервалы UTC [начало, конец): текущий {current[0]:{fmt}} — {current[1]:{fmt}}; "
            f"предыдущий равной длительности {previous[0]:{fmt}} — {previous[1]:{fmt}}. "
            "Статусы когорт — текущие, не исторические.")


def _group_counts(db, model, column, labels, *conditions):
    """Only fixed labels leave this layer, including a bounded unknown bucket.

    Group the SQL expression, not raw codes (which may contain injected text).
    A fixed conditional aggregate avoids loading all distinct unknown values.
    """
    predicates = [func.count().filter(column == key) for key in labels]
    values = db.execute(select(*predicates, func.count()).select_from(model).where(*conditions)).one()
    counts = tuple(int(value) for value in values[:-1])
    return counts + (int(values[-1]) - sum(counts),)


def _compare_groups(db, period, *, section, title, source, basis, model, timestamp, column, labels,
                    conditions=()):
    values = [_group_counts(db, model, column, labels, *_interval(timestamp, start, end), *conditions)
              for start, end in _comparison(period)]
    names = (*labels.values(), "Другой / неизвестный (без детализации)")
    rows = tuple((name, current, previous, current - previous)
                 for name, current, previous in zip(names, *values, strict=True))
    return Table(section, title, source, basis + " " + _comparison_basis(period),
                 ("Категория", "Период", "Предыдущий", "Изменение"), rows)


def management_tables(db, period: Period) -> list[Table]:
    """Local CRM management reports; no paid, remote or private individual records."""
    now = period.now.astimezone(UTC).replace(tzinfo=None)
    today = period.now.astimezone(KYIV).date()

    def activity(start, end):
        return (
            _count(db, RegistrationEvent, *_interval(RegistrationEvent.created_at, start, end)),
            _count(db, Customer, *_interval(Customer.created_at, start, end)),
            _count(db, GrowthLead, *_interval(GrowthLead.created_at, start, end)),
            _count(db, GrowthLeadProject, *_interval(GrowthLeadProject.created_at, start, end)),
            _count(db, ClientProject, *_interval(ClientProject.created_at, start, end)),
            _count(db, SupportTicket, *_interval(SupportTicket.created_at, start, end)),
            _count(db, ClientProjectTask, *_interval(ClientProjectTask.created_at, start, end)),
            _sum(db, ClientProjectTimeEntry, ClientProjectTimeEntry.minutes,
                 *_interval(ClientProjectTimeEntry.created_at, start, end)),
        )

    current, previous = [activity(*bounds) for bounds in _comparison(period)]
    names = ("События регистрации", "Созданные аккаунты", "Новые заявки CRM", "Подтверждённые передачи в проект",
             "Созданные клиентские проекты", "Новые обращения поддержки", "Созданные задачи", "Трудозатраты, минуты")
    overview = Table("management", "Динамика операционной деятельности", "CRM / кабинет / журнал трудозатрат",
                     "События и записи по дате создания; показатели не складываются: например, событие регистрации "
                     "и аккаунт могут относиться к одному действию. " + _comparison_basis(period),
                     ("Показатель", "Период", "Предыдущий", "Изменение"),
                     tuple((name, a, b, a - b) for name, a, b in zip(names, current, previous, strict=True)))
    tables = [overview]
    for title, source, model, labels in (
        ("Когорта заявок CRM: текущие этапы", "Рост / CRM", GrowthLead, LEAD_STATUS),
        ("Когорта клиентских проектов: текущие статусы", "Клиентский кабинет", ClientProject, PROJECT_STATUS),
        ("Когорта поддержки: текущие статусы", "Служба поддержки", SupportTicket, SUPPORT_STATUS),
        ("Когорта задач: текущие статусы", "Планирование проектов", ClientProjectTask, TASK_STATUS),
    ):
        tables.append(_compare_groups(db, period, section="management", title=title, source=source,
                                      basis="Включены только записи, созданные за соответствующий интервал.",
                                      model=model, timestamp=model.created_at, column=model.status, labels=labels))
    tables.extend((
        _compare_groups(db, period, section="management", title="Фактические изменения в поддержке",
                        source="Журнал событий поддержки", basis="Считаются зарегистрированные переходы состояния, не заявки; повторное открытие / закрытие даёт новые события.",
                        model=SupportEvent, timestamp=SupportEvent.created_at, column=SupportEvent.new_status,
                        labels=SUPPORT_STATUS),
        _compare_groups(db, period, section="management", title="Фактические события по проектам",
                        source="Журнал событий проектов", basis="Типы событий; не подтверждение того, что работа завершена, кроме отдельно записанной приёмки.",
                        model=ClientProjectEvent, timestamp=ClientProjectEvent.created_at,
                        column=ClientProjectEvent.event_type, labels=PROJECT_EVENTS),
    ))
    # Current snapshot of real workflows; not the state at the historic end date.
    operators = config_ids("support") | set(db.scalars(select(PlatformRole.user_id).where(PlatformRole.role == "support")))
    waiting = support_reply_queue(operators)
    unanswered, overdue_replies = db.execute(select(
        func.count(), func.count().filter(waiting.c.waiting_since <= now - timedelta(hours=24)),
    ).select_from(waiting).where(waiting.c.waiting_since <= now)).one()
    lead_active = GrowthLead.status.in_(("new", "review", "contacted", "qualified"))
    project_active = ClientProject.status.in_(("requested", "planning", "in_progress", "review", "paused"))
    task_active = ClientProjectTask.status.in_(("planned", "in_progress"))
    support_open = SupportTicket.status.in_(("new", "review", "approved", "in_progress", "waiting_customer"))
    start, end = period.start_utc, period.end_utc
    # Telegram case classification can be used without retrieving identity, messages or raw IDs.
    leads_via_telegram = int(db.scalar(select(func.count()).select_from(GrowthLead).join(
        TelegramCase, TelegramCase.lead_id == GrowthLead.id).where(*_interval(GrowthLead.created_at, start, end))) or 0)
    tickets_via_telegram = int(db.scalar(select(func.count()).select_from(SupportTicket).join(
        TelegramCase, TelegramCase.ticket_id == SupportTicket.id).where(*_interval(SupportTicket.created_at, start, end))) or 0)
    events = _count(db, GrowthLeadRecord, GrowthLeadRecord.kind == "event", *_interval(GrowthLeadRecord.created_at, start, end))
    tables.append(Table("management", "Каналы и зарегистрированная история CRM", "CRM / Telegram case / журнал заявки",
                        "Записи за выбранный интервал. Telegram — подмножество заявок и обращений, а не новые обращения. "
                        "История CRM содержит разные события; не извлекаем этапы из свободного текста.",
                        ("Показатель", "Количество"), (("Заявки с Telegram-кейсом", leads_via_telegram),
                        ("Обращения с Telegram-кейсом", tickets_via_telegram), ("События CRM (все типы)", events))))
    rows = (
        ("Активные заявки CRM", _count(db, GrowthLead, lead_active, GrowthLead.created_at <= now)),
        ("Просрочен следующий шаг CRM", _count(db, GrowthLead, lead_active, GrowthLead.created_at <= now,
                                               GrowthLead.next_step_due < today)),
        ("Активные заявки CRM без даты следующего шага", _count(db, GrowthLead, lead_active, GrowthLead.created_at <= now,
                                                                 GrowthLead.next_step_due.is_(None))),
        ("Открытые клиентские проекты", _count(db, ClientProject, project_active, ClientProject.created_at <= now)),
        ("Проекты с истёкшим сроком", _count(db, ClientProject, project_active, ClientProject.created_at <= now,
                                             ClientProject.due_date < now)),
        ("Открытые задачи", _count(db, ClientProjectTask, task_active, ClientProjectTask.created_at <= now)),
        ("Просроченные задачи", _count(db, ClientProjectTask, task_active, ClientProjectTask.created_at <= now,
                                        ClientProjectTask.due_on < now)),
        ("Открытые обращения поддержки", _count(db, SupportTicket, support_open, SupportTicket.created_at <= now)),
        ("Ожидают ответ оператора", int(unanswered)),
        ("Без ответа 24 ч и более", int(overdue_replies)),
        ("Активные аккаунты", _count(db, Customer, Customer.is_active.is_(True), Customer.created_at <= now)),
    )
    tables.append(Table("management", "Операционная очередь — состояние сейчас", "CRM / проекты / действующая очередь поддержки",
                        f"Текущий снимок {period.now.astimezone(UTC):%d.%m.%Y %H:%M:%S} UTC, независимо от выбранного периода. "
                        "Просрочка CRM: дата ранее сегодняшней по Киеву. Для проекта/задачи — время срока ранее снимка. "
                        "Очередь поддержки использует фактическое направление последнего ответа; это не договорный SLA.",
                        ("Показатель", "Количество"), rows))
    return tables


def _runtime_rows(db, now):
    binding = CloudRailwayBinding
    signal = CloudRuntimeSignal
    # One signal per currently linked binding. No token/identity/provider IDs returned.
    state = case(
        (signal.binding_id.is_(None), "disabled"),
        (signal.last_seen_at.is_(None), "waiting"),
        (signal.last_seen_at > now, "unknown"),
        (signal.last_seen_at <= now - FRESH_FOR, "stale"),
        (signal.reported_state == "ready", "ready"),
        (signal.reported_state == "degraded", "degraded"),
        else_="unknown",
    )
    mapping = {"ready": "Свежий: готов", "degraded": "Свежий: деградация", "stale": "Сигнал устарел",
               "waiting": "Первый сигнал не получен", "disabled": "Проверка не настроена", "unknown": "Неизвестный сигнал"}
    counts = db.execute(select(*(func.count().filter(state == key) for key in mapping)).select_from(binding)
                        .outerjoin(signal, signal.binding_id == binding.id).where(binding.created_at <= now)).one()
    return tuple((label, int(value)) for label, value in zip(mapping.values(), counts, strict=True))


def _fleet_rows(db, now):
    aware_now = now.replace(tzinfo=UTC)
    stamp = int(aware_now.timestamp())
    food_status, food_seen = "Не настроен", None
    if fleet_direct.configured_secret():
        if not lead_intake_configured():
            food_status = "Хранилище недоступно"
        else:
            epoch = db.scalar(select(fleet_direct.signals.c.observed_epoch).where(
                fleet_direct.signals.c.bot_key == fleet_direct.BOT_KEY))
            if epoch is None:
                food_status = "Первый сигнал не получен"
            elif not 0 <= epoch <= stamp:
                food_status = "Некорректное время сигнала"
            else:
                food_seen = datetime.fromtimestamp(epoch, UTC).strftime("%d.%m.%Y %H:%M:%S UTC")
                food_status = ("Сигнал устарел" if stamp - epoch > fleet_direct.STALE_AFTER.total_seconds()
                               else "Сигнал получен")
    num_status, num_seen, delivered, failed = "Не настроен", None, None, None
    config = numerologics_monitor.configuration()
    if config:
        if not lead_intake_configured():
            num_status = "Хранилище недоступно"
        else:
            inst = numerologics_monitor.Instance
            row = db.execute(select(inst.received_epoch, inst.polling_ok, inst.pdf_delivered, inst.pdf_failed)
                             .where(inst.active_slot == 1, inst.telegram_id == config[1])).one_or_none()
            if row is None:
                num_status = "Первый сигнал не получен"
            elif not 0 <= row.received_epoch <= stamp:
                num_status = "Некорректное время сигнала"
            else:
                num_seen = datetime.fromtimestamp(row.received_epoch, UTC).strftime("%d.%m.%Y %H:%M:%S UTC")
                num_status = ("Сигнал устарел" if stamp - row.received_epoch >= numerologics_monitor.STALE_AFTER_SECONDS
                              else "Сигнал получен" if row.polling_ok else "Деградация Telegram")
                delivered, failed = row.pdf_delivered, row.pdf_failed
    return (("Food_Porn", food_status, food_seen, None, None),
            ("NumerologicsBot", num_status, num_seen, delivered, failed))


def technical_tables(db, period: Period, *, include_cloud: bool = False) -> list[Table]:
    """Exact local record periods plus explicitly separate current signal snapshots."""
    now = period.now.astimezone(UTC).replace(tzinfo=None)
    tables = []
    for title, source, basis, model, timestamp, column, labels in (
        ("Сохранённые проверки Railway", "Журнал локальных проверок Railway BYOC",
         "Только сохранённые проверки вручную привязанных сервисов: хранятся последние 30 на привязку. Это не полный мониторинг Railway, не число уникальных отказов и не uptime.",
         CloudRailwayCheck, CloudRailwayCheck.checked_at, CloudRailwayCheck.code, RAILWAY_CHECKS),
        ("Когорта задач подготовки облака: текущий статус", "Локальная очередь provisioning",
         "Записи созданы в интервале; состояние текущее. Dry-run — симуляция, а не фактическое развёртывание.",
         CloudProvisionJob, CloudProvisionJob.created_at, CloudProvisionJob.status, PROVISION_STATUS),
        ("События подготовки облака", "Журнал provisioning",
         "Фактические записи жизненного цикла dry-run; несколько событий могут относиться к одной задаче. Событие не подтверждает оплату или запуск сервиса.",
         CloudProvisionEvent, CloudProvisionEvent.created_at, CloudProvisionEvent.code, PROVISION_EVENTS),
        ("GEN-OS Android: действия с релизами", "Mobile Release Studio",
         "Регистрируемые операции по дате записи в журнале; публикация или отзыв не означают установку на устройство.",
         mobile_releases.MobileReleaseAudit, mobile_releases.MobileReleaseAudit.created_at,
         mobile_releases.MobileReleaseAudit.operation, RELEASE_OPERATIONS),
        ("OmniFactory Control Android: действия с релизами", "Control Release Studio",
         "Регистрируемые операции по дате записи в журнале; публикация или отзыв не означают установку на устройство.",
         control_releases.MobileReleaseAudit, control_releases.MobileReleaseAudit.created_at,
         control_releases.MobileReleaseAudit.operation, RELEASE_OPERATIONS),
        ("Действия безопасности ботов", "Структурированный аудит безопасности ботов",
         "Только события журнала в интервале, без владельцев, идентификаторов, реквизитов или текста. Это не число атак.",
         BotSecurityAudit, BotSecurityAudit.created_at, BotSecurityAudit.event, BOT_AUDIT),
        ("Действия администрирования и прав доступа", "Журнал ролей платформы",
         "Только события с временем записи, без субъекта и исполнителя. Прочие административные события объединены без детализации.",
         PlatformRoleEvent, PlatformRoleEvent.occurred_at, PlatformRoleEvent.action, ROLE_AUDIT),
    ):
        if not include_cloud and model in {CloudRailwayCheck, CloudProvisionJob, CloudProvisionEvent, BotSecurityAudit, PlatformRoleEvent}:
            continue
        tables.append(_compare_groups(db, period, section="technical", title=title, source=source, basis=basis,
                                      model=model, timestamp=timestamp, column=column, labels=labels))
    if include_cloud:
        current, previous = _comparison(period)
        rows = []
        for label, model, timestamp in (
            ("Созданные проверенные привязки Railway", CloudRailwayBinding, CloudRailwayBinding.created_at),
            ("Запрошенные проверки облачного релиза", CloudReleaseReview, CloudReleaseReview.created_at),
            ("Отменённые проверки облачного релиза", CloudReleaseReview, CloudReleaseReview.cancelled_at),
        ):
            a = _count(db, model, *_interval(timestamp, *current))
            b = _count(db, model, *_interval(timestamp, *previous))
            rows.append((label, a, b, a - b))
        tables.append(Table("technical", "Привязки и проверки релизов облака", "Локальные привязки и проверки релизов",
                            "Даты сохранённых записей; отмены по собственному времени, удалённые привязки не восстанавливаются. "
                            "Проверка релиза не является фактом публикации. " + _comparison_basis(period),
                            ("Показатель", "Период", "Предыдущий", "Изменение"), tuple(rows)))
        tables.append(Table("technical", "Сигналы приложений на привязках — состояние сейчас", "Локальные CloudRuntimeSignal",
                            f"Текущий снимок {period.now.astimezone(UTC):%d.%m.%Y %H:%M:%S} UTC; свежесть 5 минут. "
                            "Один последний сигнал на привязку. Неизвестно, что происходило между сигналами; это не uptime.",
                            ("Состояние", "Привязок"), _runtime_rows(db, now)))
    else:
        tables.append(Table("technical", "Ограничение клиентского облака и аудита", "Уровень доступа",
                            "Совокупные данные клиентских облачных сервисов, подготовка облачных релизов и "
                            "аудит безопасности доступны только владельцу платформы. Данные не запрашивались.",
                            ("Область", "Доступ"), (("Клиентское облако и аудит безопасности", None),)))
    tables.append(Table("technical", "Сигналы двух собственных ботов — состояние сейчас",
                        "Локальный heartbeat Food_Porn и Numerology monitor",
                        "Только последние доверенные локальные сигналы, независимые от периода. Счётчики PDF у NumerologicsBot "
                        "накоплены активным экземпляром и могут обнуляться при его смене; не отчёт за выбранный интервал. "
                        "Другие сервисы, общая доступность, ресурсы и инциденты провайдера здесь не измеряются; внешних запросов нет.",
                        ("Бот", "Состояние", "Последний сигнал", "PDF выдано экземпляром", "Сбоев PDF экземпляра"),
                        _fleet_rows(db, now)))
    return tables
