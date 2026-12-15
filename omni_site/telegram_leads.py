"""Telegram lead intake for the public OmniFactory Studio website.

Purpose:
    Receive contact requests from /studio and forward them through Telegram's
    Bot API **on the server**, without exposing bot credentials in HTML/JS.

Installation:
    In server.py, after app is created:
        from omni_site.telegram_leads import router as studio_leads_router
        app.include_router(studio_leads_router)

Environment (required for actual Telegram delivery):
    OMNI_STUDIO_BOT_TOKEN: Telegram bot token from BotFather.
    OMNI_STUDIO_CHAT_ID:  numeric user/group chat ID where leads should arrive.

Security:
    Data length limits, Pydantic validation, HTML escaping, honeypot, and a
    lightweight per-IP cooldown. For public production deployments, add
    a shared (Redis) rate limiter and anti-abuse challenge at the edge.
"""

from __future__ import annotations

import asyncio
import html
import logging
import os
import time
from collections import defaultdict, deque

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.exc import SQLAlchemyError

from portal.db import lead_intake_configured, session_factory
from portal.models import GrowthLead

router = APIRouter(prefix="/studio/api", tags=["Studio Leads"])
logger = logging.getLogger(__name__)

# Lightweight process-local throttle; no database, so no alteration of CRM data.
_RATE_SECONDS = 600.0
_RATE_MAX = 3
_CLIENT_HITS: dict[str, deque[float]] = defaultdict(deque)
_RATE_LOCK = asyncio.Lock()


class StudioLead(BaseModel):
    """Untrusted browser input; field limits prevent oversized Telegram messages."""

    name: str = Field(min_length=2, max_length=100)
    contact: str = Field(min_length=4, max_length=200)
    topic: str = Field(min_length=2, max_length=160)
    message: str = Field(min_length=10, max_length=3000)
    website: str = Field(default="", max_length=200)
    consent: bool = False
    source_path: str = Field(default="/studio", max_length=200)
    utm_source: str = Field(default="", max_length=80)
    utm_medium: str = Field(default="", max_length=80)
    utm_campaign: str = Field(default="", max_length=80)

    @field_validator("name", "contact", "topic", "message")
    @classmethod
    def strip_and_validate(cls, value: str) -> str:
        """Disallow blank or control-only input even when raw length is valid."""
        clean = value.strip()
        if not clean or "\x00" in clean:
            raise ValueError("Invalid field value")
        return clean


def format_telegram_message(lead: StudioLead) -> str:
    """Escape all user fields before using Telegram's HTML parse mode."""
    def clean(value: str, limit: int = 100) -> str:
        return html.escape(value if len(value) <= limit else value[:limit - 1] + "…", quote=True)

    attribution = " / ".join(clean(value, 55) for value in (
        lead.utm_source.strip(), lead.utm_medium.strip(), lead.utm_campaign.strip(),
    ) if value)
    header = (
        "<b>◈ OMNIFACTORY · NEW LEAD</b>\n\n"
        f"<b>Имя:</b> {clean(lead.name)}\n"
        f"<b>Контакт:</b> {clean(lead.contact)}\n"
        f"<b>Направление:</b> {clean(lead.topic)}\n"
        f"<b>Страница:</b> {clean(lead.source_path)}\n"
        f"<b>Источник:</b> {attribution or 'Прямой переход'}\n\n"
        "<b>Задача:</b>\n"
    )
    # Keep Telegram under its size limit even when input needs heavy escaping.
    # The complete lead and attribution stay in CRM.
    remaining = 4096 - len(header.encode("utf-16-le")) // 2
    parts = []
    for char in lead.message:
        escaped = clean(char)
        remaining -= len(escaped.encode("utf-16-le")) // 2
        if remaining < 1:
            parts.append("…")
            break
        parts.append(escaped)
    return header + "".join(parts)


async def _check_rate_limit(client: str) -> None:
    """Permit at most three requests per 10 minutes for a process-local IP."""
    now = time.monotonic()
    async with _RATE_LOCK:
        # Bound memory growth by discarding stale IP entries during checks.
        if len(_CLIENT_HITS) > 10_000:
            for key in list(_CLIENT_HITS):
                hits = _CLIENT_HITS[key]
                while hits and now - hits[0] > _RATE_SECONDS:
                    hits.popleft()
                if not hits:
                    del _CLIENT_HITS[key]
        hits = _CLIENT_HITS[client]
        while hits and now - hits[0] > _RATE_SECONDS:
            hits.popleft()
        if len(hits) >= _RATE_MAX:
            raise HTTPException(status_code=429, detail="Too many requests")
        hits.append(now)


@router.post("/lead")
async def create_lead(lead: StudioLead, request: Request) -> dict[str, bool]:
    """Accept an enquiry once stored; Telegram is an optional operator notification."""
    # Bots filling the hidden field receive a generic success with no outbound request.
    if lead.website:
        return {"ok": True}

    if not lead.consent:
        raise HTTPException(status_code=422, detail="Consent required")

    if not lead_intake_configured():
        raise HTTPException(status_code=503, detail="Lead storage unavailable")

    token = os.getenv("OMNI_STUDIO_BOT_TOKEN", "").strip()
    chat_id = os.getenv("OMNI_STUDIO_CHAT_ID", "").strip()
    configured = bool(token and chat_id)

    # request.client.host is a connection IP. Do not blindly trust X-Forwarded-For.
    client_ip = request.client.host if request.client else "unknown"
    await _check_rate_limit(client_ip)

    try:
        with session_factory()() as db:
            saved = GrowthLead(name=lead.name, contact=lead.contact, topic=lead.topic,
                               message=lead.message, source_path=lead.source_path,
                               utm_source=lead.utm_source, utm_medium=lead.utm_medium,
                               utm_campaign=lead.utm_campaign,
                               telegram_status="pending" if configured else "not_configured")
            db.add(saved)
            db.flush()
            lead_id = saved.id
            db.commit()
    except Exception as exc:  # noqa: BLE001 (sanitize all failure paths)
        # Never put database credentials, SQL parameters or customer details in logs.
        logger.error("Studio lead storage failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Lead storage unavailable") from None

    if not configured:
        return {"ok": True}

    payload = {
        "chat_id": chat_id,
        "text": format_telegram_message(lead),
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    delivered = False
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(f"https://api.telegram.org/bot{token}/sendMessage", json=payload)
            response.raise_for_status()
            result = response.json()
            delivered = isinstance(result, dict) and result.get("ok") is True
    except (httpx.HTTPError, ValueError):
        logger.warning("Studio lead stored, but Telegram notification was not confirmed")
    try:
        with session_factory()() as db:
            saved = db.get(GrowthLead, lead_id)
            if saved is not None:
                saved.telegram_status = "sent" if delivered else "unconfirmed"
                db.commit()
    except SQLAlchemyError:
        # The lead was already committed. A secondary status-write failure must not invite a resubmit.
        logger.warning("Could not update Studio lead notification status")
    return {"ok": True}
