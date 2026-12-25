"""Operator web-product registry, GEN-OS CMS, advertising and service API."""
from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import select

from portal import managed_web as web
from portal import managed_web_observation as observations
from portal.bot_finance import finance_operator_ids
from portal.cloud_hub import CloudResource, target_signature
from portal.db import session_factory
from portal.models import utcnow
from portal.nexus import is_nexus_owner
from portal.routes import current_customer, form_page
from portal.security import secure_request, verify_csrf
from portal.support_admin import require_operator

router = APIRouter(prefix="/admin/sites", include_in_schema=False)
ROOT = "/admin/sites"
GENOS = ROOT + "/gen-os"
PRIVATE = {
    "Cache-Control": "private, no-store",
    "X-Robots-Tag": "noindex, nofollow",
    "Vary": "Cookie",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; style-src 'self'; img-src 'self'; "
                               "form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
}
TABS = {"overview": "Паспорт", "launch": "Управление", "cms": "CMS", "ads": "Реклама", "api": "API"}
MESSAGES = {
    "unconfigured": "Защищённое соединение с GEN-OS пока не настроено.",
    "unavailable": "Ответ GEN-OS не подтверждён. Сначала прочитайте актуальное состояние; не повторяйте запись вслепую.",
    "unauthorized": "GEN-OS отклонил сервисную авторизацию. Проверьте настройку соединения.",
    "conflict": "Ревизия изменилась. Сверьте содержимое с актуальной версией.",
    "invalid": "Проверьте значения и длину полей.",
    "invalid_campaign": "Выберите канал и формат; код кампании — до 50 строчных латинских букв, цифр, - или _.",
    "draft_saved": "Черновик сохранён. Публичная страница не изменена.",
    "published": "Публикация подтверждена GEN-OS.",
    "restored": "Версия восстановлена в черновик. Публичная страница не изменена.",
    "unsupported": "Текущая версия GEN-OS ещё не поддерживает историю и восстановление.",
    "not_checked": "Не проверялось",
    "launch_saved": "Настройки функций сохранены в GEN-OS.",
}


def _get_resource(db, target=web.GENOS_TARGET):
    return db.scalar(select(CloudResource).where(
        CloudResource.target_digest == target_signature("railway", target),
    ))


def _html_customer(request, db):
    secure_request(request)
    if current_customer(request, db) is None:
        return None
    return require_operator(request, db)


def _login(path):
    return RedirectResponse(f"/account/login?next={path}", status_code=303, headers=PRIVATE)


def _page(request, user, resource, *, numerology=False, **context):
    response = form_page(
        request, "admin_managed_web.html", user=user,
        finance_enabled=user.id.lower() in finance_operator_ids(),
        is_owner=is_nexus_owner(user), resource=resource,
        stale_before=utcnow() - timedelta(minutes=15),
        product_url=web.NUMEROLOGY_ORIGIN if numerology else web.GENOS_ORIGIN,
        repo_url=web.NUMEROLOGY_REPO if numerology else web.GENOS_REPO,
        railway_url=web.NUMEROLOGY_RAILWAY if numerology else web.RAILWAY_URL,
        product_title="NumerologyPortal" if numerology else "GEN-OS",
        product_subtitle="Отдельный портал нумерологии" if numerology else "Операционная система развития человека",
        product_path=ROOT + "/numerology" if numerology else GENOS,
        numerology=numerology, tabs=TABS, fields=web.FIELDS, sources=web.SOURCES, mediums=web.MEDIUMS, docs=web.DOCS,
        api_base=web.API_BASE, configured=web.configured(), **context,
    )
    response.headers.update(PRIVATE)
    return response


