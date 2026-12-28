"""Public software studio pages. Mount via app.include_router(router)."""
import json
import os
from pathlib import Path
from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.exc import SQLAlchemyError

from omni_site.academy_routes import router as academy_router
from omni_site.legal_routes import router as legal_router
from omni_site.editorial_entries import KINDS, read_media
from omni_site.editorial_format import format_body
from omni_site.editorial_storage import StorageUnavailable
from omni_site.inquiry_context import (
    BRIEF_STAGES, TOPICS, brief_stage, campaign, inquiry_url, known_source, topic_for,
)
from omni_site.search_discovery import canonical_origin
from omni_site.content_store import public_articles, published_article
from portal.bot_finance import finance_operator_ids
from portal.db import lead_intake_configured, session_factory
from portal.routes import current_customer
from portal.security import LOCAL_HOSTS, SESSION_COOKIE
from portal.support_admin import operator_ids
from omni_site.case_library import CATEGORIES
from omni_site.cloud_public import render_cloud_public
from omni_site.creative_store import public_items, public_item
from omni_site.footer_store import public_directory
from omni_site.trust_content import PAGES, PAGE_BY_SLUG
from omni_site.solution_journeys import JOURNEYS, BY_SLUG
from omni_site.blueprint_specification import compile_specification
from omni_site.blueprint_graph_draft import graph_draft
from omni_site.blueprint_plan_import import MAX_BYTES, PlanValidationError, validate_plan
from omni_site.blueprint_project_plan import build_project_plan
from omni_site.blueprint_delivery import make_delivery_package
from omni_site.blueprint_studio import (
    INTEGRATIONS, PRIORITIES, PROCESSES, SECTORS, TEAMS, make_blueprint,
)

BASE = Path(__file__).resolve().parent
router = APIRouter(tags=["Studio Website"])
router.include_router(academy_router)
router.include_router(legal_router)
templates = Jinja2Templates(directory=str(BASE / "templates"))
templates.env.globals["public_footer_directory"] = public_directory

_MAP_PUBLIC = (
    ("/", "Главная", "Войти в пространство OmniFactory"),
    ("/studio", "О студии", "Команда и инженерный подход"),
    ("/services", "Услуги", "CRM, Telegram-боты и автоматизация"),
    ("/cloud-integrations", "Облачные интеграции", "Развёртывание приложений на пяти платформах"),
    ("/cases", "Кейсы", "Реальные работы и результаты"),
    ("/demo", "Интерактивные демо", "Попробовать примеры решений"),
    ("/journal", "Инженерный журнал", "Разборы и опыт команды"),
    ("/academy", "OmniFactory Academy", "Проектный менеджмент, анализ и шаблоны на трёх языках"),
    ("/trust", "Центр доверия", "Как устроена работа и поддержка"),
    ("/legal", "Правовой центр", "Информационные документы и реквизиты"),
    ("/studio#contact", "Обсудить проект", "Заполнить форму для команды"),
)

_MAP_WORKSPACE = (
    ("/bots/lab/cloud-access", "Доступ к обслуживанию", "Разрешения для облака клиентских ботов"),
    ("/account", "Обзор кабинета", "Настройки и быстрые действия"),
    ("/account/projects", "Мои проекты", "Этапы, задачи и приёмка"),
    ("/account/tickets", "Мои обращения", "Создать заявку и прочитать ответы"),
    ("/account/billing", "Тарифы и счета", "Посмотреть условия и документы"),
)

_MAP_OPERATIONS = (
    ("/admin/roles", "Роли и доступ", "Назначения, закрытая регистрация и журнал"),
    ("/admin/sites", "Сайты и порталы", "Веб-продукты, CMS, реклама и служебные API"),
    ("/admin/integrations", "Облачные интеграции", "Реестр, возможности API и доступность ресурсов"),
    ("/admin", "Панель управления", "Обзор задач команды"),
    ("/admin/attention", "Требует внимания", "Срочные и просроченные задачи"),
    ("/support/growth", "Заявки и продажи", "Доска Growth CRM"),
    ("/support/growth/campaigns", "Маркетинг", "UTM-кампании, заявки и расходы"),
    ("/support/growth/performance", "Эффективность продуктов", "Реальные регистрации, заказы, оплаты и рекламные расходы"),
    ("/support/desk", "Поддержка", "Обращения клиентов из кабинета"),
    ("/ops/telegram-support", "Поддержка в Telegram", "Заявки и ответы через бота"),
    ("/admin/management", "Управленческий отчёт", "Заказы, оплаты, обращения, конверсия и сбои"),
    ("/admin/reports", "Центр отчётности", "Финансовые, бухгалтерские, управленческие, технические и сводные отчёты"),
)

