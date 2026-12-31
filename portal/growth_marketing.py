"""Operator campaign workspace. Explicit owner-defined links, real CRM facts."""

import re
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from portal import product_marketing
from portal.accounting_register import money
from portal.bot_finance import finance_operator_ids
from portal.db import session_factory
from portal.marketing_campaigns import (
    FOOD_DESTINATION,
    FOOD_TRACKED_MEDIUM,
    FOOD_TRACKED_SOURCE,
    KYIV,
    LIMIT,
    MEDIUMS,
    NUMEROLOGY_DESTINATION,
    SOURCES,
    TARGETS,
    MarketingCampaign,
    click_totals,
    cost_per_lead,
    empty_counts,
    financial_rows,
    lead_aggregate,
    period,
    record_click,
)
from portal.routes import form_page
from portal.security import verify_csrf
from portal.support_admin import require_operator, require_operator_page

PATH = "/support/growth/campaigns"
router = APIRouter(tags=["Growth marketing"])


@router.get(PATH, response_class=HTMLResponse)
def campaign_page(request: Request, days: Literal["7", "30", "90"] = "30", saved: bool = False):
    first, today, start, end = period(datetime.now(UTC), int(days))
    with session_factory()() as db:
        operator = require_operator_page(request, db)
        finance = operator.id.lower() in finance_operator_ids()
        campaigns = db.scalars(select(MarketingCampaign).where(MarketingCampaign.destination.in_(TARGETS)).order_by(MarketingCampaign.created_at.desc())).all()
        summary, counts, unattributed, more = lead_aggregate(db, start, end)
        spend = financial_rows(db, campaigns, first, today) if finance else {}
        clicks = click_totals(db, first, today)
        cards = []
        for campaign in campaigns:
            metrics = counts.get(campaign.key, empty_counts())
            costs = []
            for row in spend.get(campaign.direction, ()):
                cpl = cost_per_lead(row["amount"], metrics["total"])
                per_won = cost_per_lead(row["amount"], metrics["won"])
                costs.append({**row, "formatted": money(row["amount"], row["currency"]),
                              "cpl": money(cpl, row["currency"]) if cpl is not None else None,
                              "per_won": money(per_won, row["currency"]) if per_won is not None else None})
            cards.append({"campaign": campaign, "metrics": metrics, "costs": costs, "clicks": clicks.get(campaign.id, 0)})
        response = form_page(request, "growth_marketing.html", user=operator, finance_enabled=finance,
                             cards=cards, summary=summary, unattributed=unattributed, more=more,
                             first=first, today=today, days=days, sources=SOURCES, mediums=MEDIUMS,
                             targets=TARGETS, saved=saved, at_limit=db.scalar(select(func.count()).select_from(MarketingCampaign)) >= LIMIT,
                             click_count=sum(clicks.get(c.id, 0) for c in campaigns))
        response.headers.update({"Cache-Control": "private, no-store", "X-Robots-Tag": "noindex", "Vary": "Cookie"})
        return response


@router.post(PATH)
def register_campaign(request: Request, csrf_token: str = Form(""),
                      label: str = Form("", max_length=120), source: str = Form("", max_length=40),
                      medium: str = Form("", max_length=40), slug: str = Form("", max_length=50),
                      destination: str = Form("", max_length=200)):
    verify_csrf(request, csrf_token)
    label = label.strip()
    if (not 3 <= len(label) <= 120 or any(ord(char) < 32 for char in label)
            or source not in SOURCES or medium not in MEDIUMS
            or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{2,49}", slug)
            or destination not in TARGETS):
        raise HTTPException(422, "Укажите название, канал, формат, латинский код кампании и страницу.")
    with session_factory()() as db:
        operator = require_operator(request, db)
        if db.scalar(select(func.count()).select_from(MarketingCampaign)) >= LIMIT:
            raise HTTPException(409, "Лимит кампаний достигнут")
        row = MarketingCampaign(actor_id=operator.id, label=label, source=source, medium=medium,
                                slug=slug, destination=destination)
        db.add(row)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "Кампания с такими UTM уже существует; используйте её ссылку.") from None
    return RedirectResponse(PATH + "?saved=true", status_code=303)


@router.api_route("/go/{campaign_id}", methods=["GET", "HEAD"], include_in_schema=False)
def campaign_redirect(request: Request, campaign_id: str):
    if not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", campaign_id):
        raise HTTPException(404)
    with session_factory()() as db:
        campaign = db.get(MarketingCampaign, campaign_id)
        if campaign is None or campaign.destination not in {*TARGETS, NUMEROLOGY_DESTINATION, FOOD_DESTINATION}:
            raise HTTPException(404)
        target = campaign.landing_path
        if request.method == "GET":
            record_click(db, campaign.id, datetime.now(KYIV).date())
            db.commit()
    return RedirectResponse(target, status_code=303, headers={
        "Cache-Control": "no-store", "X-Robots-Tag": "noindex", "Referrer-Policy": "no-referrer",
    })


