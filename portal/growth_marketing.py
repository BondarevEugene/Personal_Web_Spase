"""Operator campaign workspace. Explicit owner-defined links, real CRM facts."""

import re
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from portal.accounting_register import money
from portal.bot_finance import finance_operator_ids
from portal.db import session_factory
from portal.marketing_campaigns import (
    KYIV,
    LIMIT,
    MEDIUMS,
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
        campaigns = db.scalars(select(MarketingCampaign).order_by(MarketingCampaign.created_at.desc())).all()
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
                             targets=TARGETS, saved=saved, at_limit=len(campaigns) >= LIMIT,
                             click_count=sum(clicks.values()))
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
        if campaign is None or campaign.destination not in TARGETS:
            raise HTTPException(404)
        target = campaign.landing_path
        if request.method == "GET":
            record_click(db, campaign.id, datetime.now(KYIV).date())
            db.commit()
    return RedirectResponse(target, status_code=303, headers={
        "Cache-Control": "no-store", "X-Robots-Tag": "noindex", "Referrer-Policy": "no-referrer",
    })
