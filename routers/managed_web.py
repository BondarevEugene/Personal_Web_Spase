"""Operator web-product registry, GEN-OS CMS, advertising and service API."""
from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal

from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from portal.bot_finance import finance_operator_ids
from portal.cloud_hub import CloudResource, target_signature
from portal.db import session_factory
from portal.models import utcnow
from portal.nexus import is_nexus_owner
from portal.routes import current_customer, form_page
from portal.security import secure_request, verify_csrf
from portal.support_admin import require_operator
from sqlalchemy import select

from portal import managed_web as web
from portal import managed_web_observation as observations

router = APIRouter(prefix="/admin/sites", include_in_schema=False)
ROOT = "/admin/sites"
GENOS = ROOT + "/gen-os"
NUMEROLOGY = ROOT + "/numerology"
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


NUMEROLOGY_MESSAGES = {
    "unconfigured": "Сервисный доступ NumerologyPortal не настроен.",
    "unsupported": "Версия NumerologyPortal ещё не поддерживает запрошенный метод API.",
    "unavailable": "Результат не подтверждён. Обновите снимок перед следующим действием; не повторяйте запись вслепую.",
    "unauthorized": "NumerologyPortal отклонил сервисную авторизацию.",
    "conflict": "Ревизия функций изменилась. Обновите снимок и проверьте актуальное состояние.",
    "commerce_conflict": "Цена или режим не изменены: настройки устарели либо WayForPay ещё не готов к выбранному режиму. Проверьте действующий тариф и готовность оплаты в локальной админке.",
    "commerce_invalid": "Настройки не изменены. Укажите цену от 1 до 100 000 грн (0 допустимо для бесплатного режима или паузы) и подтвердите изменение.",
    "invalid": "NumerologyPortal отклонил параметры изменения.",
    "not_checked": "Для изменения функций сначала обновите снимок и проверьте доступ.",
    "saved": "Изменение подтверждено NumerologyPortal.",
    "unchanged": "Выбранная функция уже находится в таком состоянии по актуальному снимку.",
}


def _numerology_ready(observation):
    """A recent verified snapshot is necessary, not sufficient, for a write."""
    if (not observation or not observation.checked_at
            or observation.checked_at < utcnow() - timedelta(minutes=15)
            or not web.numerology_configured(write=True)):
        return None
    snapshot = observation.snapshot
    api, data = snapshot.get("api"), snapshot.get("numerology")
    if not isinstance(api, dict) or not isinstance(data, dict):
        return None
    flags, revision = data.get("features"), data.get("revision")
    caps = api.get("capabilities")
    if (api.get("state") != "ok" or api.get("version") != "1" or api.get("scope") != "aggregate:read"
            or not isinstance(caps, list) or "features:write" not in caps
            or data.get("features_state") != "ok"
            or not isinstance(revision, str) or not web.NUMEROLOGY_REVISION.fullmatch(revision)
            or type(flags) is not dict or set(flags) != set(web.NUMEROLOGY_FEATURES)
            or any(type(value) is not bool for value in flags.values())):
        return None
    return snapshot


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
        product_path=NUMEROLOGY if numerology else GENOS,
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
        {"key": "numerology", "name": "NumerologyPortal", "about": "Независимый портал нумерологии",
         "path": NUMEROLOGY, "url": web.NUMEROLOGY_ORIGIN,
         "resource": numerology_resource, "observation": numerology_observation,
         "railway_url": web.NUMEROLOGY_RAILWAY,
         "api": "Ключ настроен" if web.numerology_configured() else "Ключ не настроен"},
    )
    return _page(request, user, resource, registry=True, products=products)


@router.get("/numerology", response_class=HTMLResponse)
def numerology_passport(request: Request, result: str = Query("", max_length=24), commerce: bool = False):
    with session_factory()() as db:
        user = _html_customer(request, db)
        if user is None:
            return _login(NUMEROLOGY)
        resource = _get_resource(db, web.NUMEROLOGY_TARGET)
        observation = db.get(observations.ManagedWebObservation, "numerology")
        can_write = bool(is_nexus_owner(user) and _numerology_ready(observation))
    sales = None
    sales_error = ""
    if commerce:
        if not is_nexus_owner(user):
            raise HTTPException(403)
        try:
            sales = web.numerology_call("GET", "commerce")
        except web.ManagementError as exc:
            sales_error = NUMEROLOGY_MESSAGES.get(exc.code, NUMEROLOGY_MESSAGES["unavailable"])
    return _page(request, user, resource, registry=False, numerology=True, tab="overview", observation=observation,
                 sales=sales, sales_error=sales_error, sales_modes=web.COMMERCE_MODES, sales_states=web.COMMERCE_STATES,
                 numerology_read_configured=web.numerology_configured(),
                 numerology_write_configured=web.numerology_configured(write=True),
                 numerology_can_write=can_write, numerology_counts=web.NUMEROLOGY_COUNTS,
                 numerology_features=web.NUMEROLOGY_FEATURES, message=NUMEROLOGY_MESSAGES.get(result, ""))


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


