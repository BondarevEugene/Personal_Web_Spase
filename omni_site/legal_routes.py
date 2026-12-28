"""Public legal center. Read-only, no account mutation or commercial acceptance."""
from __future__ import annotations

from functools import lru_cache
from io import BytesIO
from pathlib import Path
from threading import Lock
from xml.sax.saxutils import escape

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate

from omni_site.legal_content import (
    BY_SLUG,
    DOCUMENTS,
    LANGUAGES,
    NOTICE,
    SOURCES,
    UI,
    VERSION,
    language,
    localized,
)

BASE = Path(__file__).resolve().parent
router = APIRouter(tags=["Legal information"], include_in_schema=False)
templates = Jinja2Templates(directory=str(BASE / "templates"))
PDF_LOCK = Lock()
HEADERS = {"Cache-Control": "public, max-age=300", "X-Content-Type-Options": "nosniff"}


def view(lang: str) -> dict:
    lang = language(lang)
    return {
        "lang": lang,
        "ui": {key: localized(value, lang) for key, value in UI.items()},
        "notice": localized(NOTICE, lang),
        "version": VERSION,
        "languages": LANGUAGES,
        "documents": tuple({
            "slug": doc.slug, "title": localized(doc.title, lang),
            "summary": localized(doc.summary, lang),
            "sections": tuple((localized(section.title, lang), localized(section.body, lang))
                              for section in doc.sections),
            "sources": tuple(SOURCES[key] for key in doc.sources),
        } for doc in DOCUMENTS),
    }


@router.get("/legal", response_class=HTMLResponse)
def center(request: Request, lang: str = Query("uk", max_length=8)):
    return templates.TemplateResponse(
        request=request, name="legal_center.html",
        context={**view(lang), "document": None, "page_path": "/legal"},
        headers={**HEADERS, "Content-Language": language(lang)},
    )


@router.get("/legal/{slug}", response_class=HTMLResponse)
def document(request: Request, slug: str, lang: str = Query("uk", max_length=8)):
    if slug not in BY_SLUG:
        raise HTTPException(404, "Unknown document")
    ctx = view(lang)
    item = next(doc for doc in ctx["documents"] if doc["slug"] == slug)
    return templates.TemplateResponse(
        request=request, name="legal_center.html",
        context={**ctx, "document": item, "page_path": "/legal/" + slug},
        headers={**HEADERS, "Content-Language": language(lang)},
    )


@lru_cache(maxsize=21)
def make_pdf(slug: str, lang: str) -> bytes:
    """Render the exact same edition and content as the HTML document."""
    if slug not in BY_SLUG:
        raise ValueError("Unknown document")
    ctx = view(lang)
    item = next(doc for doc in ctx["documents"] if doc["slug"] == slug)
    ui = ctx["ui"]
    with PDF_LOCK:
        if "OmniLegal" not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont("OmniLegal", str(BASE / "legal_fonts" / "DejaVuSans.ttf")))
            pdfmetrics.registerFont(TTFont("OmniLegalBold", str(BASE / "legal_fonts" / "DejaVuSans-Bold.ttf")))
        body = ParagraphStyle(
            "body", fontName="OmniLegal", fontSize=10, leading=13.5,
            textColor=colors.HexColor("#202B38"), spaceAfter=8,
        )
        heading = ParagraphStyle(
            "heading", parent=body, fontName="OmniLegalBold", fontSize=13,
            leading=17, spaceBefore=8, spaceAfter=5, keepWithNext=True,
        )
        title = ParagraphStyle(
            "title", parent=heading, fontSize=23, leading=29, textColor=colors.HexColor("#172B43"),
        )
        notice = ParagraphStyle(
            "notice", parent=body, fontSize=9.5, leading=14, borderColor=colors.HexColor("#8A97AA"),
            borderPadding=10, borderWidth=0.7, backColor=colors.HexColor("#F2F5F9"),
            spaceAfter=14,
        )
        source = ParagraphStyle("source", parent=body, fontSize=8, leading=11, spaceAfter=4,
                                textColor=colors.HexColor("#15566F"), splitLongWords=True)
        story = [
            Paragraph(escape(item["title"]), title),
            Paragraph(escape(item["summary"]), body),
            Paragraph(escape(f'{ui["version"]}: {VERSION} | {ctx["lang"].upper()}'), body),
            Paragraph(escape(ctx["notice"]), notice),
        ]
        for label, text in item["sections"]:
            story.extend((Paragraph(escape(label), heading), Paragraph(escape(text), body)))
        story.append(Paragraph(escape(ui["sources"]), heading))
        for label, url in item["sources"]:
            story.append(Paragraph(f'<link href="{escape(url)}">{escape(label)}</link><br/>{escape(url)}', source))
        stream = BytesIO()
        pdf = SimpleDocTemplate(
            stream, pagesize=A4, leftMargin=42, rightMargin=42, topMargin=56,
            bottomMargin=46, title=item["title"], author="OmniFactory",
            subject=f"{ui['status']} · {VERSION}",
        )

        def frame(canvas, document):
            width, height = A4
            canvas.setFillColor(colors.HexColor("#152A42"))
            canvas.rect(0, height - 37, width, 37, fill=1, stroke=0)
            canvas.setFont("OmniLegalBold", 10)
            canvas.setFillColor(colors.white)
            canvas.drawString(45, height - 24, "OMNIFACTORY / LEGAL")
            canvas.setFillColor(colors.HexColor("#526275"))
            canvas.setFont("OmniLegal", 8)
            canvas.line(45, 38, width - 45, 38)
            canvas.drawString(45, 25, f"{VERSION} / {ctx['lang'].upper()}")
            canvas.drawRightString(width - 45, 25, str(document.page))

        pdf.build(story, onFirstPage=frame, onLaterPages=frame)
        return stream.getvalue()


@router.get("/legal/{slug}/pdf")
def download(slug: str, lang: str = Query("uk", max_length=8)):
    if slug not in BY_SLUG:
        raise HTTPException(404, "Unknown document")
    lang = language(lang)
    date = VERSION.split(" / ")[0]
    return Response(make_pdf(slug, lang), media_type="application/pdf", headers={
        **HEADERS,
        "Content-Language": lang,
        "Content-Disposition": f'attachment; filename="omnifactory-{slug}-{lang}-{date}.pdf"',
    })


# Legacy public names now resolve to the new informational edition, never old HTML.
def alias(slug: str):
    def handler(lang: str = Query("uk", max_length=8)):
        return RedirectResponse(f"/legal/{slug}?lang={language(lang)}", status_code=302)
    return handler


for old, target in {
    "/privacy": "privacy", "/privacy.html": "privacy", "/terms": "terms",
    "/offer": "offer", "/offer.html": "offer", "/refund": "offer", "/cookies": "cookies",
}.items():
    router.add_api_route(old, alias(target), methods=["GET"])
