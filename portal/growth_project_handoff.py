"""Explicit, operator-only handoff of a Growth lead to a client organization."""

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from portal.db import session_factory
from portal.growth_records import add_event, require_lead
from portal.models import (
    ClientProject,
    ClientProjectEvent,
    Customer,
    GrowthLeadProject,
    Organization,
    utcnow,
)
from portal.security import verify_csrf
from portal.support_admin import require_operator

router = APIRouter()


def available_organizations():
    """Only organizations that can already open their client portal."""
    has_active_customer = select(Customer.id).where(
        Customer.org_id == Organization.id, Customer.is_active.is_(True),
    ).exists()
    return select(Organization).where(has_active_customer)


def project_handoff_context(db, lead_id: str):
    link = db.get(GrowthLeadProject, lead_id)
    if link is not None:
        return {"linked_project": db.get(ClientProject, link.project_id), "project_orgs": []}
    # The operator must choose explicitly; never infer an organization from the contact.
    orgs = db.scalars(available_organizations().order_by(Organization.name, Organization.id)).all()
    return {"linked_project": None, "project_orgs": orgs}


def _existing_project_response(db, project_id: str, requested_org_id: str):
    project = db.get(ClientProject, project_id)
    if project is None or project.org_id != requested_org_id:
        raise HTTPException(409, "Заявка уже связана с проектом другой организации")
    return RedirectResponse(f"/support/projects/{project.id}", status_code=303)


@router.post("/{lead_id}/create-project")
def convert_lead(
    request: Request,
    lead_id: str,
    csrf_token: str = Form(""),
    organization_id: str = Form("", max_length=36),
    title: str = Form("", max_length=160),
    brief: str = Form("", max_length=5000),
    confirm_visibility: str = Form("", max_length=3),
):
    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        operator = require_operator(request, db)
        lead = require_lead(db, lead_id, lock=True)
        title, brief = title.strip(), brief.strip()
        if not organization_id or not 5 <= len(title) <= 160 or not 20 <= len(brief) <= 5000:
            raise HTTPException(422, "Выберите организацию, укажите тему (5–160) и бриф (20–5000 символов)")
        if confirm_visibility != "yes":
            raise HTTPException(422, "Подтвердите, что выбранная организация может видеть бриф")
        existing = db.get(GrowthLeadProject, lead.id)
        if existing is not None:
            return _existing_project_response(db, existing.project_id, organization_id)
        organization = db.scalar(available_organizations().where(Organization.id == organization_id))
        if organization is None:
            raise HTTPException(422, "Организация не найдена или не имеет активных пользователей")
        try:
            # Only the operator-authored client brief crosses from Growth CRM to the tenant.
            project = ClientProject(
                org_id=organization.id, created_by_id=operator.id, title=title, brief=brief,
                status="planning",
            )
            db.add(project)
            db.flush()
            project_id = project.id
            db.add(GrowthLeadProject(lead_id=lead.id, project_id=project_id, actor_id=operator.id))
            db.add(ClientProjectEvent(
                project_id=project_id, actor_id=operator.id,
                event_type="request", summary="Студия открыла проект",
            ))
            add_event(db, lead.id, operator.id, "Создан проект клиента")
            lead.updated_at = utcnow()
            db.commit()
        except IntegrityError:
            # The mapping primary key also serializes concurrent saves where row locks are unavailable.
            db.rollback()
            existing = db.get(GrowthLeadProject, lead_id)
            if existing is None:
                raise
            return _existing_project_response(db, existing.project_id, organization_id)
    return RedirectResponse(f"/support/projects/{project_id}", status_code=303)