PERFORMANCE_PATH = "/support/growth/performance"


def campaign_next_check(card):
    """Prioritize investigation, never infer a causal conversion from counts."""
    metrics=card["metrics"]
    if metrics is None:
        return "Проверьте обмен данными с продуктом: фактические показатели неизвестны."
    if metrics.archived:
        return "Архивная кампания: сохраняйте отчёт, не распространяйте новую ссылку."
    if card["clicks"] is None:
        return "Подключите счётчик короткой ссылки, чтобы видеть запросы перед входом в продукт."
    if not card["clicks"]:
        return "Проверьте размещение короткой ссылки. Запросов за период ещё нет."
    if not metrics.starts:
        return "Проверьте переход из внешней ссылки в продукт и наличие правильной метки."
    if not metrics.orders:
        return "Проверьте понятность первого предложения и путь от знакомства до заказа."
    if not metrics.paid_orders:
        return "Проверьте доступность оплаты и незавершённые заказы; не увеличивайте расходы вслепую."
    return "Сверьте подтверждённые поступления, реальные расходы и возвраты в одинаковой валюте."


@router.get(PERFORMANCE_PATH, response_class=HTMLResponse)
def performance_page(request: Request, days: Literal["7", "30", "90"] = "30", created: bool = False, food_link: bool = False):
    first, today, start, end = period(datetime.now(UTC), int(days))
    # Authenticate before source requests, and do not hold a DB connection while
    # waiting for a remote service. Finance access controls all receipt metrics.
    with session_factory()() as db:
        operator = require_operator_page(request, db)
        if operator.id.lower() not in finance_operator_ids():
            raise HTTPException(403, "Доступ только финансовой роли")
        operator_id = operator.id
    reports = product_marketing.read_reports(first, today)
    overview = [product_marketing.overview(r) for r in reports]
    with session_factory()() as db:
        # Recheck role/session after reads.
        operator = require_operator_page(request, db)
        if operator.id != operator_id or operator.id.lower() not in finance_operator_ids():
            raise HTTPException(403, "Доступ только финансовой роли")
        registry = db.scalars(select(MarketingCampaign).order_by(MarketingCampaign.created_at.desc())).all()
        studio = [c for c in registry if c.destination in TARGETS]
        numeric = [c for c in registry if c.destination == NUMEROLOGY_DESTINATION]
        food = [c for c in registry if c.destination == FOOD_DESTINATION]
        _, lead_groups, _, _ = lead_aggregate(db, start, end)
        clicks = click_totals(db, first, today)
        by_code = {c.product_campaign_code: c for c in numeric}
        food_by_code = {c.product_campaign_code: c for c in food}
        cards = []
        for result in reports:
            known = set()
            for metrics in result.report.campaigns if result.report else ():
                registered = (by_code.get(metrics.code) if result.product == "numerology" else
                              food_by_code.get(metrics.code) if result.product == "food_porn" else None)
                known.add(metrics.code)
                code = registered.direction if registered else product_marketing.direction(result.product, metrics.code)
                link = registered.tracking_url if registered and not metrics.archived else (
                    f"https://t.me/MenuDishesForLove_bot?start=adv_{metrics.code}"
                    if result.product == "food_porn" and not metrics.archived else None)
                cards.append({"product": result.product, "campaign": registered, "metrics": metrics,
                              "code": code, "link": link, "clicks": clicks.get(registered.id, 0) if registered else None,
                              "state": "ok"})
            if result.product in {"numerology", "food_porn"}:
                for registered in (numeric if result.product == "numerology" else food):
                    if registered.product_campaign_code not in known:
                        cards.append({"product": result.product, "campaign": registered, "metrics": None,
                                      "code": registered.direction, "link": registered.tracking_url,
                                      "clicks": clicks.get(registered.id, 0), "state": result.state})
        ledger = product_marketing.accounting_rows(db, {c.direction for c in studio} | {c["code"] for c in cards},
                                                   first, today)
        for card in cards:
            card["costs"] = product_marketing.product_costs(ledger.get(card["code"], ()), card["metrics"])
            card["gross"] = product_marketing.money_list(card["metrics"].gross) if card["metrics"] else []
            card["next_check"] = campaign_next_check(card)
        # Sales in the studio are recorded by explicit direction, not the lead status.
        studio_cards = [{"campaign": c, "metrics": lead_groups.get(c.key, empty_counts()),
                         "clicks": clicks.get(c.id, 0), "finance": product_marketing.studio_costs(ledger.get(c.direction, ()))}
                        for c in studio]
        numeric_ready = any(r.product == "numerology" and r.report is not None
                            and r.report.coverage == "existing_attribution" for r in reports)
        response = form_page(request, "growth_performance.html", user=operator, first=first, today=today, days=days,
                             overview=overview, cards=cards, studio_cards=studio_cards, created=created, food_link=food_link,
                             can_create=numeric_ready and len(registry) < LIMIT,
                             numeric_ready=numeric_ready, at_limit=len(registry) >= LIMIT,
                             products=product_marketing.PRODUCTS, offerings=product_marketing.OFFERINGS,
                             channels=product_marketing.CHANNELS, sources=SOURCES, mediums=MEDIUMS)
        response.headers.update({"Cache-Control": "private, no-store", "X-Robots-Tag": "noindex", "Vary": "Cookie"})
        return response


