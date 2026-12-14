"""Operator-only administration entry point and legacy aliases."""
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select

from core.templates import render
from portal.db import session_factory
from portal.models import GrowthLead, Organization, SupportTicket
from portal.support_admin import require_operator

router = APIRouter(prefix="/admin", tags=["Administration"])


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
@router.get("/dashboard", response_class=HTMLResponse)
def admin_center(request: Request):
    with session_factory()() as db:
        require_operator(request, db)
        metrics = {
            "Organizations": db.scalar(select(func.count()).select_from(Organization)),
            "Growth leads": db.scalar(select(func.count()).select_from(GrowthLead)),
            "Support tickets": db.scalar(select(func.count()).select_from(SupportTicket)),
        }
    response = render(request, "admin_center.html", metrics=metrics)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex"
    return response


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
