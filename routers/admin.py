"""Operator-only administration entry point and legacy aliases."""
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select

from core.templates import render
from portal.db import session_factory
from portal.models import (
    BuilderProject,
    CloudDeployment,
    CloudRailwayBinding,
    GrowthLead,
    Organization,
    SupportTicket,
)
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


@router.get("/fleet", response_class=HTMLResponse)
def bot_fleet(request: Request):
    with session_factory()() as db:
        require_operator(request, db)
        projects = db.execute(
            select(BuilderProject.id, BuilderProject.name, BuilderProject.customer_id)
            .order_by(BuilderProject.updated_at.desc()).limit(200)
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
        metrics = {
            "Builder projects": db.scalar(select(func.count()).select_from(BuilderProject)),
            "Railway bindings": db.scalar(select(func.count()).select_from(CloudRailwayBinding)),
        }
    response = render(
        request, "admin_fleet.html", projects=projects, services=services, metrics=metrics,
    )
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