@router.post(PERFORMANCE_PATH)
def register_product_campaign(request: Request, csrf_token: str = Form(""),
                              label: str = Form("", max_length=120), source: str = Form("", max_length=40),
                              medium: str = Form("", max_length=40), slug: str = Form("", max_length=50)):
    verify_csrf(request, csrf_token)
    label = label.strip()
    if (not 3 <= len(label) <= 120 or any(ord(char) < 32 for char in label)
            or source not in SOURCES or medium not in MEDIUMS or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{2,49}", slug)):
        raise HTTPException(422, "Укажите название, канал, формат и латинский код кампании.")
    with session_factory()() as db:
        operator = require_operator(request, db)
        if operator.id.lower() not in finance_operator_ids():
            raise HTTPException(403, "Доступ только финансовой роли")
        operator_id = operator.id
    first, today, _, _ = period(datetime.now(UTC), 7)
    if not any(r.product == "numerology" and r.report is not None
               and r.report.coverage == "existing_attribution" for r in product_marketing.read_reports(first, today)):
        raise HTTPException(409, "Источник Numerology не подтвердил поддержку кампаний")
    with session_factory()() as db:
        operator = require_operator(request, db)
        if operator.id != operator_id or operator.id.lower() not in finance_operator_ids():
            raise HTTPException(403, "Доступ только финансовой роли")
        if db.scalar(select(func.count()).select_from(MarketingCampaign)) >= LIMIT:
            raise HTTPException(409, "Лимит кампаний достигнут")
        db.add(MarketingCampaign(actor_id=operator.id, label=label, source=source, medium=medium,
                                 slug=slug, destination=NUMEROLOGY_DESTINATION))
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "Кампания с такими UTM уже существует") from None
    return RedirectResponse(PERFORMANCE_PATH + "?created=true", status_code=303)


@router.post(PERFORMANCE_PATH + "/food-link")
def register_food_tracking_link(request: Request, csrf_token: str = Form(""),
                                code: str = Form("", max_length=16)):
    """Bind a short link only to an existing, remotely verified campaign.
    
    Uses the existing finance direction; no new bot campaign or ad purchase.
    """
    verify_csrf(request, csrf_token)
    if not product_marketing.FOOD_CODE.fullmatch(code):
        raise HTTPException(422, "Некорректная метка Food_Porn")
    with session_factory()() as db:
        operator = require_operator(request, db)
        if operator.id.lower() not in finance_operator_ids():
            raise HTTPException(403, "Доступ только финансовой роли")
        operator_id = operator.id
    first,today,_,_=period(datetime.now(UTC),90)
    campaigns = [campaign for result in product_marketing.read_reports(first,today)
                 if result.product == "food_porn" and result.report
                 and result.report.coverage == "existing_attribution"
                 for campaign in result.report.campaigns
                 if campaign.code == code and not campaign.archived]
    if len(campaigns)!=1:
        raise HTTPException(409, "Активная кампания не подтверждена Food_Porn")
    with session_factory()() as db:
        operator = require_operator(request, db)
        if operator.id != operator_id or operator.id.lower() not in finance_operator_ids():
            raise HTTPException(403, "Доступ только финансовой роли")
        existing = db.scalar(select(MarketingCampaign).where(
            MarketingCampaign.source==FOOD_TRACKED_SOURCE,
            MarketingCampaign.medium==FOOD_TRACKED_MEDIUM,
            MarketingCampaign.slug==code,
        ))
        if existing:
            if existing.destination!=FOOD_DESTINATION:
                raise HTTPException(409, "Метка занята")
            return RedirectResponse(PERFORMANCE_PATH + "?food_link=true",status_code=303)
        if db.scalar(select(func.count()).select_from(MarketingCampaign))>=LIMIT:
            raise HTTPException(409, "Лимит кампаний достигнут")
        db.add(MarketingCampaign(actor_id=operator_id,
            label=f"Food_Porn · {campaigns[0].offering} · {code}",source=FOOD_TRACKED_SOURCE,
            medium=FOOD_TRACKED_MEDIUM,slug=code,destination=FOOD_DESTINATION))
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409,"Ссылка уже создаётся; обновите страницу") from None
    return RedirectResponse(PERFORMANCE_PATH + "?food_link=true",status_code=303)
