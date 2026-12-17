"""Private visual editing and sandbox attached to existing workflow storage."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, update

from api.automation import csrf, require_user, row_for
from automation.engine import WorkflowDefinition
from automation.process_canvas import (
    CATALOG,
    DEFAULTS,
    FIXTURES,
    PORTS,
    Canvas,
    from_workflow,
    run_canvas,
    template,
    to_workflow,
)
from portal.db import lead_intake_configured, session_factory
from portal.models import AutomationWorkflow, utcnow
from portal.routes import current_customer, form_page
from portal.security import secure_request

router = APIRouter(prefix="/automation/canvas", tags=["Process Canvas"])


class SaveCanvas(BaseModel):
    model_config = ConfigDict(extra="forbid")
    canvas: Canvas
    revision: int | None = Field(None, ge=1)


class SandboxRun(BaseModel):
    model_config = ConfigDict(extra="forbid")
    canvas: Canvas
    fixture: Literal["known", "guest", "failure"]


def _data(content):
    return JSONResponse(content, headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})


def _saved(row):
    try:
        definition = WorkflowDefinition.model_validate_json(row.definition_json)
        canvas = from_workflow(definition)
    except (ValueError, KeyError, TypeError):
        raise HTTPException(404, "Полотно не найдено") from None
    return {"id": row.id, "revision": row.revision, "canvas": canvas.model_dump()}


@router.get("")
def canvas_page(request: Request):
    secure_request(request)
    with session_factory()() as db:
        user = current_customer(request, db)
        if not user:
            return RedirectResponse("/account/login?next=/automation/canvas", status_code=303)
        response = form_page(request, "process_canvas.html", user=user, initial={
            "canvas": template().model_dump(), "catalog": CATALOG, "ports": PORTS,
            "defaults": DEFAULTS, "fixtures": {key: label for key, (label, _) in FIXTURES.items()},
        })
    response.headers.update({
        "Cache-Control": "no-store", "X-Robots-Tag": "noindex",
        "Content-Security-Policy": (
            "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
        ),
    })
    return response


@router.get("/drafts")
def drafts(request: Request):
    with session_factory()() as db:
        user = require_user(request, db)
        rows = db.scalars(select(AutomationWorkflow).where(AutomationWorkflow.customer_id == user.id)
                          .order_by(AutomationWorkflow.updated_at.desc()).limit(50))
        saved = []
        for row in rows:
            try:
                saved.append(_saved(row))
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise
        return _data({"drafts": saved})


@router.post("/drafts")
def create_draft(request: Request, data: SaveCanvas):
    with session_factory()() as db:
        user = require_user(request, db)
        csrf(request)
        if not lead_intake_configured():
            raise HTTPException(503, "Постоянная база портала недоступна")
        count = db.scalar(select(func.count()).select_from(AutomationWorkflow)
                          .where(AutomationWorkflow.customer_id == user.id))
        if count >= 50:
            raise HTTPException(409, "Достигнут лимит черновиков аккаунта")
        row = AutomationWorkflow(customer_id=user.id, name=data.canvas.name,
                                 definition_json=to_workflow(data.canvas).model_dump_json(), revision=1)
        db.add(row)
        db.commit()
        return _data(_saved(row))


@router.put("/drafts/{ident}")
def update_draft(request: Request, ident: str, data: SaveCanvas):
    with session_factory()() as db:
        user = require_user(request, db)
        csrf(request)
        if not lead_intake_configured():
            raise HTTPException(503, "Постоянная база портала недоступна")
        row = row_for(db, user.id, ident)
        _saved(row)
        if data.revision != row.revision:
            raise HTTPException(409, "Черновик изменился. Откройте сохранённую версию заново.")
        values = {"name": data.canvas.name, "definition_json": to_workflow(data.canvas).model_dump_json(),
                  "revision": row.revision + 1, "updated_at": utcnow()}
        changed = db.execute(update(AutomationWorkflow).where(
            AutomationWorkflow.id == row.id, AutomationWorkflow.customer_id == user.id,
            AutomationWorkflow.revision == data.revision,
        ).values(**values).execution_options(synchronize_session=False))
        if changed.rowcount != 1:
            raise HTTPException(409, "Черновик изменился. Откройте сохранённую версию заново.")
        db.commit()
        return _data({"id": ident, "revision": values["revision"], "canvas": data.canvas.model_dump()})


@router.post("/run")
def run_sandbox(request: Request, data: SandboxRun):
    with session_factory()() as db:
        require_user(request, db)
        csrf(request)
    result = run_canvas(data.canvas, data.fixture)
    return _data({"status": result["status"], "trace": result["trace"], "external_calls": False})
