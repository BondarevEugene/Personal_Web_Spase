"""Operator-only administration entry point and legacy aliases."""
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from core.templates import render
from portal import bot_passport as passports
from portal import management_report as management
from portal import numerologics_monitor
from portal import operator_attention as attention
from portal.bot_finance import (
    PERIOD_OPTIONS,
    finance_allowed,
    finance_operator_ids,
    period_from_form,
    read_reports,
    source_configuration,
)
from portal.bot_finance_view import (
    financial_number,
    metric_amount,
    period_label,
    presentation,
)
from portal.db import session_factory
from portal.fleet_direct import menu_graph_ready, menu_receipt
from portal.fleet_direct import observation as direct_fleet_observation
from portal.fleet_gateway import configuration as fleet_configuration
from portal.fleet_gateway import fleet_observations
from portal.growth_admin import ACTIVE_STATUSES, _queue_today
from portal.growth_records import PRIORITIES, priority_order
from portal.managed_bot_graphs import (
    FOOD_MENU,
    SUPPORT_CONFIRMATION,
    food_release_number,
)
from portal.models import (
    BuilderProject,
    CloudDeployment,
    CloudRailwayBinding,
    FleetMembership,
    FleetSwarm,
    GrowthLead,
    Organization,
    SupportTicket,
)
from portal.nexus import is_nexus_owner
from portal.rbac import destinations
from portal.security import issue_csrf, new_csrf_token, verify_csrf
from portal.support_admin import operator_ids, require_operator, require_operator_page
from portal.support_attention import support_reply_queue
from portal.telegram_service import settings as studio_support_settings

