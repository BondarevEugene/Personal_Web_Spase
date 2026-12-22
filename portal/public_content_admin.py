"""Operator-only journal editing and technical SEO readiness panel."""
from __future__ import annotations

import os
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from omni_site import editorial_entries as entries
from omni_site import editorial_media as images
from omni_site import editorial_storage as storage
from omni_site.content_store import (
    parse_sections,
    publish,
    published_article,
    restore_original,
    save_draft,
    section_json,
)
from omni_site.editorial import ARTICLE_BY_SLUG, ARTICLES, Section
from omni_site.editorial_format import format_body
from omni_site.search_discovery import canonical_origin
from omni_site.search_metrics import (
    MAX_REPORT_BYTES,
    parse_page_csv,
    report_summary,
    store_metrics,
)
from portal.db import session_factory
from portal.models import PublicArticleRevision
from portal.routes import form_page
from portal.security import verify_csrf
from portal.support_admin import require_operator

router = APIRouter(prefix="/support/content", tags=["Platform Editorial Control"])


def redirect_to(path: str):
    response = RedirectResponse(path, status_code=303)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
def content_dashboard(request: Request):
    return _content_dashboard(request)


def _content_dashboard(request: Request, media_status=None):
    with session_factory()() as db:
        operator = require_operator(request, db)
        records = {
            a.slug: db.get(PublicArticleRevision, a.slug)
            for a in ARTICLES
        }
        domain = canonical_origin(os.getenv("OMNI_PUBLIC_BASE_URL", ""))
        seo_checks = (
            ("Публичный HTTPS-домен", domain is not None),
            ("Статьи с исходным содержанием", len(ARTICLES) >= 3),
            ("Sitemap доступен после настройки домена", domain is not None),
        )
        return form_page(
            request, "public_content_dashboard.html",
            user=operator, articles=ARTICLES, revisions=records,
            entries=entries.list_entries(db), media_status=media_status or storage.status(),
            seo_checks=seo_checks, domain=domain,
            search_stats=report_summary(db),
            disclaimer="Поисковые показы, клики и заявки здесь не измеряются. "
                       "Для них требуется отдельный источник аналитики.",
        )


def _entry_page(request, operator, record=None, *, preview=False):
    metadata = entries.decode(record.draft_sections) if record else {
        "kind": "article", "topic": "", "keywords": "", "seo_title": "",
        "seo_description": "", "archived": False, "sections": (), "media": {},
    }
    response = form_page(
        request, "editorial_entry_editor.html", user=operator, record=record,
        metadata=metadata, kinds=entries.KINDS, preview=preview,
        revision=entries.revision_token(record) if record else "",
        current_public=entries.article_for(record) if record else None,
        preview_media=images.preview_links(record.slug, metadata["media"]) if record else {},
        format_body=format_body, media_status=storage.status(),
        legacy_media_count=entries.legacy_media_count(record) if record else 0,
    )
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


@router.get("/new", response_class=HTMLResponse)
def new_entry(request: Request):
    with session_factory()() as db:
        return _entry_page(request, require_operator(request, db))


@router.get("/entries/{slug}", response_class=HTMLResponse)
def edit_entry(request: Request, slug: str, preview: bool = False):
    with session_factory()() as db:
        operator = require_operator(request, db)
        record = entries.read_record(db, slug)
        if record is None:
            raise HTTPException(404, "Материал не найден")
        return _entry_page(request, operator, record, preview=preview)


def _entry_payload(kind, topic, keywords, seo_title, seo_description, heading, body):
    if len(heading) != len(body) or not 2 <= len(heading) <= 8:
        raise ValueError("Допустимо от 2 до 8 разделов")
    sections = tuple(
        Section(heading=h.strip(), body=b.strip()) for h, b in zip(heading, body)
        if h.strip() or b.strip()
    )
    return entries.encode(kind, topic, keywords, seo_title, seo_description, sections)


