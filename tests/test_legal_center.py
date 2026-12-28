"""Public legal documents and PDF share exactly the same versioned data."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_account_security_center import db_ready  # noqa: F401

from omni_site.footer_store import PortalFooterLink, public_directory
from omni_site.legal_content import BY_SLUG, LANGUAGES, NOTICE, VERSION, localized
from omni_site.legal_routes import make_pdf, view
from portal.db import session_factory
from server import app


@pytest.mark.parametrize("lang", LANGUAGES)
def test_public_documents_and_pdf(lang):
    client = TestClient(app)
    center = client.get("/legal", params={"lang": lang})
    assert center.status_code == 200
    assert center.headers["content-language"] == lang
    assert "set-cookie" not in center.headers
    assert f'<html lang="{lang}">' in center.text
    assert VERSION in center.text
    assert len(view(lang)["documents"]) == len(BY_SLUG) == 7
    for doc in view(lang)["documents"]:
        url = f"/legal/{doc['slug']}"
        assert f'href="{url}?lang={lang}"' in center.text
        page = client.get(url, params={"lang": lang})
        assert page.status_code == 200
        assert page.headers["content-language"] == lang
        # HTML escaping is expected, check decoded response.
        from html import unescape

        text = unescape(page.text)
        for label, body in doc["sections"]:
            assert label in text and body in text
        assert doc["title"] in text and localized(NOTICE, lang) in text
        assert VERSION in text
        assert "set-cookie" not in page.headers
        pdf = client.get(url + "/pdf", params={"lang": lang})
        assert pdf.status_code == 200
        assert pdf.headers["content-type"] == "application/pdf"
        assert pdf.headers["content-language"] == lang
        assert pdf.headers["content-disposition"].startswith("attachment;")
        assert pdf.content.startswith(b"%PDF-") and len(pdf.content) > 20_000
        assert pdf.content == make_pdf(doc["slug"], lang)
        assert "set-cookie" not in pdf.headers


def test_ukrainian_primary_and_bounded_input():
    client = TestClient(app)
    assert client.get("/legal").headers["content-language"] == "uk"
    assert client.get("/legal?lang=xx").headers["content-language"] == "uk"
    assert client.get("/legal/not-found").status_code == 404
    assert client.get("/legal/not-found/pdf").status_code == 404
    assert client.post("/legal/offer").status_code == 405
    assert client.get("/legal?lang=" + "a" * 100).status_code == 422
    for old, target in {
        "/privacy": "privacy", "/privacy.html": "privacy", "/terms": "terms",
        "/offer": "offer", "/offer.html": "offer", "/refund": "offer", "/cookies": "cookies",
    }.items():
        response = client.get(old, params={"lang": "en"}, follow_redirects=False)
        assert response.status_code == 302
        assert response.headers["location"] == f"/legal/{target}?lang=en"


def test_core_legal_link_and_custom_cms_without_overwrite(db_ready):  # noqa: F811
    with session_factory()() as db:
        row = db.scalar(select(PortalFooterLink).where(PortalFooterLink.label == "Политика конфиденциальности"))
        row.href = "https://example.test/owner-custom"
        row.visible = True
        db.commit()
    client = TestClient(app)
    for url in ("/", "/services", "/studio", "/academy", "/sitemap"):
        page = client.get(url)
        assert page.status_code == 200
        assert 'href="/legal"' in page.text or 'href="/legal?lang=' in page.text
        if url not in ("/academy", "/sitemap"):
            assert "https://example.test/owner-custom" in page.text
    with session_factory()() as db:
        assert db.scalar(select(PortalFooterLink.href).where(
            PortalFooterLink.label == "Политика конфиденциальности")) == "https://example.test/owner-custom"


def test_legal_available_during_cms_outage(monkeypatch):
    def unavailable():
        raise RuntimeError("unavailable")

    monkeypatch.setattr("omni_site.footer_store.session_factory", unavailable)
    assert 'href="/legal"' in str(public_directory())
    assert TestClient(app).get("/legal/privacy").status_code == 200


def test_legal_before_registration(db_ready):  # noqa: F811
    response = TestClient(app).get("/account/register?lang=uk")
    assert response.status_code == 200
    assert 'href="/legal/privacy?lang=uk"' in response.text
    assert 'href="/legal/terms?lang=uk"' in response.text
    assert 'name="legal_consent"' not in response.text


def test_pdf_fonts_licensed():
    directory = Path(__file__).resolve().parents[1] / "omni_site/legal_fonts"
    assert all((directory / name).is_file() for name in
               ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf", "LICENSE.txt"))
    assert "Bitstream" in (directory / "LICENSE.txt").read_text()
