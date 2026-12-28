"""The production report read model uses migrated data, exact dates and allowlisted aggregates."""
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from test_creative_content_studio import db_ready  # noqa: F401

from portal import control_releases, fleet_direct, mobile_releases, numerologics_monitor
from portal.db import session_factory
from portal.models import (
    BotSecurityAudit,
    BuilderProject,
    ClientProject,
    ClientProjectEvent,
    ClientProjectTask,
    ClientProjectTimeEntry,
    CloudDeployment,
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
    Organization,
    RegistrationEvent,
    SupportEvent,
    SupportMessage,
    SupportTicket,
)
from portal.platform_roles import PlatformRole, PlatformRoleEvent
from portal.reporting_operations import management_tables, technical_tables
from portal.reporting_schema import Period
from portal.telegram_service_models import TelegramCase

PERIOD = Period(date(2026, 12, 11), date(2026, 12, 12), datetime(2026, 12, 20, 12, tzinfo=UTC))
PRIVATE = "private-sensitive-fixture"
STAMP = PERIOD.start_utc
NOW = PERIOD.now.replace(tzinfo=None)


def _actors(db):
    org = Organization(name=PRIVATE, created_at=STAMP - timedelta(days=5))
    db.add(org)
    db.flush()
    owner = Customer(org_id=org.id, username="secretclient", email="client@example.invalid", display_name=PRIVATE,
                     password_hash=PRIVATE, created_at=STAMP)
    operator = Customer(org_id=org.id, username="secretoperator", email="operator@example.invalid", display_name=PRIVATE,
                        password_hash=PRIVATE, created_at=STAMP - timedelta(days=1))
    db.add_all([owner, operator])
    db.flush()
    db.add(PlatformRole(user_id=operator.id, role="support"))
    return org, owner, operator


def _table(tables, prefix):
    picked = [table for table in tables if table.title.startswith(prefix)]
    assert len(picked) == 1, (prefix, [table.title for table in tables])
    return picked[0]


def _row(tables, prefix, label):
    return next(row[1:] for row in _table(tables, prefix).rows if row[0] == label)


def _private(tables, owner, org):
    text = repr(tables)
    for secret in (PRIVATE, owner.id, org.id, "client@example.invalid", "operator@example.invalid", "secretclient"):
        assert secret not in text


