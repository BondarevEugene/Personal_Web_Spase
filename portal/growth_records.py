"""Private Growth CRM card data, without public file routes or outbound URL fetches."""

from datetime import date
from pathlib import PurePosixPath
from urllib.parse import quote, urlencode, urlsplit

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import case, func, select
from starlette.datastructures import UploadFile

from portal.db import session_factory
from portal.growth_navigation import attention_context
from portal.models import Customer, GrowthLead, GrowthLeadRecord, utcnow
from portal.security import verify_csrf
from portal.support_admin import require_operator

router = APIRouter()
PRIORITIES = {"urgent": "Срочно", "high": "Высокий", "normal": "Обычный", "low": "Низкий"}
MAX_FILE = 2 * 1024 * 1024
MAX_MATERIALS = 12
MAX_STORED_BYTES = 8 * 1024 * 1024
_SIGNATURES = {
    ".pdf": lambda b: b.startswith(b"%PDF-"),
    ".png": lambda b: b.startswith(b"\x89PNG\r\n\x1a\n"),
    ".jpg": lambda b: b.startswith(b"\xff\xd8\xff"),
    ".jpeg": lambda b: b.startswith(b"\xff\xd8\xff"),
    ".webp": lambda b: b[:4] == b"RIFF" and b[8:12] == b"WEBP",
}


def priority_order():
    return case((GrowthLead.priority == "urgent", 0), (GrowthLead.priority == "high", 1),
                (GrowthLead.priority == "low", 3), else_=2)


def add_event(db, lead_id: str, actor_id: str, label: str):
    db.add(GrowthLeadRecord(lead_id=lead_id, actor_id=actor_id, kind="event", label=label))


def card_records(db, lead_id: str):
    records = select(GrowthLeadRecord).where(GrowthLeadRecord.lead_id == lead_id)
    materials = db.scalars(records.where(GrowthLeadRecord.kind.in_(("file", "link"))).order_by(
        GrowthLeadRecord.created_at.desc(), GrowthLeadRecord.id.desc(),
    )).all()
    events = db.execute(
        select(GrowthLeadRecord.label, GrowthLeadRecord.created_at, Customer.display_name)
        .outerjoin(Customer, Customer.id == GrowthLeadRecord.actor_id)
        .where(GrowthLeadRecord.lead_id == lead_id, GrowthLeadRecord.kind == "event")
        .order_by(GrowthLeadRecord.created_at.desc(), GrowthLeadRecord.id.desc()).limit(50),
    ).all()
    return materials, events


def card_redirect(request: Request, lead_id: str, result: str, anchor: str):
    params = {"lead": lead_id, "result": result, **attention_context(request.query_params)}
    return RedirectResponse(
        "/support/growth?" + urlencode(params) + "#" + anchor, status_code=303,
    )


def require_lead(db, lead_id: str, *, lock: bool = False):
    query = select(GrowthLead).where(GrowthLead.id == lead_id)
    lead = db.scalar(query.with_for_update() if lock else query)
    if lead is None:
        raise HTTPException(404, "Lead not found")
    return lead


@router.post("/{lead_id}/planning")
def update_planning(
    request: Request, lead_id: str, csrf_token: str = Form(""),
    priority: str = Form("", max_length=12), deadline: str = Form("", max_length=10),
    expected_update: str = Form("", max_length=32),
):
    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        operator = require_operator(request, db)
        lead = require_lead(db, lead_id, lock=True)
        try:
            end = date.fromisoformat(deadline) if deadline else None
            if (end and end.isoformat() != deadline) or priority not in PRIORITIES:
                raise ValueError
        except ValueError:
            return card_redirect(request, lead_id, "planning_invalid", "lead-planning")
        if lead.updated_at.isoformat() != expected_update:
            return card_redirect(request, lead_id, "step_conflict", "lead-planning")
        if lead.priority != priority:
            add_event(db, lead_id, operator.id, f"Приоритет: {PRIORITIES[priority]}")
        if lead.deadline != end:
            add_event(db, lead_id, operator.id,
                      f"Дедлайн: {end.strftime('%d.%m.%Y')}" if end else "Дедлайн снят")
        lead.priority, lead.deadline = priority, end
        lead.updated_at = utcnow()
        db.commit()
    return card_redirect(request, lead_id, "planning_saved", "lead-planning")


