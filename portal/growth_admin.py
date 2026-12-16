"""Protected Growth CRM pipeline for explicitly allowlisted platform operators."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import case, func, or_, select, update
from sqlalchemy.orm import defer

from omni_site.inquiry_context import PUBLIC_SOURCES
from portal.db import session_factory
from portal.growth_navigation import (
    ATTENTION_FILTERS,
    attention_context,
    attention_return_url,
)
from portal.growth_project_handoff import project_handoff_context
from portal.growth_project_handoff import router as project_handoff_router
from portal.growth_records import PRIORITIES, add_event, card_records, priority_order
from portal.growth_records import router as records_router
from portal.models import GrowthLead, utcnow
from portal.routes import form_page
from portal.security import verify_csrf
from portal.support_admin import require_operator
from portal.telegram_diagnostics import check_studio_telegram

router = APIRouter(prefix="/support/growth", tags=["Growth CRM"])
router.include_router(records_router)
router.include_router(project_handoff_router)
STATUSES = ("new", "review", "contacted", "qualified", "won", "lost")
STATUS_NAMES = dict(zip(STATUSES, (
    "Новые", "На разборе", "Связались", "В работе", "Выиграны", "Закрыты без сделки",
), strict=True))
BOARD_LIMIT = 16
PAGE_SIZE = 30
ACTIVE_STATUSES = STATUSES[:-2]
DUE_NAMES = {"today": "На сегодня", "late": "Просрочено", "unscheduled": "Без следующего шага"}
_QUEUE_ZONE = ZoneInfo("Europe/Kyiv")


def _queue_today() -> date:
    return datetime.now(_QUEUE_ZONE).date()


def _growth_redirect(
    view: str, result: str, q: str, status: str, overdue: bool, page: int, due: str, anchor: str = "",
    focus_lead: str = "", stage_anchor: str = "", return_context: dict[str, str] | None = None,
):
    params = {"view": "list" if view == "list" else "board", "result": result}
    if q:
        params["q"] = q
    if overdue:
        params["overdue"] = "true"
    if view == "list" and status in STATUSES:
        params["status"] = status
    if view == "list" and page > 1:
        params["page"] = str(page)
    if due in DUE_NAMES:
        params["due"] = due
    if focus_lead:
        params["lead"] = focus_lead
        params.update(return_context or {})
    suffix = f"#lead-{quote(anchor, safe='')}" if anchor else ""
    if not suffix and view == "board" and stage_anchor in STATUSES:
        suffix = f"#stage-{stage_anchor}"
    return RedirectResponse("/support/growth?" + urlencode(params) + suffix, status_code=303)


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
def growth_inbox(
    request: Request, status: str = "", view: str = "", q: str = Query("", max_length=120),
    page: int = Query(1, ge=1, le=100000), overdue: bool = False, result: str = "", due: str = "",
    lead: str = Query("", max_length=36),
    ending: bool = False,
):
    status = status if status in STATUSES else ""
    view = "list" if view == "list" or (status and view != "board") else "board"
    due = due if due in DUE_NAMES else ""
    return_context = attention_context(request.query_params) if lead else {}
    if lead:
        view, status, q, overdue, due, page = "list", "", "", False, "", 1
        ending = False
    if ending:
        view = "list"
    today = _queue_today()
    active = GrowthLead.status.in_(ACTIVE_STATUSES)
    next_due = GrowthLead.next_step_due
    due_rules = {"today": next_due == today, "late": next_due < today, "unscheduled": next_due.is_(None)}
    cutoff = utcnow() - timedelta(hours=24)
    order = (GrowthLead.created_at.desc(), GrowthLead.id.desc())
    urgency = (
        case((GrowthLead.deadline <= today, 0), (next_due <= today, 1), else_=2),
        case((GrowthLead.deadline <= today, GrowthLead.deadline), (next_due <= today, next_due), else_=None),
        priority_order(),
    )
    q = q.strip()
    with session_factory()() as db:
        operator = require_operator(request, db)
        waiting = db.scalar(select(func.count()).select_from(GrowthLead).where(
            GrowthLead.status == "new", GrowthLead.created_at <= cutoff,
        ))
        due_counts = db.execute(
            select(*(func.count(case((condition, 1))).label(key) for key, condition in due_rules.items()))
            .select_from(GrowthLead).where(active),
        ).one()._mapping
        volume = func.count()
        sources = db.execute(select(GrowthLead.utm_source, volume).group_by(
            GrowthLead.utm_source,
        ).order_by(volume.desc(), GrowthLead.utm_source).limit(8)).all()
        query = select(GrowthLead)
        if lead:
            query = query.where(GrowthLead.id == lead)
        if q:
            query = query.where(or_(*(
                col.icontains(q, autoescape=True)
                for col in (GrowthLead.name, GrowthLead.contact, GrowthLead.topic)
            )))
        if status:
            query = query.where(GrowthLead.status == status)
        if overdue:
            query = query.where(GrowthLead.status == "new", GrowthLead.created_at <= cutoff)
        if due:
            query = query.where(active, due_rules[due])
        if ending:
            query = query.where(active, GrowthLead.deadline <= today)
        groups = {}
        group_totals = {}
        rows = []
        total = 0
        cards_query = query if lead else query.options(defer(GrowthLead.contact), defer(GrowthLead.message))
        if view == "board":
            group_totals = dict(db.execute(
                query.with_only_columns(GrowthLead.status, func.count()).group_by(GrowthLead.status),
            ).all())
            for key in STATUSES:
                lane_order = (GrowthLead.created_at, GrowthLead.id) if key == "new" else order
                if key in ACTIVE_STATUSES:
                    lane_order = (*urgency, *lane_order)
                groups[key] = db.scalars(
                    cards_query.where(GrowthLead.status == key)
                    .order_by(*lane_order)
                    .limit(BOARD_LIMIT),
                ).all() if group_totals.get(key) else []
        else:
            total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
            list_order = (*urgency, *order)
            rows = db.scalars(
                cards_query.order_by(*list_order).offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE),
            ).all()

        def inbox_url(**changes):
            params = {
                "view": view, "status": status, "q": q, "overdue": "true" if overdue else "", "due": due,
                "lead": lead, "ending": "true" if ending else "",
            }
            params.update(changes)
            return "/support/growth?" + urlencode({key: value for key, value in params.items() if value})

        visible = rows if view == "list" else [lead for lane in groups.values() for lead in lane]
        waiting_ids = {
            lead.id for lead in visible
            if lead.status == "new" and lead.created_at <= cutoff
        }
        materials, history = card_records(db, lead) if lead and rows else ([], [])
        response = form_page(
            request, "growth_inbox.html", user=operator, leads=rows, groups=groups, group_totals=group_totals,
            public_sources=PUBLIC_SOURCES,
            statuses=STATUSES, status_names=STATUS_NAMES, view=view, sources=sources,
            filter_status=status, q=q, waiting=waiting, waiting_ids=waiting_ids, overdue=overdue,
            page=page, total=total, has_next=page * PAGE_SIZE < total, inbox_url=inbox_url, result=result,
            today=today, due=due, due_names=DUE_NAMES, due_counts=due_counts, active_statuses=ACTIVE_STATUSES,
            focus_lead=lead, materials=materials, history=history, priorities=PRIORITIES, ending=ending,
            attention_back=attention_return_url(return_context),
            attention_query=("?" + urlencode(return_context)) if return_context else "",
            **(project_handoff_context(db, lead) if lead and rows else {}),
        )
        response.headers["X-Robots-Tag"] = "noindex"
        response.headers["Cache-Control"] = "no-store"
        return response


_ATTENTION_PAGE_SIZE = 25


@router.get("/attention", response_class=HTMLResponse)
def growth_attention(
    request: Request, kind: str = Query("all", max_length=16),
    page: int = Query(1, ge=1, le=100000), result: str = Query("", max_length=24),
    edit: str = Query("", max_length=36),
):
    kind = kind if kind in ATTENTION_FILTERS else "all"
    today = _queue_today()
    now = utcnow()
    deadline = GrowthLead.deadline
    step_due = GrowthLead.next_step_due
    conditions = {
        "deadline": deadline <= today,
        "step": step_due <= today,
        "new": (GrowthLead.status == "new") & (GrowthLead.created_at <= now - timedelta(hours=24)),
        "unplanned": (
            (GrowthLead.status != "new") & step_due.is_(None)
            & (GrowthLead.updated_at <= now - timedelta(hours=48))
        ),
    }
    conditions = {"all": or_(*conditions.values()), **conditions}
    active = GrowthLead.status.in_(ACTIVE_STATUSES)
    severity = case(
        (deadline < today, 0), (step_due < today, 1),
        (deadline == today, 2), (step_due == today, 3),
        (conditions["new"], 4), else_=5,
    )
    relevant_date = case(
        (severity.in_((0, 2)), deadline),
        (severity.in_((1, 3)), step_due),
        else_=None,
    )
    with session_factory()() as db:
        operator = require_operator(request, db)
        counts = db.execute(
            select(*(func.count(case((condition, 1))).label(key) for key, condition in conditions.items()))
            .select_from(GrowthLead).where(active),
        ).one()._mapping
        total = counts[kind]
        last_page = max(1, (total + _ATTENTION_PAGE_SIZE - 1) // _ATTENTION_PAGE_SIZE)
        page = min(page, last_page)
        # Project only what the queue displays. Contacts and request text stay in the private card.
        rows = db.execute(
            select(
                GrowthLead.id, GrowthLead.name, GrowthLead.topic, GrowthLead.status, GrowthLead.priority,
                deadline, step_due, GrowthLead.next_step, GrowthLead.updated_at,
                *(condition.label(f"flag_{key}") for key, condition in conditions.items() if key != "all"),
            ).where(active, conditions[kind]).order_by(
                severity, relevant_date, priority_order(), GrowthLead.created_at, GrowthLead.id,
            ).offset((page - 1) * _ATTENTION_PAGE_SIZE).limit(_ATTENTION_PAGE_SIZE),
        ).all() if total else []
        response = form_page(
            request, "growth_attention.html", user=operator, attention_view=True,
            filters=ATTENTION_FILTERS, kind=kind, counts=counts, rows=rows, page=page,
            last_page=last_page, today=today, priorities=PRIORITIES, status_names=STATUS_NAMES,
            result=result, edit=edit,
        )
    response.headers["X-Robots-Tag"] = "noindex"
    return response


@router.post("/telegram-check", response_class=HTMLResponse)
def growth_telegram_check(request: Request, csrf_token: str = Form("")):
    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        operator = require_operator(request, db)
    response = form_page(
        request, "growth_telegram_check.html", user=operator, result=check_studio_telegram(),
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex"
    return response


@router.post("/{lead_id}/status")
def update_growth_status(request: Request, lead_id: str,
                         csrf_token: str = Form(""), status: str = Form(""),
                         expected_status: str = Form(""), view: str = Form("board"),
                         q: str = Form("", max_length=120), filter_status: str = Form(""),
                         overdue: bool = Form(False), page: int = Form(1, ge=1, le=100000),
                         due: str = Form(""), focus_lead: str = Form("", max_length=36),
                         mobile_board: bool = Form(False)):
    verify_csrf(request, csrf_token)
    if status not in STATUSES or (expected_status and expected_status not in STATUSES):
        raise HTTPException(422, "Invalid status")
    result = "saved"
    with session_factory()() as db:
        operator = require_operator(request, db)
        lead = db.get(GrowthLead, lead_id)
        if lead is None:
            raise HTTPException(404, "Lead not found")
        previous = expected_status or lead.status
        if status != previous:
            changed = db.execute(update(GrowthLead).where(
                GrowthLead.id == lead_id, GrowthLead.status == previous,
            ).values(status=status, updated_at=utcnow()))
            if not changed.rowcount:
                result = "conflict"
            else:
                add_event(db, lead_id, operator.id, f"Этап: {STATUS_NAMES.get(previous, previous)} → {STATUS_NAMES[status]}")
        elif lead.status != previous:
            result = "conflict"
        actual_status = status if result == "saved" else lead.status
        db.commit()
    return _growth_redirect(
        view, result, q, filter_status, overdue, page, due, focus_lead=lead_id if focus_lead else "",
        stage_anchor=actual_status if mobile_board and not focus_lead else "",
        return_context=attention_context(request.query_params),
    )


@router.post("/{lead_id}/next-step")
def update_growth_next_step(
    request: Request, lead_id: str, csrf_token: str = Form(""),
    next_step: str = Form("", max_length=240), next_step_due: str = Form("", max_length=10),
    expected_update: str = Form("", max_length=32), intent: str = Form("save"),
    view: str = Form("board"), q: str = Form("", max_length=120), filter_status: str = Form(""),
    overdue: bool = Form(False), page: int = Form(1, ge=1, le=100000), due: str = Form(""),
    focus_lead: str = Form("", max_length=36), attention_kind: str = Form("", max_length=16),
):
    verify_csrf(request, csrf_token)
    target = lead_id if focus_lead else ""

    def redirect(result: str):
        if attention_kind in ATTENTION_FILTERS:
            params = {"kind": attention_kind, "page": str(page), "result": result}
            if result == "step_invalid":
                params["edit"] = lead_id
            return RedirectResponse("/support/growth/attention?" + urlencode(params), status_code=303)
        return _growth_redirect(
            view, result, q, filter_status, overdue, page, due, lead_id, target,
            return_context=attention_context(request.query_params),
        )

    with session_factory()() as db:
        operator = require_operator(request, db)
        lead = db.get(GrowthLead, lead_id)
        if lead is None:
            raise HTTPException(404, "Lead not found")
        description = next_step.strip()
        deadline = None
        if intent == "save":
            try:
                deadline = date.fromisoformat(next_step_due)
            except ValueError:
                deadline = None
            if not description or not deadline or deadline.isoformat() != next_step_due or "\x00" in description:
                return redirect("step_invalid")
        elif intent != "done":
            raise HTTPException(422, "Invalid action")

        if (
            lead.status not in ACTIVE_STATUSES or expected_update != lead.updated_at.isoformat()
            or (intent == "done" and not lead.next_step)
        ):
            return redirect("step_conflict")
        changed = db.execute(update(GrowthLead).where(
            GrowthLead.id == lead_id, GrowthLead.updated_at == lead.updated_at,
            GrowthLead.status.in_(ACTIVE_STATUSES),
        ).values(
            next_step=description if intent == "save" else None,
            next_step_due=deadline, updated_at=utcnow(),
        ))
        result = ("step_saved" if intent == "save" else "step_done") if changed.rowcount else "step_conflict"
        if changed.rowcount:
            add_event(db, lead_id, operator.id, "Следующий шаг сохранён" if intent == "save" else "Шаг выполнен")
        db.commit()
    return redirect(result)