def test_management_exact_dates_real_event_vs_current_status_and_privacy(db_ready, monkeypatch): # noqa: F811
    monkeypatch.delenv("OMNI_SUPPORT_OPERATOR_IDS", raising=False)
    with session_factory()() as db:
        org, owner, operator = _actors(db)
        db.add(RegistrationEvent(customer_id=owner.id, org_id=org.id, source=PRIVATE, created_at=STAMP))
        leads = [GrowthLead(name=PRIVATE, contact="client@example.invalid", topic=PRIVATE, message=PRIVATE,
                            status=status, created_at=created, next_step_due=date(2026, 12, 19),
                            next_step=PRIVATE)
                 for status, created in (("won", STAMP), ("qualified", STAMP - timedelta(seconds=1)),
                                         (PRIVATE, STAMP + timedelta(seconds=1)),
                                         ("new", PERIOD.end_utc))]
        project = ClientProject(org_id=org.id, created_by_id=owner.id, title=PRIVATE, brief=PRIVATE,
                                status="accepted", created_at=STAMP)
        task_project = ClientProject(org_id=org.id, created_by_id=owner.id, title=PRIVATE, brief=PRIVATE,
                                     status="in_progress", due_date=NOW - timedelta(hours=1), created_at=STAMP)
        ticket = SupportTicket(org_id=org.id, created_by_id=owner.id, subject=PRIVATE, description=PRIVATE,
                               category="question", status="waiting_customer", created_at=STAMP)
        answered = SupportTicket(org_id=org.id, created_by_id=owner.id, subject=PRIVATE, description=PRIVATE,
                                 category="question", status="new", created_at=STAMP)
        db.add_all([*leads, project, task_project, ticket, answered])
        db.flush()
        task = ClientProjectTask(project_id=task_project.id, title=PRIVATE, status="in_progress", created_at=STAMP,
                                 due_on=NOW - timedelta(days=1))
        db.add(task)
        db.flush()
        db.add_all([
            GrowthLeadProject(lead_id=leads[0].id, project_id=project.id, actor_id=operator.id, created_at=STAMP),
            GrowthLeadRecord(lead_id=leads[0].id, actor_id=operator.id, kind="event", label=PRIVATE, created_at=STAMP),
            ClientProjectEvent(project_id=project.id, actor_id=owner.id, event_type="acceptance", summary=PRIVATE,
                               created_at=STAMP),
            ClientProjectEvent(project_id=project.id, actor_id=owner.id, event_type=PRIVATE, summary=PRIVATE,
                               created_at=STAMP),
            ClientProjectTimeEntry(task_id=task.id, actor_id=operator.id, minutes=47, note=PRIVATE, created_at=STAMP),
            ClientProjectTimeEntry(task_id=task.id, actor_id=operator.id, minutes=31, note=PRIVATE, created_at=PERIOD.end_utc),
            SupportEvent(ticket_id=ticket.id, actor_id=operator.id, old_status="review", new_status="waiting_customer",
                         comment=PRIVATE, created_at=STAMP + timedelta(hours=1)),
            SupportEvent(ticket_id=ticket.id, actor_id=operator.id, old_status="review", new_status="resolved",
                         comment=PRIVATE, created_at=STAMP + timedelta(hours=2)),
            SupportMessage(ticket_id=ticket.id, author_id=owner.id, body=PRIVATE, created_at=STAMP + timedelta(hours=3)),
            SupportMessage(ticket_id=answered.id, author_id=operator.id, body=PRIVATE, created_at=STAMP + timedelta(hours=4)),
            TelegramCase(chat_id="123456", bot_id="567890", lead_id=leads[0].id, kind="lead", phone=PRIVATE,
                         email="client@example.invalid", created_at=STAMP),
        ])
        db.commit()
        tables = management_tables(db, PERIOD)
        assert _row(tables, "Динамика", "Новые заявки CRM") == (2, 1, 1)
        assert _row(tables, "Динамика", "Созданные аккаунты") == (1, 1, 0)
        assert _row(tables, "Динамика", "События регистрации") == (1, 0, 1)
        assert _row(tables, "Динамика", "Трудозатраты, минуты") == (47, 0, 47)
        assert _row(tables, "Когорта заявок", "Выиграна") == (1, 0, 1)
        assert _row(tables, "Когорта заявок", "Другой / неизвестный (без детализации)") == (1, 0, 1)
        assert _row(tables, "Когорта поддержки", "Решена") == (0, 0, 0)
        assert _row(tables, "Фактические изменения", "Решена") == (1, 0, 1)
        assert _row(tables, "Фактические события", "Приёмка клиентом") == (1, 0, 1)
        assert _row(tables, "Каналы", "Заявки с Telegram-кейсом") == (1,)
        assert _row(tables, "Операционная очередь", "Ожидают ответ оператора") == (1,)
        assert _row(tables, "Операционная очередь", "Без ответа 24 ч и более") == (1,)
        assert _row(tables, "Операционная очередь", "Просрочен следующий шаг CRM") == (2,)
        assert _row(tables, "Операционная очередь", "Просроченные задачи") == (1,)
        assert _row(tables, "Операционная очередь", "Проекты с истёкшим сроком") == (1,)
        _private(tables, owner, org)