router = APIRouter(prefix="/admin", tags=["Administration"])
PREVIEW_LIMIT = 5
BOT_SIGNALS = {
    "Signal stale": "Сигнал устарел",
    "Waiting for first verified signal": "Первый сигнал ещё не получен",
    "Identity mismatch": "Данные бота не совпадают",
    "Not registered": "Бот не зарегистрирован",
    "OmniBotCRM unavailable": "Реестр недоступен",
}


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
@router.get("/dashboard", response_class=HTMLResponse)
def admin_center(request: Request, check_bots: bool = False):
    today = _queue_today()
    with session_factory()() as db:
        operator = require_operator(request, db)
        delegated = getattr(request.state, "omni_delegated_grants", ())
        if delegated:
            response = render(request, "admin_delegated.html", links=destinations(delegated))
            response.headers.update({"Cache-Control": "private, no-store", "X-Robots-Tag": "noindex"})
            return response
        finance_enabled = operator.id.lower() in finance_operator_ids()
        metrics = {
            "Organizations": db.scalar(select(func.count()).select_from(Organization)),
            "Growth leads": db.scalar(select(func.count()).select_from(GrowthLead)),
            "Support tickets": db.scalar(select(func.count()).select_from(SupportTicket)),
        }
        overdue = select(
            GrowthLead.id, GrowthLead.topic, GrowthLead.next_step, GrowthLead.next_step_due, GrowthLead.priority,
        ).where(GrowthLead.status.in_(ACTIVE_STATUSES), GrowthLead.next_step_due < today).subquery()
        ending = select(
            GrowthLead.id, GrowthLead.topic, GrowthLead.deadline, GrowthLead.priority,
            priority_order().label("weight"),
        ).where(GrowthLead.status.in_(ACTIVE_STATUSES), GrowthLead.deadline <= today).subquery()
        waiting = support_reply_queue(operator_ids())
        due_count = db.scalar(select(func.count()).select_from(overdue))
        ending_count = db.scalar(select(func.count()).select_from(ending))
        waiting_count = db.scalar(select(func.count()).select_from(waiting))
        due_rows = db.execute(select(overdue).order_by(overdue.c.next_step_due, overdue.c.id).limit(PREVIEW_LIMIT)).all()
        ending_rows = db.execute(
            select(ending).order_by(ending.c.deadline, ending.c.weight, ending.c.id).limit(PREVIEW_LIMIT),
        ).all()
        support_rows = db.execute(
            select(waiting).order_by(waiting.c.waiting_since, waiting.c.id).limit(PREVIEW_LIMIT),
        ).all()
    fleet_count = 0
    fleet_error = False
    try:
        _, connections = fleet_configuration()
        fleet_count = len(connections)
    except (TypeError, ValueError):
        fleet_error = True
    signals, signal_error = fleet_observations() if check_bots and fleet_count else ([], "")
    response = render(
        request, "admin_center.html", metrics=metrics, due_rows=due_rows, due_count=due_count,
        support_rows=support_rows, waiting_count=waiting_count, fleet_count=fleet_count, fleet_error=fleet_error,
        ending_count=ending_count, ending_rows=ending_rows, priorities=PRIORITIES, today=today,
        finance_enabled=finance_enabled, is_owner=is_nexus_owner(operator), signals=signals, signal_error=bool(signal_error), signals_checked=check_bots, signal_labels=BOT_SIGNALS,
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex"
    return response



@router.get("/attention", response_class=HTMLResponse)
def attention_queue(request: Request, area: str = "", page: int = Query(1, ge=1, le=100000)):
    area = area or "all"
    if area not in attention.AREAS:
        raise HTTPException(422, "Неизвестный раздел очереди")
    with session_factory()() as db:
        user = require_operator(request, db)
        finance_enabled = user.id.lower() in finance_operator_ids()
        work, totals = attention.work_rows(db, today=_queue_today(), ids=operator_ids(), area=area, page=page)
        direct = attention.direct_observation(db)
    bot, bots_known = attention.bot_rows(direct, monitoring=numerologics_monitor.snapshot()) if area in {"all", "bots"} else ([], False)
    delivery, delivery_state = attention.delivery_rows(direct, show=area in {"all", "delivery"})
    order = {"critical": 0, "urgent": 1, "warning": 2}
    rows = sorted(work + bot + delivery, key=lambda row: order[row.severity])
    response = render(
        request, "admin_attention_queue.html", rows=rows, areas=attention.AREAS, area=area, totals=totals,
        page_number=page, more=area in totals and totals[area] > page * attention.PAGE_SIZE,
        bots_known=bots_known, delivery_state=delivery_state, finance_enabled=finance_enabled,
        operator_attention_view=True,
    )
    response.headers.update({"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})
    return response


@router.get("/management", response_class=HTMLResponse)
def management_dashboard(request: Request, days: Literal["7", "30", "90"] = "30"):
    now = datetime.now(UTC)
    window = int(days)
    with session_factory()() as db:
        operator = require_operator(request, db)
        finance_enabled = operator.id.lower() in finance_operator_ids()
        pipeline, outstanding = management.support_metrics(
            db, now=now, days=window, today=_queue_today(), ids=operator_ids(),
        )
    secret = attention.configured_secret()
    food = management.fetch_operations(secret, window, now=now) if secret else None
    money = management.finance_summary(now) if finance_enabled else None
    response = render(
        request, "admin_management.html", finance_enabled=finance_enabled, now=now, days=window,
        windows=management.WINDOWS, pipeline=pipeline, outstanding=outstanding,
        food=food, total=management.totals(food), configured=bool(secret), money=money,
        products=management.PRODUCTS, backlog=management.BACKLOG, incidents=attention.FOOD_LABELS,
        conversion=management.conversion, management_view=True,
    )
    response.headers.update({"Cache-Control": "private, no-store", "Vary": "Cookie", "X-Robots-Tag": "noindex"})
    return response


@router.get("/finance", response_class=HTMLResponse)
def bot_finance(
    request: Request, bucket: str = Query("", max_length=18),
    year: int | None = Query(None, ge=2000, le=2100), bot: str = Query("", max_length=64),
):
    with session_factory()() as db:
        operator = require_operator(request, db)
        delegated = getattr(request.state, "omni_delegated_grants", ())
        if not finance_allowed(request, operator):
            raise HTTPException(403, "Finance access required")
    try:
        period = period_from_form(bucket, year)
    except ValueError:
        raise HTTPException(422, "Выберите допустимый период") from None
    configuration_error = False
    try:
        sources = source_configuration()
    except ValueError:
        configuration_error, sources = True, ()
    selected = tuple(source for source in sources if not bot or source.bot_key == bot)
    if bot and not selected and not configuration_error:
        raise HTTPException(404, "Бот не подключён")
    results = read_reports(selected, period)
    if bot and (delegated or operator.id.lower() not in finance_operator_ids()):
        sources = selected
    response = render(
        request, "admin_finance.html", finance_enabled=True, period=period, period_options=PERIOD_OPTIONS,
        selected_period=f"{period.kind}-{period.index}", sources=sources, selected_bot=bot,
        results=results, configuration_error=configuration_error, report_period_label=period_label(period),
        presentation=presentation, financial_number=financial_number, metric_amount=metric_amount,
    )
    response.headers.update({"Cache-Control": "no-store", "X-Robots-Tag": "noindex", "Vary": "Cookie"})
    return response


@router.get("/fleet", response_class=HTMLResponse)
def bot_fleet(request: Request, page: int = 1, q: str = ""):
    page = max(1, min(page, 100000))
    q = q.strip()[:100]
    with session_factory()() as db:
        operator = require_operator_page(request, db)
        finance_enabled = operator.id.lower() in finance_operator_ids()
        projects = db.execute(
            select(BuilderProject.id, BuilderProject.name, BuilderProject.customer_id, FleetSwarm.name.label("swarm_name"))
            .outerjoin(FleetMembership, FleetMembership.project_id == BuilderProject.id)
            .outerjoin(FleetSwarm, FleetSwarm.id == FleetMembership.swarm_id)
            .where(BuilderProject.name.icontains(q, autoescape=True))
            .order_by(BuilderProject.updated_at.desc(), BuilderProject.id).offset((page - 1) * 50).limit(51)
        ).all()
        services = db.execute(
            select(
                CloudDeployment.name,
                CloudRailwayBinding.customer_id,
                CloudRailwayBinding.service_id,
                CloudRailwayBinding.last_provider_status,
                CloudRailwayBinding.last_checked_at,
            ).join(
                CloudDeployment,
                (CloudDeployment.id == CloudRailwayBinding.deployment_id)
                & (CloudDeployment.customer_id == CloudRailwayBinding.customer_id),
            ).order_by(CloudRailwayBinding.created_at.desc()).limit(200)
        ).all()
        direct = direct_fleet_observation(db)
        food_graph_ready = bool(direct and direct.telegram_id and menu_graph_ready(db, routes=True))
        active = food_release_number(db) if direct and direct.telegram_id else 0
        receipt = menu_receipt(db, active) if direct and direct.telegram_id else None
        metrics = {
            "Проекты конструктора": db.scalar(select(func.count()).select_from(BuilderProject)),
            "Привязки Railway": db.scalar(select(func.count()).select_from(CloudRailwayBinding)),
        }
    bots, fleet_message = fleet_observations()
    studio = SUPPORT_CONFIRMATION
    monitoring = numerologics_monitor.snapshot()
    observed = [bot for bot in bots if not (direct and (bot.key == direct.key
                or bot.username.casefold() == direct.username.casefold()))]
    if monitoring.state != "unconfigured":
        observed = [bot for bot in observed if bot.key.casefold() != numerologics_monitor.BOT_KEY
                    and bot.username.casefold().lstrip("@") != numerologics_monitor.BOT_KEY]
    if direct and fleet_message == "OmniBotCRM gateway is not connected.":
        fleet_message = ""
    response = render(
        request, "admin_fleet.html", projects=projects[:50], services=services, metrics=metrics,
        page_number=page, q=q, has_next=len(projects) > 50, observed=observed, fleet_message=fleet_message,
        bot_statuses=BOT_SIGNALS, direct=direct, studio=studio, studio_ready=all(studio_support_settings()),
        food_monitor=direct, numerologics_monitor=monitoring,
        food_graph=FOOD_MENU, food_graph_ready=food_graph_ready, food_active=active, food_receipt=receipt,
        finance_enabled=finance_enabled, stars_owner=is_nexus_owner(operator) and finance_enabled,
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex"
    return response


def _passport_response(request, **context):
    response = render(request, "admin_bot_passport.html", **context)
    response.headers.update({"Cache-Control": "private, no-store", "X-Robots-Tag": "noindex", "Vary": "Cookie"})
    return response


@router.get("/fleet/{bot_key}/passport", response_class=HTMLResponse)
def owned_bot_passport(request: Request, bot_key: str):
    with session_factory()() as db:
        operator = require_operator_page(request, db)
        if bot_key not in (FOOD_MENU.bot, SUPPORT_CONFIRMATION.bot):
            raise HTTPException(404, "Паспорт бота не найден")
        food = bot_key == FOOD_MENU.bot
        identity = passports.owned_identity(db, food=food)
    return _passport_response(
        request, food=food, identity=identity, bot=identity["observation"],
        username=identity["binding"].username, support_ready=all(studio_support_settings()) if not food else False,
        telemetry=passports.food_telemetry() if food else None,
        statuses=BOT_SIGNALS, finance_enabled=operator.id.lower() in finance_operator_ids(),
        stars_owner=is_nexus_owner(operator) and operator.id.lower() in finance_operator_ids(),
    )


@router.get("/fleet/observed/{bot_key}/passport", response_class=HTMLResponse)
def observed_bot_passport(request: Request, bot_key: str):
    with session_factory()() as db:
        operator = require_operator(request, db)
    if not passports.is_observed_key(bot_key):
        raise HTTPException(404, "Паспорт бота не найден")
    observations, warning = fleet_observations()
    bot = next((observation for observation in observations if observation.key == bot_key), None)
    if bot is None:
        raise HTTPException(503 if warning and not observations else 404, "Наблюдаемый бот недоступен")
    return _passport_response(
        request, identity=None, bot=bot, username=bot.username, statuses=BOT_SIGNALS,
        finance_enabled=operator.id.lower() in finance_operator_ids(),
    )


@router.get("/swarms", response_class=HTMLResponse)
def swarms(request: Request):
    with session_factory()() as db:
        require_operator(request, db)
        groups = db.scalars(select(FleetSwarm).order_by(FleetSwarm.name)).all()
        projects = db.execute(
            select(BuilderProject.id, BuilderProject.name, FleetMembership.swarm_id)
            .outerjoin(FleetMembership, FleetMembership.project_id == BuilderProject.id)
            .order_by(BuilderProject.name).limit(200)
        ).all()
    token = new_csrf_token()
    response = render(request, "admin_swarms.html", groups=groups, projects=projects, csrf_token=token)
    issue_csrf(response, request, token)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex"
    return response


@router.post("/swarms/create")
def create_swarm(request: Request, name: str = Form(...), csrf_token: str = Form(...)):
    with session_factory()() as db:
        require_operator(request, db)
        verify_csrf(request, csrf_token)
        name = name.strip()
        if not 1 <= len(name) <= 100:
            raise HTTPException(422, "Invalid swarm name")
        db.add(FleetSwarm(name=name))
        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(409, "Swarm name already exists") from exc
    return RedirectResponse("/admin/swarms", status_code=303)


@router.post("/swarms/assign")
def assign_swarm(request: Request, project_id: str = Form(...),
                 swarm_id: str = Form(""), csrf_token: str = Form(...)):
    with session_factory()() as db:
        require_operator(request, db)
        verify_csrf(request, csrf_token)
        project = db.scalar(select(BuilderProject).where(
            BuilderProject.id == project_id).with_for_update())
        if project is None:
            raise HTTPException(404, "Project not found")
        if swarm_id and db.get(FleetSwarm, swarm_id) is None:
            raise HTTPException(404, "Swarm not found")
        member = db.get(FleetMembership, project_id)
        if swarm_id:
            if member is None:
                db.add(FleetMembership(project_id=project_id, swarm_id=swarm_id))
            else:
                member.swarm_id = swarm_id
        elif member is not None:
            db.delete(member)
        db.commit()
    return RedirectResponse("/admin/swarms", status_code=303)


DESTINATIONS = {
    "/projects": "/projects",
    "/builder": "/architect",
    "/robotization": "/automation/studio",
    "/techkillers": "/techkillers",
}


@router.get("/{path:path}", include_in_schema=False)
async def legacy_admin_alias(path: str):
    path = "/" + path.strip("/") if path else "/"
    target = DESTINATIONS.get(path)
    if target is None:
        return RedirectResponse("/bots/lab", status_code=307)
    return RedirectResponse(target, status_code=307)
