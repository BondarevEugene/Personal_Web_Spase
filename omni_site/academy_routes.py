"""Public, read-only learning routes and bounded downloads."""
from __future__ import annotations

import csv
import io
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.templating import Jinja2Templates

from omni_site.academy_content import (
    LANGUAGES,
    TRACKS,
    Lesson,
    catalog,
    find,
    labels,
    language,
)
from omni_site.academy_ui import UI

router = APIRouter(tags=["OmniFactory Academy"])
templates = Jinja2Templates(directory=str(Path(__file__).with_name("templates")))

DOWNLOAD_HEADERS = {"X-Content-Type-Options": "nosniff", "Cache-Control": "public, max-age=3600"}


def common(lang: str) -> dict:
    lang = language(lang)
    return {"lang": lang, "ui": UI[lang], "languages": LANGUAGES, "tracks": labels(lang)}


def get_lesson(lang: str, slug: str) -> Lesson:
    lesson = next((item for item in catalog(language(lang)) if item.slug == slug), None)
    if lesson is None:
        raise HTTPException(404, "Academy material not found")
    return lesson


@router.get("/academy", response_class=HTMLResponse)
def academy_home(
    request: Request, lang: str = "ru", q: str = Query("", max_length=100),
    track: str = Query("", max_length=32),
):
    lang = language(lang)
    selected = track if track in TRACKS else ""
    all_lessons = catalog(lang)
    return templates.TemplateResponse(
        request=request, name="academy_home.html",
        context={
            **common(lang), "all_lessons": all_lessons, "lessons": find(lang, q, selected),
            "q": q.strip(), "selected": selected, "total_minutes": sum(x.minutes for x in all_lessons),
            "page_path": "/academy",
        },
        headers={"Content-Language": lang, "Cache-Control": "public, max-age=300"},
    )


@router.get("/academy/{slug}", response_class=HTMLResponse)
def academy_lesson(request: Request, slug: str, lang: str = "ru"):
    lang = language(lang)
    lesson = get_lesson(lang, slug)
    all_lessons = catalog(lang)
    index = lesson.number - 1
    return templates.TemplateResponse(
        request=request, name="academy_lesson.html",
        context={
            **common(lang), "lesson": lesson, "total": len(all_lessons),
            "previous": all_lessons[index - 1] if index > 0 else None,
            "next_lesson": all_lessons[index + 1] if index + 1 < len(all_lessons) else None,
            "page_path": "/academy/" + lesson.slug,
        },
        headers={"Content-Language": lang, "Cache-Control": "public, max-age=300"},
    )


def render_markdown(lesson: Lesson, lang: str, filled: bool) -> str:
    ui = UI[lang]
    parts = [f"# {lesson.number:02d}. {lesson.title}", ui["version"], ui["notice"],
             f"**{ui['document']}:** {ui['example'] if filled else ui['template']}",
             lesson.summary, f"## {ui['reading']}", *lesson.theory,
             f"## {ui['filled'] if filled else ui['fields']}"]
    for field in lesson.fields:
        parts.extend((f"### {field.label}", f"{ui['hint']}: {field.hint}",
                      field.example if filled else ui["fill"]))
    parts.extend((f"## {ui['practice']}", lesson.exercise, f"## {ui['checklist']}",
                  *(f"- [ ] {check}" for check in lesson.checks), f"## {ui['sources']}",
                  *(f"- {title}: {url}" for title, url in lesson.sources)))
    return "\n\n".join(parts) + "\n"


def render_csv(lesson: Lesson, lang: str, filled: bool) -> bytes:
    ui = UI[lang]
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow((ui["field"], ui["hint"], ui["example"] if filled else ui["your_value"]))
    for field in lesson.fields:
        writer.writerow((field.label, field.hint, field.example if filled else ""))
    # UTF-8 BOM allows Cyrillic labels to open cleanly in spreadsheet software.
    return stream.getvalue().encode("utf-8-sig")


def attachment(content: str | bytes, filename: str, mime: str, lang: str) -> Response:
    return Response(content, media_type=mime, headers={
        **DOWNLOAD_HEADERS, "Content-Language": lang,
        "Content-Disposition": f'attachment; filename="{filename}"',
    })


@router.get("/academy/download/{slug}/{kind}/{file_format}", include_in_schema=False)
def academy_download(slug: str, kind: str, file_format: str, lang: str = "ru"):
    lang = language(lang)
    if kind not in {"template", "example"} or file_format not in {"md", "csv"}:
        raise HTTPException(404, "Unknown Academy download")
    lesson = get_lesson(lang, slug)
    stem = f"omni-academy-{lesson.number:02d}-{lesson.slug}-{kind}-{lang}"
    filled = kind == "example"
    if file_format == "csv":
        return attachment(render_csv(lesson, lang, filled), stem + ".csv", "text/csv", lang)
    return attachment(render_markdown(lesson, lang, filled), stem + ".md", "text/plain", lang)


@router.get("/academy/package/{kind}/{file_format}", include_in_schema=False)
def academy_package(kind: str, file_format: str, lang: str = "ru"):
    lang = language(lang)
    if kind not in {"template", "example"} or file_format not in {"zip", "txt"}:
        raise HTTPException(404, "Unknown Academy package")
    filled = kind == "example"
    lessons = catalog(lang)
    stem = f"omni-academy-project-{kind}-{lang}"
    header = f"# {UI[lang]['package']}\n\n{UI[lang]['notice']}\n\n"
    if file_format == "txt":
        content = header + "\n\n".join(render_markdown(item, lang, filled) for item in lessons)
        return attachment(content, stem + ".txt", "text/plain", lang)
    data = io.BytesIO()
    with ZipFile(data, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("README.txt", header + UI[lang]["pack_copy"])
        for item in lessons:
            prefix = f"{item.number:02d}-{item.slug}"
            archive.writestr(prefix + ".md", render_markdown(item, lang, filled))
            archive.writestr(prefix + ".csv", render_csv(item, lang, filled))
    return attachment(data.getvalue(), stem + ".zip", "application/zip", lang)