def test_technical_exact_dates_snapshots_unknown_and_no_remote_calls(db_ready, monkeypatch): # noqa: F811
    monkeypatch.setattr(fleet_direct, "configured_secret", lambda: "f" * 64)
    monkeypatch.setattr(numerologics_monitor, "configuration", lambda: ("t" * 32, 98765))
    monkeypatch.delenv("RAILWAY_ENVIRONMENT_ID", raising=False)
    with session_factory()() as db:
        org, owner, operator = _actors(db)
        bot = BuilderProject(customer_id=owner.id, name=PRIVATE, scenario_json="{}", created_at=STAMP)
        plans = [CloudDeployment(customer_id=owner.id, name=PRIVATE, provider="railway", mode="byoc",
                                 manifest_json="{}", manifest_sha256=PRIVATE, created_at=STAMP)
                 for _ in range(4)]
        db.add_all([bot, *plans])
        db.flush()
        bindings = [CloudRailwayBinding(deployment_id=plan.id, customer_id=owner.id, project_id=PRIVATE,
                                         service_id=PRIVATE, environment_id=PRIVATE, verified_at=STAMP,
                                         created_at=STAMP) for plan in plans]
        job = CloudProvisionJob(customer_id=owner.id, deployment_id=plans[0].id, request_key="sample-key",
                                manifest_sha256=PRIVATE, manifest_snapshot="{}", status="simulated", created_at=STAMP)
        db.add_all([*bindings, job])
        db.flush()
        for binding, last_seen, reported in ((bindings[0], NOW - timedelta(seconds=10), "ready"),
                                             (bindings[1], NOW - timedelta(minutes=6), "degraded"),
                                             (bindings[2], NOW + timedelta(minutes=1), "ready")):
            db.add(CloudRuntimeSignal(binding_id=binding.id, token_digest=PRIVATE, issued_at=STAMP,
                                      last_seen_at=last_seen, reported_state=reported))
        db.add_all([
            CloudRailwayCheck(binding_id=bindings[0].id, checked_at=STAMP, code="failed"),
            CloudRailwayCheck(binding_id=bindings[0].id, checked_at=STAMP - timedelta(seconds=1), code="failed"),
            CloudRailwayCheck(binding_id=bindings[0].id, checked_at=PERIOD.end_utc, code="failed"),
            CloudRailwayCheck(binding_id=bindings[0].id, checked_at=STAMP, code=PRIVATE),
            CloudProvisionEvent(job_id=job.id, code="simulation_complete", message=PRIVATE, created_at=STAMP),
            BotSecurityAudit(project_id=bot.id, actor_id=operator.id, event="credential_rotated", created_at=STAMP),
            BotSecurityAudit(project_id=bot.id, actor_id=operator.id, event=PRIVATE, created_at=STAMP),
            PlatformRoleEvent(actor_id=operator.id, subject=PRIVATE, action="grant", role="support", occurred_at=STAMP),
            PlatformRoleEvent(actor_id=operator.id, subject=PRIVATE, action=PRIVATE, role="support", occurred_at=STAMP),
            CloudReleaseReview(owner_id=owner.id, bot_project_id=bot.id, cloud_plan_id=plans[0].id,
                               request_key="sample-review", artifact_image=PRIVATE, plan_hash=PRIVATE,
                               credential_fingerprint=PRIVATE, revision_hash=PRIVATE, review_hash=PRIVATE,
                               budget_cap_usd=3, status="cancelled", expires_at=NOW, created_at=STAMP - timedelta(seconds=1),
                               cancelled_at=STAMP),
            mobile_releases.MobileReleaseAudit(operation="publish", version_code=20, revision=20, result="published",
                                                actor=PRIVATE, created_at=STAMP),
            control_releases.MobileReleaseAudit(operation="withdraw", version_code=20, revision=20, result="withdrawn",
                                                 actor=PRIVATE, created_at=STAMP),
            numerologics_monitor.Instance(instance_id="a" * 32, active_slot=1, telegram_id=98765,
                                           sequence=3, polling_ok=False, pdf_delivered=13, pdf_failed=2,
                                           received_epoch=int(PERIOD.now.timestamp()) - 20),
        ])
        db.execute(fleet_direct.signals.insert().values(bot_key="food_porn", telegram_bot_id=56789,
                                                        observed_epoch=int(PERIOD.now.timestamp()) - 20))
        db.commit()
        tables = technical_tables(db, PERIOD, include_cloud=True)
        assert _row(tables, "Сохранённые проверки", "Ошибка развёртывания") == (1, 1, 0)
        assert _row(tables, "Сохранённые проверки", "Другой / неизвестный (без детализации)") == (1, 0, 1)
        assert _row(tables, "События подготовки", "Симуляция завершена") == (1, 0, 1)
        assert _row(tables, "GEN-OS Android", "Опубликован") == (1, 0, 1)
        assert _row(tables, "OmniFactory Control Android", "Отозван") == (1, 0, 1)
        assert _row(tables, "Привязки и проверки", "Запрошенные проверки облачного релиза") == (0, 1, -1)
        assert _row(tables, "Привязки и проверки", "Отменённые проверки облачного релиза") == (1, 0, 1)
        assert _row(tables, "Сигналы приложений", "Свежий: готов") == (1,)
        assert _row(tables, "Сигналы приложений", "Сигнал устарел") == (1,)
        assert _row(tables, "Сигналы приложений", "Неизвестный сигнал") == (1,)
        assert _row(tables, "Сигналы приложений", "Проверка не настроена") == (1,)
        assert _row(tables, "Сигналы двух", "Food_Porn")[0] == "Сигнал получен"
        num = _row(tables, "Сигналы двух", "NumerologicsBot")
        assert num[0] == "Деградация Telegram" and num[2:] == (13, 2)
        assert "98765" not in repr(tables) and "56789" not in repr(tables)
        _private(tables, owner, org)
        # Removing credentials invalidates the report without reusing stale local identity data.
        monkeypatch.setattr(fleet_direct, "configured_secret", lambda: "")
        monkeypatch.setattr(numerologics_monitor, "configuration", lambda: None)
        restricted = technical_tables(db, PERIOD)
        assert not any(t.title.startswith(("Сохранённые проверки", "События подготовки", "Действия безопасности",
                                           "Действия администрирования", "Сигналы приложений")) for t in restricted)
        assert _row(restricted, "Ограничение клиентского", "Клиентское облако и аудит безопасности") == (None,)
        assert _row(restricted, "GEN-OS Android", "Опубликован") == (1, 0, 1)
        unknown = technical_tables(db, PERIOD, include_cloud=True)
        assert _row(unknown, "Сигналы двух", "Food_Porn") == ("Не настроен", None, None, None)
        assert _row(unknown, "Сигналы двух", "NumerologicsBot") == ("Не настроен", None, None, None)
        assert db.scalar(select(CloudProvisionJob.status).where(CloudProvisionJob.id == job.id)) == "simulated"