def _numerology_result(result):
    return RedirectResponse(f"{NUMEROLOGY}?result={result}", status_code=303, headers=PRIVATE)


@router.post("/numerology/commerce")
def save_numerology_commerce(
    request: Request, csrf_token: str = Form(..., max_length=200),
    revision: int = Form(..., ge=0, le=2**53), mode: str = Form(..., max_length=12),
    price: str = Form("", max_length=12), confirm: str = Form(..., max_length=16),
):
    _owner_post(request, csrf_token)
    if confirm != "apply" or mode not in web.COMMERCE_MODES or not re.fullmatch(r"[0-9]{1,6}(?:[.,][0-9]{1,2})?", price):
        return RedirectResponse(f"{NUMEROLOGY}?commerce=1&result=commerce_invalid#commerce", status_code=303, headers=PRIVATE)
    amount = int(Decimal(price.replace(",", ".")) * 100)
    if amount > 10000000 or (0 < amount < 100) or (amount < 100 and mode in {"paid","sandbox"}):
        return RedirectResponse(f"{NUMEROLOGY}?commerce=1&result=commerce_invalid#commerce", status_code=303, headers=PRIVATE)
    try:
        web.numerology_call("POST", "commerce", {"revision": revision, "mode": mode, "price_minor": amount, "confirm": True})
        result = "saved"
    except web.ManagementError as exc:
        result = "commerce_conflict" if exc.code == "conflict" else "commerce_invalid" if exc.code == "invalid" else exc.code if exc.code in NUMEROLOGY_MESSAGES else "unavailable"
    return RedirectResponse(f"{NUMEROLOGY}?commerce=1&result={result}#commerce", status_code=303, headers=PRIVATE)


@router.post("/numerology/features")
def save_numerology_feature(
    request: Request, csrf_token: str = Form(..., max_length=200),
    revision: str = Form(..., min_length=64, max_length=64),
    feature: str = Form(..., max_length=40),
    enabled: str = Form(..., max_length=5),
    confirm: str = Form(..., max_length=16),
):
    _owner_post(request, csrf_token)
    if (confirm != "apply" or not web.NUMEROLOGY_REVISION.fullmatch(revision)
            or feature not in web.NUMEROLOGY_FEATURES or enabled not in ("on", "off")):
        raise HTTPException(422, "Подтвердите корректное изменение функции")
    target = enabled == "on"
    with session_factory()() as db:
        observation = db.get(observations.ManagedWebObservation, "numerology")
        snapshot = _numerology_ready(observation)
        if snapshot is None:
            return _numerology_result("not_checked")
        current = snapshot["numerology"]
        if revision != current["revision"]:
            return _numerology_result("conflict")
        if current["features"][feature] is target:
            return _numerology_result("unchanged")
        observed_at, previous_payload = observation.checked_at, observation.payload_json
    # One explicit request. Do not hold a database transaction, retry an
    # ambiguous result, or fetch more client information after changing a flag.
    try:
        response = web.numerology_call("POST", "features", {
            "revision": revision, "flags": {feature: target},
        })
        if response["revision"] == revision:
            raise web.ManagementError("unavailable")
        current["features"] = response["features"]
        current["revision"] = response["revision"]
        current["features_checked_at"] = utcnow().strftime("%d.%m.%Y %H:%M UTC")
        result = "saved"
    except web.ManagementError as exc:
        current["features_state"] = "needs_refresh"
        result = exc.code if exc.code in NUMEROLOGY_MESSAGES else "unavailable"
    # Never make earlier count or HTTP observations look newer. A concurrent
    # refresh/write must not be overwritten by the response from this request.
    with session_factory()() as db:
        observations.replace_snapshot(db, "numerology", observed_at, previous_payload, snapshot)
        db.commit()
    return _numerology_result(result)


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