def _read(endpoint):
    try:
        return web.call("GET", endpoint), ""
    except web.ManagementError as exc:
        if endpoint == "launch" and exc.code == "unsupported":
            return None, "Модуль управления функциями появится после обновления GEN-OS."
        return None, MESSAGES.get(exc.code, MESSAGES["unavailable"])


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
def registry(request: Request):
    with session_factory()() as db:
        user = _html_customer(request, db)
        if user is None:
            return _login(ROOT)
        resource = _get_resource(db)
        numerology_resource = _get_resource(db, web.NUMEROLOGY_TARGET)
        genos_observation = db.get(observations.ManagedWebObservation, "gen-os")
        numerology_observation = db.get(observations.ManagedWebObservation, "numerology")
    products = (
        {"key": "gen-os", "name": "GEN-OS", "about": "Портал развития человека", "path": GENOS,
         "url": web.GENOS_ORIGIN, "resource": resource, "observation": genos_observation,
         "railway_url": web.RAILWAY_URL, "api": "Ключ настроен" if web.configured() else "Не настроен"},
        {"key": "numerology", "name": "NumerologyPortal", "about": "Портал нумерологии · подготовка восстановления",
         "path": ROOT + "/numerology", "url": web.NUMEROLOGY_ORIGIN,
         "resource": numerology_resource, "observation": numerology_observation,
         "railway_url": web.NUMEROLOGY_RAILWAY, "api": "После восстановления"},
    )
    return _page(request, user, resource, registry=True, products=products)


@router.get("/numerology", response_class=HTMLResponse)
def numerology_passport(request: Request):
    with session_factory()() as db:
        user = _html_customer(request, db)
        if user is None:
            return _login(ROOT + "/numerology")
        resource = _get_resource(db, web.NUMEROLOGY_TARGET)
        observation = db.get(observations.ManagedWebObservation, "numerology")
    return _page(request, user, resource, registry=False, numerology=True, tab="overview", observation=observation)


@router.get("/gen-os", response_class=HTMLResponse)
def passport(
    request: Request, tab: str = Query("overview", max_length=16),
    check: bool = False, method: str = Query("", max_length=20),
    source: str = Query("", max_length=16), medium: str = Query("", max_length=16),
    campaign: str = Query("", max_length=50), result: str = Query("", max_length=24),
    history_revision: int | None = Query(None, ge=0, le=2**53),
):
    with session_factory()() as db:
        user = _html_customer(request, db)
        if user is None:
            return _login(GENOS)
        resource = _get_resource(db)
        observation = db.get(observations.ManagedWebObservation, "gen-os")
    if tab not in TABS:
        raise HTTPException(404)
    if tab in ("cms", "launch") and not is_nexus_owner(user):
        raise HTTPException(403, "Доступно только владельцу платформы")
    payload = catalog = history = selected_history = None
    error = link = history_error = ""
    if tab == "overview" and check:
        payload, error = _read("status")
        if payload:
            catalog, error = _read("catalog")
    elif tab == "launch":
        payload, error = _read("launch")
    elif tab == "cms":
        payload, error = _read("content")
        if payload:
            history, history_error = _read("content/history")
            if history and history["revision"] != payload["revision"]:
                history, history_error = None, MESSAGES["conflict"]
            if history:
                entries = history["entries"]
                selected_history = next((row for row in entries if row["revision"] == history_revision), None)
                if selected_history is None:
                    selected_history = next((row for row in entries if row["revision"] != payload["published_revision"]), None)
    elif tab == "ads":
        payload, error = _read("analytics") if web.configured() else (None, MESSAGES["unconfigured"])
        if source or medium or campaign:
            try:
                link = web.campaign_url(source, medium, campaign)
            except web.ManagementError:
                error = MESSAGES["invalid_campaign"]
    elif tab == "api" and method:
        if method not in web.READS:
            raise HTTPException(404)
        if method.startswith(("content", "launch")) and not is_nexus_owner(user):
            raise HTTPException(403)
        payload, error = _read(method)
    return _page(
        request, user, resource, registry=False, tab=tab, status=payload if tab == "overview" else None,
        catalog=catalog, content=payload if tab == "cms" else None,
        launch=payload if tab == "launch" else None,
        analytics=payload if tab == "ads" else None, preview=payload if tab == "api" else None,
        method=method, error=error, message=MESSAGES.get(result, ""), link=link,
        source=source, medium=medium, campaign=campaign, observation=observation,
        history=history, selected_history=selected_history, history_error=history_error,
    )