_MAP_BOTS = (
    ("/admin/integrations/clients", "Обслуживание клиентских ботов", "Облако ботов с активным разрешением владельца"),
    ("/admin/fleet", "Управление ботами", "Подключения, состояния и доступные действия"),
    ("/admin/fleet/registry", "Реестр ботов и настройки", "Регистрация, сигнал и предпросмотр выката Railway"),
    ("/admin/fleet/food_porn/passport/cloud", "Облако Food_Porn", "Ресурсы, режимы доступа и проверка Railway"),
    ("/admin/fleet/web_factory/passport/cloud", "Облако Web_FactoryBot", "Ресурсы бота поддержки"),
    ("/admin/fleet/food_porn/passport", "Паспорт Food_Porn", "Версии, телеметрия и связи"),
    ("/automation/canvas/managed/food-porn-storefront", "Главное меню Food_Porn", "Порядок кнопок, предпросмотр и статус версии"),
    ("/automation/canvas/managed/food-porn-menu-steps", "Шаги Food_Porn", "Редактор сценария создания меню"),
    ("/admin/bots/api", "API ботов · Swagger", "Закрытая документация и пробные запросы на чтение"),
    ("/admin/swarms", "Группы проектов", "Группировка проектов ботов"),
)

_MAP_AUTOMATION = (
    ("/automation/studio", "Automation Studio", "Сценарии и тестовый запуск"),
    ("/automation/studio/runs", "Журнал запусков", "История исполнений и диагностика"),
    ("/automation/canvas", "Полотно процессов", "Собрать схему и проверить в песочнице"),
    ("/bots/lab", "Bot Lab", "Проекты ботов и подготовка выпуска"),
    ("/integrations", "Каталог интеграций", "Что можно подключить к сценариям"),
)

_MAP_FINANCE = (
    ("/admin/finance", "Финансы", "Отчёты по подключённым источникам"),
    ("/admin/analytics", "Аналитика и отчёты", "Единый финансовый реестр"),
)


@router.get("/sitemap", response_class=HTMLResponse, include_in_schema=False)
def site_map(request: Request):
    """Show only the links available to the current navigator, not tenant data."""
    identity = ""
    can_read_session = request.url.scheme == "https" or request.url.hostname in LOCAL_HOSTS
    if can_read_session and request.cookies.get(SESSION_COOKIE):
        try:
            with session_factory()() as db:
                user = current_customer(request, db)
                identity = user.id.lower() if user else ""
        except SQLAlchemyError:
            # The public map remains usable if the account database is unavailable.
            pass
    operator = identity in operator_ids()
    operator_links = _MAP_OPERATIONS
    if operator and identity in finance_operator_ids():
        operator_links = (*operator_links, *_MAP_FINANCE)
    return templates.TemplateResponse(
        request=request, name="site_map.html",
        context={"map_signed_in": bool(identity), "map_operator": operator,
                 "public_links": _MAP_PUBLIC, "workspace_links": _MAP_WORKSPACE,
                 "operator_links": operator_links, "bot_links": _MAP_BOTS,
                 "automation_links": _MAP_AUTOMATION},
        headers={"Cache-Control": "private, no-store", "Vary": "Cookie",
                 "X-Robots-Tag": "noindex, follow"},
    )