@router.post("/entries")
def create_entry(
    request: Request, heading: Annotated[list[str], Form()], body: Annotated[list[str], Form()],
    csrf_token: str = Form(""), slug: str = Form(""),
    title: str = Form(""), excerpt: str = Form(""), kind: str = Form(""),
    topic: str = Form(""), keywords: str = Form(""), seo_title: str = Form(""),
    seo_description: str = Form(""),
):
    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        operator = require_operator(request, db)
        try:
            payload = _entry_payload(kind, topic, keywords, seo_title, seo_description, heading, body)
            entries.create(db, slug, title, excerpt, payload, operator.id)
            db.commit()
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except (RuntimeError, IntegrityError) as exc:
            raise HTTPException(409, "Адрес уже занят") from exc
    return redirect_to("/support/content/entries/" + slug + "?preview=true")


@router.post("/entries/{slug}/save")
def save_entry(
    request: Request, slug: str, heading: Annotated[list[str], Form()], body: Annotated[list[str], Form()],
    csrf_token: str = Form(""), revision: str = Form(""),
    title: str = Form(""), excerpt: str = Form(""), kind: str = Form(""),
    topic: str = Form(""), keywords: str = Form(""), seo_title: str = Form(""),
    seo_description: str = Form(""),
):
    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        operator = require_operator(request, db)
        try:
            payload = _entry_payload(kind, topic, keywords, seo_title, seo_description, heading, body)
            entries.update(db, slug, revision, title, excerpt, payload, operator.id)
            db.commit()
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
    return redirect_to("/support/content/entries/" + slug + "?preview=true")


def _entry_action(request, slug, csrf_token, revision, confirm, action):
    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        operator = require_operator(request, db)
        if confirm != "yes":
            raise HTTPException(422, "Подтвердите действие")
        try:
            action(db, slug, revision, operator.id)
            db.commit()
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(409, str(exc)) from exc
    return redirect_to("/support/content/entries/" + slug)


@router.post("/entries/{slug}/publish")
def publish_entry(
    request: Request, slug: str, csrf_token: str = Form(""),
    revision: str = Form(""), confirm: str = Form(""),
):
    return _entry_action(request, slug, csrf_token, revision, confirm, entries.publish)


@router.post("/entries/{slug}/archive")
def archive_entry(
    request: Request, slug: str, csrf_token: str = Form(""),
    revision: str = Form(""), confirm: str = Form(""),
):
    return _entry_action(request, slug, csrf_token, revision, confirm, entries.archive)


@router.post("/entries/{slug}/media")
async def upload_entry_media(
    request: Request, slug: str, image: Annotated[UploadFile, File()],
    csrf_token: str = Form(""), revision: str = Form(""), slot: int = Form(0), alt: str = Form(""),
):
    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        operator_id = require_operator(request, db).id
    try:
        data = await image.read(images.MAX_UPLOAD + 1)
        await run_in_threadpool(
            _save_image, slug, revision, slot, alt, image.content_type or "", data, operator_id,
        )
    finally:
        await image.close()
    return redirect_to("/support/content/entries/" + slug + "?preview=true#private-preview")


def _save_image(slug, revision, slot, alt, content_type, data, operator_id):
    with session_factory()() as db:
        try:
            item = images.normalise(data, content_type, alt)
            entries.change_media(db, slug, revision, slot, operator_id, item)
            db.commit()
        except storage.StorageUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc


@router.post("/entries/{slug}/media/remove")
def remove_entry_media(
    request: Request, slug: str, csrf_token: str = Form(""), revision: str = Form(""),
    slot: int = Form(0),
):
    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        operator = require_operator(request, db)
        try:
            entries.change_media(db, slug, revision, slot, operator.id, None)
            db.commit()
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    return redirect_to("/support/content/entries/" + slug + "?preview=true#private-preview")


@router.get("/entries/{slug}/media/{slot}/{digest}", include_in_schema=False)
def private_entry_media(request: Request, slug: str, slot: int, digest: str):
    with session_factory()() as db:
        require_operator(request, db)
        try:
            blob = entries.read_media(db, slug, slot, digest, private=True)
        except storage.StorageUnavailable as exc:
            raise HTTPException(503, "Изображение временно недоступно") from exc
    if blob is None:
        raise HTTPException(404, "Image not found")
    return Response(blob, media_type="image/jpeg", headers={
        "Cache-Control": "private, no-store", "X-Robots-Tag": "noindex, nofollow",
        "X-Content-Type-Options": "nosniff",
    })