@router.get("/gen-os/api/{endpoint:path}")
def service_read(request: Request, endpoint: str):
    with session_factory()() as db:
        user = require_operator(request, db)
    if endpoint not in web.READS:
        raise HTTPException(404)
    if endpoint.startswith(("content", "launch")) and not is_nexus_owner(user):
        raise HTTPException(403)
    payload, error = _read(endpoint)
    return JSONResponse(
        payload if payload is not None else {"error": error},
        status_code=200 if payload is not None else 503, headers=PRIVATE,
    )


@router.post("/{product}/refresh")
def refresh(
    request: Request, product: str, csrf_token: str = Form(..., max_length=200),
    return_to: str = Form("product", max_length=16),
):
    if product not in ("gen-os", "numerology") or return_to not in ("registry", "product"):
        raise HTTPException(404)
    with session_factory()() as db:
        user = require_operator(request, db)
        verify_csrf(request, csrf_token)
        owner = is_nexus_owner(user)
    # Do not retain a DB transaction during remote network requests.
    checked_at = utcnow()
    payload = web.observe(product, owner=owner)
    with session_factory()() as db:
        observations.record(db, product, checked_at, payload)
        db.commit()
    location = ROOT if return_to == "registry" else ROOT + "/" + product
    return RedirectResponse(location, status_code=303, headers=PRIVATE)


def _owner_post(request, csrf_token):
    with session_factory()() as db:
        user = require_operator(request, db)
        if not is_nexus_owner(user):
            raise HTTPException(403, "Доступно только владельцу платформы")
        verify_csrf(request, csrf_token)


def _submit(endpoint, payload, success, *, tab="cms"):
    try:
        web.call("POST", endpoint, payload)
        result = success
    except web.ManagementError as exc:
        result = exc.code if exc.code in MESSAGES else "unavailable"
    return RedirectResponse(f"{GENOS}?tab={tab}&result={result}", status_code=303, headers=PRIVATE)


@router.post("/gen-os/cms/draft")
def save_draft(
    request: Request, csrf_token: str = Form(..., max_length=200),
    revision: int = Form(..., ge=0, le=2**53),
    page_title: str = Form(..., max_length=80),
    meta_description: str = Form(..., max_length=160),
    hero_eyebrow: str = Form(..., max_length=80),
    hero_intro: str = Form(..., max_length=240),
    hero_cta: str = Form(..., max_length=50),
):
    _owner_post(request, csrf_token)
    return _submit("content/draft", {
        "revision": revision,
        "values": {"page_title": page_title, "meta_description": meta_description,
                   "hero_eyebrow": hero_eyebrow, "hero_intro": hero_intro, "hero_cta": hero_cta},
    }, "draft_saved")


@router.post("/gen-os/cms/publish")
def publish(
    request: Request, csrf_token: str = Form(..., max_length=200),
    revision: int = Form(..., ge=0, le=2**53), confirm: str = Form(..., max_length=24),
):
    _owner_post(request, csrf_token)
    if confirm != "ПУБЛИКУЮ":
        raise HTTPException(422, "Введите ПУБЛИКУЮ для публикации")
    return _submit("content/publish", {"revision": revision}, "published")


@router.post("/gen-os/cms/restore")
def restore_draft(
    request: Request, csrf_token: str = Form(..., max_length=200),
    revision: int = Form(..., ge=0, le=2**53), source_revision: int = Form(..., ge=0, le=2**53),
    confirm: str = Form(..., max_length=16),
):
    _owner_post(request, csrf_token)
    if confirm != "restore":
        raise HTTPException(422, "Подтвердите замену черновика")
    return _submit("content/restore", {"revision": revision, "source_revision": source_revision}, "restored")


@router.post("/gen-os/launch/settings")
def save_launch(
    request: Request, csrf_token: str = Form(..., max_length=200),
    revision: int = Form(..., ge=0, le=2**53),
    google_calendar: str = Form(..., max_length=5),
    jooble: str = Form(..., max_length=5),
    confirm: str = Form(..., max_length=16),
):
    _owner_post(request, csrf_token)
    if confirm != "apply" or google_calendar not in ("on", "off") or jooble not in ("on", "off"):
        raise HTTPException(422, "Подтвердите настройки функций")
    return _submit("launch/settings", {"revision": revision, "flags": {
        "google_calendar": google_calendar == "on", "jooble": jooble == "on",
    }}, "launch_saved", tab="launch")