@router.get('/studio', response_class=HTMLResponse, name='studio_home')
def studio_home(request: Request):
    """Render the public portfolio without touching internal portal pages."""
    params = request.query_params
    source = known_source(params.get("from_page", ""))
    origin = None
    if source.startswith(("/cases/", "/services/")):
        _, category, slug = source.split("/")
        with session_factory()() as db:
            item = public_item(db, category, slug)
        origin = item.title if item else None
    elif source == "/":
        origin = "Главная OmniFactory"
    elif source == "/demo/blueprint":
        origin = "Архитектурный бриф"
    elif source.startswith("/demo/"):
        origin = BY_SLUG[source.removeprefix("/demo/")].title
    lead_topic = topic_for(source, params.get("topic", ""))
    lead_stage = brief_stage(params.get("stage", ""))
    brief_focused = source == "/" and (params.get("form") == "1" or bool(lead_topic and lead_stage))
    response = templates.TemplateResponse(
        request=request, name="project_inquiry.html" if brief_focused else "studio.html",
        context={
            "lead_intake_configured": lead_intake_configured(),
            "lead_source_path": source,
            "lead_origin": origin,
            "lead_topics": TOPICS,
            "lead_topic": lead_topic,
            "lead_campaign": campaign(params),
            "brief_stages": BRIEF_STAGES,
            "lead_stage": lead_stage,
            "brief_focused": brief_focused,
        },
    )
    response.headers['Cache-Control'] = 'no-store'
    return response