@router.post("/media/check", response_class=HTMLResponse)
def check_media_storage(request: Request, csrf_token: str = Form("")):
    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        require_operator(request, db)
    return _content_dashboard(request, storage.status(check=True))


@router.post("/entries/{slug}/media/migrate")
def migrate_entry_media(
    request: Request, slug: str, csrf_token: str = Form(""),
    revision: str = Form(""), confirm: str = Form(""),
):
    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        operator = require_operator(request, db)
        if confirm != "yes":
            raise HTTPException(422, "Подтвердите перенос изображений материала")
        try:
            entries.migrate_media(db, slug, revision, operator.id)
            db.commit()
        except storage.StorageUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    return redirect_to("/support/content/entries/" + slug + "?preview=true#private-preview")


@router.get("/{slug}", response_class=HTMLResponse)
def edit_article(request: Request, slug: str, preview: bool = False):
    original = ARTICLE_BY_SLUG.get(slug)
    if original is None:
        raise HTTPException(404, "Article not found")
    with session_factory()() as db:
        operator = require_operator(request, db)
        record = db.get(PublicArticleRevision, slug)
        draft_title = record.draft_title if record else original.title
        draft_excerpt = record.draft_excerpt if record else original.excerpt
        draft_sections = (
            parse_sections(record.draft_sections)
            if record else original.sections
        )
        current_public = published_article(db, slug)
        return form_page(
            request, "public_content_editor.html", user=operator,
            article=original, record=record, draft_title=draft_title,
            draft_excerpt=draft_excerpt, draft_sections=draft_sections,
            current_public=current_public, preview=preview,
        )


@router.post("/{slug}/save")
def save_article(
    request: Request, slug: str, heading: Annotated[list[str], Form()], body: Annotated[list[str], Form()],
    csrf_token: str = Form(""),
    title: str = Form(""), excerpt: str = Form(""),
):
    verify_csrf(request, csrf_token)
    if slug not in ARTICLE_BY_SLUG:
        raise HTTPException(404, "Article not found")
    if len(heading) != len(body) or not 2 <= len(heading) <= 8:
        raise HTTPException(422, "Invalid number of sections")
    try:
        sections = section_json(tuple(
            Section(heading=h, body=b) for h, b in zip(heading, body)
        ))
        with session_factory()() as db:
            operator = require_operator(request, db)
            save_draft(
                db, slug, title.strip(), excerpt.strip(), sections, operator.id,
            )
            db.commit()
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return redirect_to("/support/content/" + slug + "?preview=true")


@router.post("/{slug}/publish")
def publish_article(request: Request, slug: str, csrf_token: str = Form("")):
    verify_csrf(request, csrf_token)
    if slug not in ARTICLE_BY_SLUG:
        raise HTTPException(404, "Article not found")
    with session_factory()() as db:
        operator = require_operator(request, db)
        try:
            publish(db, slug, operator.id)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        db.commit()
    return redirect_to("/support/content/" + slug)


@router.post("/{slug}/restore")
def restore_article(request: Request, slug: str, csrf_token: str = Form("")):
    verify_csrf(request, csrf_token)
    if slug not in ARTICLE_BY_SLUG:
        raise HTTPException(404, "Article not found")
    with session_factory()() as db:
        require_operator(request, db)
        restore_original(db, slug)
        db.commit()
    return redirect_to("/support/content/" + slug)


@router.post("/search-console/import")
async def import_search_console(
    request: Request, report: Annotated[UploadFile, File()], csrf_token: str = Form(""),
    report_date: str = Form(""),
):
    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        require_operator(request, db)
        data = await report.read(MAX_REPORT_BYTES + 1)
        try:
            values = parse_page_csv(
                data, os.getenv("OMNI_PUBLIC_BASE_URL", ""), report_date,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        store_metrics(db, values)
        db.commit()
    return redirect_to("/support/content")
