"""Public indexing endpoints. The canonical host must be explicitly configured."""
from __future__ import annotations

import os
from urllib.parse import quote, urlsplit
from xml.sax.saxutils import escape

from fastapi import APIRouter

from omni_site.academy_content import CURRICULUM, LANGUAGES
from omni_site.content_store import public_articles
from omni_site.legal_content import DOCUMENTS as LEGAL_DOCUMENTS
from portal.db import session_factory
from omni_site.case_library import CASES
from omni_site.services_catalog import SERVICES
from omni_site.trust_content import PAGES
from omni_site.solution_journeys import JOURNEYS
from fastapi.responses import PlainTextResponse, Response

router = APIRouter(tags=["Public Search Discovery"])
PUBLIC_PATHS = (
    "/", "/studio", "/projects", "/robotization", "/techkillers", "/journal", "/cases", "/services", "/cloud-integrations", "/trust", "/demo", "/demo/blueprint", "/academy", "/legal",
)
PRIVATE_PREFIXES = (
    "/account", "/support", "/api", "/bots", "/admin", "/cloud",
    "/dashboard", "/automation/studio", "/docs", "/redoc", "/openapi.json",
)


def canonical_origin(value: str) -> str | None:
    """Reject userinfo, fragments, ports outside URL syntax and path segments."""
    try:
        parsed = urlsplit(value.strip())
        if (parsed.scheme != "https" or not parsed.hostname
                or parsed.username or parsed.password
                or parsed.path not in {"", "/"} or parsed.query or parsed.fragment):
            return None
        if any(char.isspace() for char in value) or parsed.port == 0:
            return None
        # This origin is configured by the operator, never inferred from Host.
        return value.strip().rstrip("/")
    except ValueError:
        return None


@router.get("/robots.txt", include_in_schema=False)
def robots():
    origin = canonical_origin(os.getenv("OMNI_PUBLIC_BASE_URL", ""))
    lines = ["User-agent: *"]
    lines.extend("Disallow: " + prefix for prefix in PRIVATE_PREFIXES)
    # The public offer is not part of the private /cloud workspace.
    lines.extend(["Allow: /cloud-integrations$", "Allow: /", ""])
    if origin:
        lines.append("Sitemap: " + origin + "/sitemap.xml")
    return PlainTextResponse("\n".join(lines) + "\n")


@router.get("/sitemap.xml", include_in_schema=False)
def sitemap():
    origin = canonical_origin(os.getenv("OMNI_PUBLIC_BASE_URL", ""))
    if origin is None:
        return Response(status_code=404)
    with session_factory()() as db:
        articles = public_articles(db)
    paths = (*PUBLIC_PATHS, *(f"/journal/{quote(article.slug, safe='')}" for article in articles),
             *(f"/cases/{quote(item.slug, safe='')}" for item in CASES),
             *(f"/services/{quote(service.slug, safe='')}" for service in SERVICES),
             *(f"/trust/{quote(page.slug, safe='')}" for page in PAGES),
             *(f"/demo/{quote(journey.slug, safe='')}" for journey in JOURNEYS),
             *(f"/academy/{slug}" for slug in CURRICULUM),
             *(f"{path}?lang={lang}" for path in ("/academy", *(f"/academy/{slug}" for slug in CURRICULUM))
               for lang in LANGUAGES if lang != "ru"),
             *(f"/legal/{doc.slug}" for doc in LEGAL_DOCUMENTS),
             *(f"{path}?lang={lang}" for path in ("/legal", *(f"/legal/{doc.slug}" for doc in LEGAL_DOCUMENTS))
               for lang in LANGUAGES if lang != "uk"))
    urls = "\n".join(
        "  <url><loc>" + escape(origin + path) + "</loc></url>"
        for path in dict.fromkeys(paths)
    )
    body = '<?xml version="1.0" encoding="UTF-8"?>\n'
    body += '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
    body += urls + "\n</urlset>\n"
    return Response(body, media_type="application/xml", headers={"Cache-Control": "no-store"})