@router.get("/journal", response_class=HTMLResponse, name="engineering_journal")
def engineering_journal(request: Request, kind: str = ""):
    """Published editorial desk and source-grounded technical journal."""
    with session_factory()() as db:
        articles = public_articles(db)
    selected_kind = kind if kind in KINDS else ""
    if selected_kind:
        articles = tuple(item for item in articles if item.kind == selected_kind)
    response = templates.TemplateResponse(
        request=request,
        name="engineering_journal.html",
        context={"articles": articles, "kinds": KINDS, "selected_kind": selected_kind},
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/journal/{slug}", response_class=HTMLResponse, name="engineering_article")
def engineering_article(request: Request, slug: str):
    with session_factory()() as db:
        article = published_article(db, slug)
        if article is None:
            raise HTTPException(status_code=404, detail="Article not found")
        articles = public_articles(db)
    response = templates.TemplateResponse(
        request=request,
        name="engineering_article.html",
        context={"article": article, "articles": articles, "format_body": format_body,
                 "seo_origin": canonical_origin(os.getenv("OMNI_PUBLIC_BASE_URL", "") or os.getenv("OMNI_PUBLIC_ORIGIN", ""))},
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/journal/{slug}/media/{slot}/{digest}", include_in_schema=False)
def journal_image(slug: str, slot: int, digest: str):
    try:
        with session_factory()() as db:
            blob = read_media(db, slug, slot, digest)
    except StorageUnavailable as exc:
        raise HTTPException(503, "Image temporarily unavailable") from exc
    if blob is None:
        raise HTTPException(404, "Image not found")
    return Response(blob, media_type="image/jpeg", headers={
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
    })


@router.get("/cases", response_class=HTMLResponse, name="public_case_library")
def public_case_library(request: Request):
    with session_factory()() as db:
        cases = public_items(db, "cases")
    return templates.TemplateResponse(
        request=request, name="case_library.html",
        context={"cases": cases, "categories": CATEGORIES},
    )


@router.get("/cases/{slug}", response_class=HTMLResponse, name="public_case_detail")
def public_case_detail(request: Request, slug: str):
    with session_factory()() as db:
        item = public_item(db, "cases", slug)
        cases = public_items(db, "cases")
    if item is None:
        raise HTTPException(status_code=404, detail="Case not found")
    return templates.TemplateResponse(
        request=request, name="case_detail.html",
        context={"item": item, "cases": cases,
                 "lead_url": inquiry_url("/cases/" + item.slug, request.query_params),
                 "seo_origin": canonical_origin(os.getenv("OMNI_PUBLIC_ORIGIN", ""))},
    )


@router.get("/cloud-integrations", response_class=HTMLResponse, name="public_cloud_integrations",
            include_in_schema=False)
def public_cloud_integrations(request: Request):
    return render_cloud_public(request, templates)


@router.get("/services", response_class=HTMLResponse, name="services_directory")
def services_directory(request: Request):
    """Real public service directory; no production or ROI promises."""
    with session_factory()() as db:
        services = public_items(db, "services")
    return templates.TemplateResponse(
        request=request, name="service_directory.html",
        context={"services": services},
    )


@router.get("/services/{slug}", response_class=HTMLResponse, name="service_detail")
def service_detail(request: Request, slug: str):
    with session_factory()() as db:
        service = public_item(db, "services", slug)
        services = public_items(db, "services")
    if service is None:
        raise HTTPException(status_code=404, detail="Service not found")
    return templates.TemplateResponse(
        request=request, name="service_detail.html",
        context={"service": service, "services": services,
                 "lead_url": inquiry_url("/services/" + service.slug, request.query_params),
                 "seo_origin": canonical_origin(os.getenv("OMNI_PUBLIC_ORIGIN", ""))},
    )


@router.get("/trust", response_class=HTMLResponse, name="public_trust_center")
def public_trust_center(request: Request):
    """Public evidence-based transparency and project onboarding."""
    return templates.TemplateResponse(
        request=request, name="trust_center.html",
        context={"pages": PAGES},
    )


@router.get("/trust/{slug}", response_class=HTMLResponse, name="public_trust_detail")
def public_trust_detail(request: Request, slug: str):
    page = PAGE_BY_SLUG.get(slug)
    if page is None:
        raise HTTPException(status_code=404, detail="Trust topic not found")
    return templates.TemplateResponse(
        request=request, name="trust_detail.html",
        context={"page": page, "pages": PAGES},
    )


@router.get("/demo", response_class=HTMLResponse, name="interactive_solution_demo")
def interactive_solution_demo(request: Request):
    """Educational product visualization, not a live service execution."""
    return templates.TemplateResponse(
        request=request, name="solution_demo.html",
        context={
            "journeys": JOURNEYS,
            "lead_urls": {item.slug: inquiry_url("/demo/" + item.slug, request.query_params)
                          for item in JOURNEYS},
        },
    )



@router.get("/demo/blueprint", response_class=HTMLResponse,
            name="blueprint_studio")
def blueprint_studio(request: Request):
    """Public opt-in architectural questionnaire with no persistence."""
    return templates.TemplateResponse(
        request=request, name="blueprint_studio.html",
        context={
            "sectors": SECTORS, "teams": TEAMS, "processes": PROCESSES,
            "priorities": PRIORITIES, "integrations": INTEGRATIONS,
            "blueprint": None,
        },
    )


@router.post("/demo/blueprint", response_class=HTMLResponse,
             name="create_blueprint")
def create_blueprint(
    request: Request,
    sector: str = Form(..., max_length=20),
    team: str = Form(..., max_length=20),
    process: str = Form(..., max_length=20),
    priority: str = Form(..., max_length=20),
    integration: list[str] | None = Form(None),
):
    """Purely derive an outline from public option IDs; never store a brief."""
    try:
        blueprint = make_blueprint(
            sector=sector, team=team, process=process, priority=priority,
            integrations=tuple(integration or ()),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    response = templates.TemplateResponse(
        request=request, name="blueprint_studio.html",
        context={
            "sectors": SECTORS, "teams": TEAMS, "processes": PROCESSES,
            "priorities": PRIORITIES, "integrations": INTEGRATIONS,
            "blueprint": blueprint,
        },
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response



@router.post("/demo/blueprint/specification", name="download_blueprint_specification")
def download_blueprint_specification(
    sector: str = Form(..., max_length=20),
    team: str = Form(..., max_length=20),
    process: str = Form(..., max_length=20),
    priority: str = Form(..., max_length=20),
    integration: list[str] | None = Form(None),
):
    """Download a deterministic Markdown technical draft; no server persistence."""
    try:
        spec = compile_specification(
            sector=sector, team=team, process=process, priority=priority,
            integrations=tuple(integration or ()),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return Response(
        content=spec.markdown,
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": (
                f'attachment; filename="omnifactory-spec-{spec.revision}.md"'
            ),
            "Cache-Control": "no-store",
            "X-Robots-Tag": "noindex, nofollow",
            "X-Content-Type-Options": "nosniff",
        },
    )



@router.post("/demo/blueprint/package", name="download_blueprint_package")
def download_blueprint_package(
    sector: str = Form(..., max_length=20),
    team: str = Form(..., max_length=20),
    process: str = Form(..., max_length=20),
    priority: str = Form(..., max_length=20),
    integration: list[str] | None = Form(None),
):
    """Download a complete offline handoff package without persistence."""
    try:
        package = make_delivery_package(
            sector=sector, team=team, process=process, priority=priority,
            integrations=tuple(integration or ()),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return Response(
        content=package.content,
        media_type="application/zip",
        headers={
            "Content-Disposition": (
                f'attachment; filename="omnifactory-blueprint-{package.revision}.zip"'
            ),
            "Cache-Control": "no-store",
            "X-Robots-Tag": "noindex, nofollow",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/demo/blueprint/plan", name="download_blueprint_plan")
def download_blueprint_plan(
    sector: str = Form(..., max_length=20),
    team: str = Form(..., max_length=20),
    process: str = Form(..., max_length=20),
    priority: str = Form(..., max_length=20),
    integration: list[str] | None = Form(None),
):
    """Export a validated, read-only JSON planning snapshot without persistence."""
    try:
        spec = compile_specification(
            sector=sector, team=team, process=process, priority=priority,
            integrations=tuple(integration or ()),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    plan = build_project_plan(spec)
    payload = {
        "schema": "omnifactory.blueprint.plan.v1",
        "revision": spec.revision,
        "status": "draft",
        "deployable": False,
        "architecture": plan.architecture,
        "milestones": plan.milestones,
        "verification": plan.verification,
        "risks": plan.risks,
    }
    return Response(
        content=json.dumps(
            payload, ensure_ascii=False, sort_keys=True, indent=2,
        ) + "\n",
        media_type="application/json",
        headers={
            "Content-Disposition": (
                f'attachment; filename="omnifactory-plan-{spec.revision}.json"'
            ),
            "Cache-Control": "no-store",
            "X-Robots-Tag": "noindex, nofollow",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/demo/blueprint/preview", name="preview_blueprint_plan")
async def preview_blueprint_plan(
    plan_file: UploadFile = File(...),
):
    """Inspect a user-selected JSON plan without persisting or executing it."""
    if plan_file.content_type not in ("application/json", "text/plain", "application/octet-stream"):
        raise HTTPException(status_code=415, detail="JSON file required")
    try:
        content = await plan_file.read(MAX_BYTES + 1)
        preview = validate_plan(content)
    except PlanValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        await plan_file.close()
    return Response(
        content=json.dumps(
            preview.as_dict(), ensure_ascii=False, sort_keys=True, indent=2,
        ) + "\n",
        media_type="application/json",
        headers={
            "Cache-Control": "no-store",
            "X-Robots-Tag": "noindex, nofollow",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/demo/blueprint/preview/html", response_class=HTMLResponse,
             name="preview_blueprint_plan_html")
async def preview_blueprint_plan_html(
    request: Request,
    plan_file: UploadFile = File(...),
):
    """Render a safe, human-readable project preview without storing the upload."""
    if plan_file.content_type not in (
        "application/json", "text/plain", "application/octet-stream",
    ):
        raise HTTPException(status_code=415, detail="JSON file required")
    try:
        content = await plan_file.read(MAX_BYTES + 1)
        preview = validate_plan(content)
        plan = json.loads(content)
    except PlanValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        await plan_file.close()
    response = templates.TemplateResponse(
        request=request,
        name="blueprint_plan_preview.html",
        context={
            "preview": preview,
            "architecture": plan["architecture"],
            "milestones": plan["milestones"]["items"],
            "checks": plan["verification"]["checks"],
            "risks": plan["risks"]["items"],
        },
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@router.post("/demo/blueprint/graph-draft", name="export_blueprint_graph_draft")
async def export_blueprint_graph_draft(
    plan_file: UploadFile = File(...),
):
    """Download an inert graph design from a validated JSON plan."""
    if plan_file.content_type not in (
        "application/json", "text/plain", "application/octet-stream",
    ):
        raise HTTPException(status_code=415, detail="JSON file required")
    try:
        content = await plan_file.read(MAX_BYTES + 1)
        draft = graph_draft(content)
    except PlanValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        await plan_file.close()
    return Response(
        content=json.dumps(draft, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        media_type="application/json",
        headers={
            "Content-Disposition": (
                f'attachment; filename="omnifactory-graph-draft-'
                f'{draft["source_revision"]}.json"'
            ),
            "Cache-Control": "no-store",
            "X-Robots-Tag": "noindex, nofollow",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/demo/{slug}", response_class=HTMLResponse,
            name="interactive_solution_detail")
def interactive_solution_detail(request: Request, slug: str):
    journey = BY_SLUG.get(slug)
    if journey is None:
        raise HTTPException(status_code=404, detail="Unknown scenario")
    return templates.TemplateResponse(
        request=request, name="solution_demo.html",
        context={
            "journeys": JOURNEYS, "selected": journey,
            "lead_urls": {item.slug: inquiry_url("/demo/" + item.slug, request.query_params)
                          for item in JOURNEYS},
        },
    )
