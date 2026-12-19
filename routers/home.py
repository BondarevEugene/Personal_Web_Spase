"""Public/platform routes and legacy URL compatibility."""
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from core.templates import render
from omni_site.creative_store import read_override, render_home_hero
from portal.bot_finance import finance_operator_ids
from portal.db import session_factory
from portal.routes import current_customer
from portal.security import secure_request
from portal.support_admin import operator_ids

router = APIRouter(tags=["OmniFactory Platform"])
BASE_DIR = Path(__file__).resolve().parent.parent


@router.get("/", response_class=HTMLResponse)
async def home(request: Request):
    index_file = BASE_DIR / "index.html"
    if index_file.exists():
        with session_factory()() as db:
            home_copy = read_override(db, "home:hero")
        if home_copy is not None:
            html = render_home_hero(
                index_file.read_text(encoding="utf-8"), home_copy,
            )
            response = HTMLResponse(html)
        else:
            response = FileResponse(index_file)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Omni-UI"] = "studio-v3-platform"
        return response
    return render(request, "index.html")


@router.get("/automation/control", include_in_schema=False)
async def legacy_automation_control():
    """Keep old bookmarks without maintaining a second workspace."""
    return RedirectResponse("/automation/studio/runs", status_code=307, headers={"Cache-Control": "no-store"})


@router.get("/automation/studio/runs", response_class=HTMLResponse)
async def automation_run_journal(request: Request):
    """Authenticated Automation Studio view backed by the same customer-scoped API."""
    secure_request(request)
    with session_factory()() as db:
        if current_customer(request, db) is None:
            return RedirectResponse(
                "/account/login?next=/automation/studio/runs", status_code=303,
                headers={"Cache-Control": "no-store"},
            )
    response = render(request, "automation_control.html")
    response.headers.update({"Cache-Control": "private, no-store", "Vary": "Cookie"})
    return response


@router.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request):
    """Truthful system dashboard; previous fragment was not a complete page."""
    return render(request, "platform_dashboard.html")


@router.get("/architect", response_class=HTMLResponse)
@router.get("/builder", response_class=HTMLResponse)
@router.get("/pages/builder_pro_final.html", response_class=HTMLResponse)
@router.get("/builder-pro", response_class=HTMLResponse)
@router.get("/builder_pro_final.html", response_class=HTMLResponse)
@router.get("/pages/builder_pro.html", response_class=HTMLResponse)
async def builder(request: Request):
    """One stable URL target for the existing builder, including legacy links."""
    return render(request, "builder_pro_final.html")


@router.get("/projects", response_class=HTMLResponse)
@router.get("/projects.html", response_class=HTMLResponse)
@router.get("/pages/projects.html", response_class=HTMLResponse)
async def projects(request: Request):
    return render(request, "projects.html")


@router.get("/techkillers", response_class=HTMLResponse)
@router.get("/techkillers.html", response_class=HTMLResponse)
@router.get("/pages/techkillers.html", response_class=HTMLResponse)
async def techkillers(request: Request):
    return render(request, "techkillers.html")


@router.get("/cloud/deploy", response_class=HTMLResponse)
async def cloud_deploy(request: Request):
    """Safe Managed Cloud plan preview, not a live deployment console."""
    return render(request, "cloud_deploy.html")


@router.get("/automation/studio", response_class=HTMLResponse)
async def automation_studio(request: Request):
    """Real workflow editor with explicit dry-run execution controls."""
    return render(request, "automation_studio.html")


@router.get("/robotization", response_class=HTMLResponse)
@router.get("/pages/robotization.html", response_class=HTMLResponse)
async def robotization(request: Request):
    """Current public overview; all actions lead to verified platform routes."""
    return render(request, "robotization.html")


@router.get("/bots/lab", response_class=HTMLResponse)
@router.get("/bot-lab", response_class=HTMLResponse)
async def bot_lab(request: Request):
    """Authenticated operations workspace, not simulated admin telemetry."""
    secure_request(request)
    with session_factory()() as db:
        customer = current_customer(request, db)
        if customer is None:
            return RedirectResponse("/account/login?next=/bots/lab", status_code=303)
        customer_id = customer.id.lower()
    fleet_enabled = customer_id in operator_ids()
    response = render(
        request, "bot_lab.html", fleet_enabled=fleet_enabled,
        finance_enabled=fleet_enabled and customer_id in finance_operator_ids(),
    )
    response.headers["Cache-Control"] = "no-store"
    return response
