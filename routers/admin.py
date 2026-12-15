"""Operator-only administration entry point and legacy aliases."""
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from core.templates import render
from portal.db import session_factory
from portal.fleet_gateway import fleet_observations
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
from portal.security import issue_csrf, new_csrf_token, verify_csrf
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
def bot_fleet(request: Request, page: int = 1, q: str = ""):
    page = max(1, min(page, 100000))
    q = q.strip()[:100]
    with session_factory()() as db:
        require_operator(request, db)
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
        metrics = {
            "Builder projects": db.scalar(select(func.count()).select_from(BuilderProject)),
            "Railway bindings": db.scalar(select(func.count()).select_from(CloudRailwayBinding)),
        }
    bots, fleet_message = fleet_observations()
    response = render(
        request, "admin_fleet.html", projects=projects[:50], services=services, metrics=metrics,
        page_number=page, q=q, has_next=len(projects) > 50, bots=bots, fleet_message=fleet_message,
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex"
    return response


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