def _safe_link(value: str) -> bool:
    if any(ord(char) < 33 or ord(char) == 127 for char in value) or "\\" in value:
        return False
    try:
        parsed = urlsplit(value)
        return bool(parsed.scheme == "https" and parsed.hostname and not parsed.username
                    and not parsed.password and parsed.port in (None, 443))
    except ValueError:
        return False


def _material_capacity(db, lead_id: str, extra: int = 0) -> bool:
    count, current_size = db.execute(
        select(func.count(), func.coalesce(func.sum(GrowthLeadRecord.size), 0))
        .where(GrowthLeadRecord.lead_id == lead_id, GrowthLeadRecord.kind.in_(("file", "link"))),
    ).one()
    return count < MAX_MATERIALS and current_size + extra <= MAX_STORED_BYTES


@router.post("/{lead_id}/links")
def attach_link(request: Request, lead_id: str, csrf_token: str = Form(""),
                label: str = Form("", max_length=120), url: str = Form("", max_length=2048)):
    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        operator = require_operator(request, db)
        require_lead(db, lead_id, lock=True)
        label, url = label.strip(), url.strip()
        if not label or "\x00" in label or not _safe_link(url):
            return card_redirect(request, lead_id, "link_invalid", "lead-materials")
        if not _material_capacity(db, lead_id):
            return card_redirect(request, lead_id, "material_limit", "lead-materials")
        db.add(GrowthLeadRecord(lead_id=lead_id, actor_id=operator.id, kind="link", label=label, url=url))
        add_event(db, lead_id, operator.id, "Добавлена ссылка")
        db.commit()
    return card_redirect(request, lead_id, "material_saved", "lead-materials")


@router.post("/{lead_id}/files")
async def attach_file(request: Request, lead_id: str):
    with session_factory()() as db:
        require_operator(request, db)
        require_lead(db, lead_id)
    length = request.headers.get("content-length", "")
    if not length.isascii() or not length.isdecimal() or len(length) > 10 or int(length) > MAX_FILE + 65536:
        return card_redirect(request, lead_id, "file_invalid", "lead-materials")
    async with request.form(max_files=1, max_fields=2, max_part_size=4096) as form:
        csrf_token = form.get("csrf_token")
        verify_csrf(request, csrf_token if isinstance(csrf_token, str) else "")
        upload = form.get("attachment")
        if not isinstance(upload, UploadFile):
            return card_redirect(request, lead_id, "file_invalid", "lead-materials")
        name = PurePosixPath((upload.filename or "").replace("\\", "/")).name.strip()[:120]
        signature = _SIGNATURES.get(PurePosixPath(name).suffix.lower())
        payload = await upload.read(MAX_FILE + 1)
        if not name or any(ord(c) < 32 for c in name) or len(payload) > MAX_FILE or not signature or not signature(payload):
            return card_redirect(request, lead_id, "file_invalid", "lead-materials")

    with session_factory()() as db:
        operator = require_operator(request, db)
        require_lead(db, lead_id, lock=True)
        if not _material_capacity(db, lead_id, len(payload)):
            return card_redirect(request, lead_id, "material_limit", "lead-materials")
        db.add(GrowthLeadRecord(
            lead_id=lead_id, actor_id=operator.id, kind="file", label=name, payload=payload, size=len(payload),
        ))
        add_event(db, lead_id, operator.id, "Прикреплён файл")
        db.commit()
    return card_redirect(request, lead_id, "material_saved", "lead-materials")


@router.get("/{lead_id}/files/{record_id}")
def download_file(request: Request, lead_id: str, record_id: str):
    with session_factory()() as db:
        require_operator(request, db)
        record = db.scalar(select(GrowthLeadRecord).where(
            GrowthLeadRecord.id == record_id, GrowthLeadRecord.lead_id == lead_id, GrowthLeadRecord.kind == "file",
        ))
        if record is None or record.payload is None:
            raise HTTPException(404, "File not found")
        return Response(record.payload, media_type="application/octet-stream", headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(record.label, safe=""),
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        })
