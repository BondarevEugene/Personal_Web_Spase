"""Protected Growth CRM pipeline for explicitly allowlisted platform operators."""
from __future__ import annotations

from datetime import timedelta
from urllib.parse import urlencode

from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, or_, select, update

from portal.db import session_factory
from portal.models import GrowthLead, utcnow
from portal.routes import form_page
from portal.security import verify_csrf
from portal.support_admin import require_operator
from portal.telegram_diagnostics import check_studio_telegram

router = APIRouter(prefix="/support/growth", tags=["Growth CRM"])
STATUSES = ("new", "review", "contacted", "qualified", "won", "lost")
STATUS_NAMES = dict(zip(STATUSES, (
    "Новые", "На разборе", "Связались", "В работе", "Выиграны", "Закрыты без сделки",
), strict=True))
BOARD_LIMIT = 16
PAGE_SIZE = 30


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
def growth_inbox(
    request: Request, status: str = "", view: str = "", q: str = Query("", max_length=120),
    page: int = Query(1, ge=1, le=100000), overdue: bool = False, result: str = "",
):
    status = status if status in STATUSES else ""
    view = "list" if view == "list" or (status and view != "board") else "board"
    cutoff = utcnow() - timedelta(hours=24)
    order = (GrowthLead.created_at.desc(), GrowthLead.id.desc())
    q = q.strip()
    with session_factory()() as db:
        operator = require_operator(request, db)
        counts = dict(db.execute(
            select(GrowthLead.status, func.count()).group_by(GrowthLead.status),
        ).all())
        waiting = db.scalar(select(func.count()).select_from(GrowthLead).where(
            GrowthLead.status == "new", GrowthLead.created_at <= cutoff,
        ))
        volume = func.count()
        sources = db.execute(select(GrowthLead.utm_source, volume).group_by(
            GrowthLead.utm_source,
        ).order_by(volume.desc(), GrowthLead.utm_source).limit(8)).all()
        query = select(GrowthLead)
        if q:
            query = query.where(or_(*(
                col.icontains(q, autoescape=True)
                for col in (GrowthLead.name, GrowthLead.contact, GrowthLead.topic)
            )))
        if status:
            query = query.where(GrowthLead.status == status)
        if overdue:
            query = query.where(GrowthLead.status == "new", GrowthLead.created_at <= cutoff)
        groups = {}
        group_totals = {}
        rows = []
        total = 0
        if view == "board":
            group_totals = dict(db.execute(
                query.with_only_columns(GrowthLead.status, func.count()).group_by(GrowthLead.status),
            ).all())
            for key in STATUSES:
                groups[key] = db.scalars(
                    query.where(GrowthLead.status == key)
                    .order_by(*(order if key != "new" else (GrowthLead.created_at, GrowthLead.id)))
                    .limit(BOARD_LIMIT),
                ).all() if group_totals.get(key) else []
        else:
            total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
            rows = db.scalars(query.order_by(*order).offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE)).all()

        def inbox_url(**changes):
            params = {"view": view, "status": status, "q": q, "overdue": "true" if overdue else ""}
            params.update(changes)
            return "/support/growth?" + urlencode({key: value for key, value in params.items() if value})

        visible = rows if view == "list" else [lead for lane in groups.values() for lead in lane]
        waiting_ids = {
            lead.id for lead in visible
            if lead.status == "new" and lead.created_at <= cutoff
        }
        response = form_page(
            request, "growth_inbox.html", user=operator, leads=rows, groups=groups, group_totals=group_totals,
            counts=counts, statuses=STATUSES, status_names=STATUS_NAMES, view=view, sources=sources,
            filter_status=status, q=q, waiting=waiting, waiting_ids=waiting_ids, overdue=overdue,
            page=page, total=total, has_next=page * PAGE_SIZE < total, inbox_url=inbox_url, result=result,
        )
        response.headers["X-Robots-Tag"] = "noindex"
        response.headers["Cache-Control"] = "no-store"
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
                         overdue: bool = Form(False), page: int = Form(1, ge=1, le=100000)):
    verify_csrf(request, csrf_token)
    if status not in STATUSES or (expected_status and expected_status not in STATUSES):
        raise HTTPException(422, "Invalid status")
    result = "saved"
    with session_factory()() as db:
        require_operator(request, db)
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
        elif lead.status != previous:
            result = "conflict"
        db.commit()
    params = {"view": "list" if view == "list" else "board", "result": result}
    if q:
        params["q"] = q
    if overdue:
        params["overdue"] = "true"
    if view == "list" and filter_status in STATUSES:
        params["status"] = filter_status
    if view == "list" and page > 1:
        params["page"] = str(page)
    return RedirectResponse("/support/growth?" + urlencode(params), status_code=303)
