"""Academy is public, localized and read-only with editable, usable resources."""

import csv
import io
from pathlib import Path
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from omni_site.academy_content import CURRICULUM, LANGUAGES, TRACKS, catalog
from omni_site.academy_ui import UI
from portal.project_attachments import checked_data
from server import app

CLIENT = TestClient(app)


@pytest.mark.parametrize("lang", LANGUAGES)
def test_localized_learning_map_and_each_lesson(lang):
    home = CLIENT.get("/academy", params={"lang": lang})
    assert home.status_code == 200
    assert home.headers["content-language"] == lang
    assert f'<html lang="{lang}">' in home.text
    assert UI[lang]["heading"] in home.text
    assert UI[lang]["case_warning"] in home.text
    assert len(catalog(lang)) == 12
    assert {x.track for x in catalog(lang)} == set(TRACKS)
    for lesson in catalog(lang):
        assert f"/academy/{lesson.slug}?lang={lang}" in home.text
        response = CLIENT.get(f"/academy/{lesson.slug}", params={"lang": lang})
        assert response.status_code == 200
        assert f'<html lang="{lang}">' in response.text
        assert lesson.title in response.text
        assert all(field.label in response.text for field in lesson.fields)
        assert response.text.count('type="checkbox"') == 3
        for code in LANGUAGES:
            assert f'/academy/{lesson.slug}?lang={code}' in response.text
        for title, url in lesson.sources:
            assert url in response.text


@pytest.mark.parametrize("lang", LANGUAGES)
def test_filter_search_empty_and_html_escape(lang):
    result = CLIENT.get("/academy", params={"lang": lang, "track": "business"})
    assert result.status_code == 200
    resources = result.text.split('class="academy-library-grid"', 1)[1].split("</section>", 1)[0]
    assert resources.count('class="academy-resource"') == 2
    assert f"/academy/process?lang={lang}" in resources
    assert f"/academy/brd?lang={lang}" in resources
    response = CLIENT.get("/academy", params={"lang": lang, "q": "SRS", "track": "systems"})
    assert "SRS" in response.text
    assert 'class="academy-resource"' in response.text
    empty = CLIENT.get("/academy", params={"lang": lang, "q": "<script>xyzzy</script>"})
    assert UI[lang]["empty"] in empty.text
    assert "&lt;script&gt;xyzzy&lt;/script&gt;" in empty.text
    assert "<script>xyzzy</script>" not in empty.text
    assert CLIENT.get("/academy", params={"q": "a" * 101}).status_code == 422


@pytest.mark.parametrize("lang", LANGUAGES)
def test_downloads_actual_templates_examples_and_project_pack(lang):
    lessons = catalog(lang)
    for lesson in lessons:
        path = f"/academy/download/{lesson.slug}"
        blank = CLIENT.get(f"{path}/template/md", params={"lang": lang})
        example = CLIENT.get(f"{path}/example/md", params={"lang": lang})
        assert blank.status_code == example.status_code == 200
        assert "attachment" in blank.headers["content-disposition"]
        assert blank.headers["x-content-type-options"] == "nosniff"
        assert UI[lang]["fill"] in blank.text
        assert lesson.fields[0].example not in blank.text
        assert lesson.fields[0].example in example.text
        for kind in ("template", "example"):
            response = CLIENT.get(f"{path}/{kind}/csv", params={"lang": lang})
            assert response.status_code == 200
            rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
            assert len(rows) == len(lesson.fields) + 1
            assert all(len(row) == 3 for row in rows)
            assert rows[1][2] == (lesson.fields[0].example if kind == "example" else "")
    for kind in ("template", "example"):
        zip_response = CLIENT.get(f"/academy/package/{kind}/zip", params={"lang": lang})
        assert zip_response.status_code == 200
        assert zip_response.headers["content-type"] == "application/zip"
        with ZipFile(io.BytesIO(zip_response.content)) as bundle:
            assert len(bundle.namelist()) == 25
            assert all(not name.startswith("/") and ".." not in name for name in bundle.namelist())
            assert bundle.testzip() is None
            assert "README.txt" in bundle.namelist()
            for lesson in lessons:
                filename = f"{lesson.number:02d}-{lesson.slug}.md"
                assert lesson.title in bundle.read(filename).decode()
    text = CLIENT.get("/academy/package/template/txt", params={"lang": lang})
    assert text.status_code == 200
    assert checked_data("project.txt", text.content) == "text/plain"
    assert all(lesson.title in text.text for lesson in lessons)
    assert len(text.content) < 2 * 1024 * 1024


def test_public_navigation_sitemap_and_bad_paths(monkeypatch):
    for route in ("/", "/studio", "/services", "/sitemap"):
        response = CLIENT.get(route)
        assert response.status_code == 200
        assert 'href="/academy"' in response.text
    monkeypatch.setenv("OMNI_PUBLIC_BASE_URL", "https://example.org")
    sitemap = CLIENT.get("/sitemap.xml")
    assert sitemap.status_code == 200
    for slug in CURRICULUM:
        assert f"https://example.org/academy/{slug}?lang=uk" in sitemap.text
        assert f"https://example.org/academy/{slug}?lang=en" in sitemap.text
    assert "/academy/download/" not in sitemap.text
    for url in ("/academy/nonexistent", "/academy/download/charter/invalid/md",
                "/academy/download/nope/template/md", "/academy/download/charter/template/exe",
                "/academy/package/invalid/zip"):
        assert CLIENT.get(url).status_code == 404
    response = CLIENT.get("/academy", params={"lang": "xx"})
    assert response.headers["content-language"] == "ru"
    assert CLIENT.get("/studio-assets/academy.css").status_code == 200


def test_locale_packs_have_the_same_case_and_identifiers():
    base = Path(__file__).resolve().parents[1] / "omni_site" / "academy"
    for lang in LANGUAGES:
        lessons = catalog(lang)
        raw = (base / f"{lang}.txt").read_text(encoding="utf-8")
        for shared in ("ORD-01", "G-01", "BR-01", "REQ-01", "REQ-02", "REQ-03",
                       "NFR-01", "ADR-01", "US-01", "TC-01", "TC-02", "TC-03", "TC-04"):
            assert shared in raw
        assert all(len(item.theory) == 2 and len(item.fields) == 4 for item in lessons)


def test_academy_browser_roundtrip(tmp_path, monkeypatch):
    """Real browser smoke: all 39 locale pages at 320/390/1440, search and downloads."""
    import os
    import socket
    import time
    from threading import Thread

    import uvicorn

    playwright = pytest.importorskip("playwright.sync_api")
    from portal.db import engine, session_factory

    url = "sqlite:///" + (tmp_path / "academy-browser.sqlite3").as_posix()
    monkeypatch.setenv("OMNI_PORTAL_DATABASE_URL", url)
    monkeypatch.setenv("OMNI_PORTAL_MIGRATION_URL", url)
    engine.cache_clear()
    session_factory.cache_clear()
    try:
        with socket.socket() as listener, playwright.sync_playwright() as browser_api:
            binary = os.getenv("OMNI_TEST_CHROMIUM") or browser_api.chromium.executable_path
            if not Path(binary).exists():
                pytest.skip("Chromium missing")
            listener.bind(("127.0.0.1", 0))
            origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
            server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="warning"))
            thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 5
                while not server.started and thread.is_alive() and time.monotonic() < deadline:
                    time.sleep(0.02)
                assert server.started
                with browser_api.chromium.launch(
                    executable_path=binary, args=["--no-sandbox", "--disable-dev-shm-usage"],
                ) as browser:
                    for width in (320, 390, 1440):
                        page = browser.new_page(viewport={"width": width, "height": 900})
                        page.route("**/*", lambda route: (
                            route.continue_() if route.request.url.startswith(origin) else route.abort()
                        ))
                        errors = []
                        page.on("pageerror", lambda error, errors=errors: errors.append(str(error)))
                        for lang in LANGUAGES:
                            for path in ("", *(f"/{slug}" for slug in CURRICULUM)):
                                response = page.goto(f"{origin}/academy{path}?lang={lang}")
                                assert response and response.status == 200
                                assert page.locator("html").get_attribute("lang") == lang
                                assert page.evaluate(
                                    "document.documentElement.scrollWidth <= innerWidth"
                                ), (width, lang, path)
                                # Verify visible enabled controls stay in the viewport horizontally
                                # and have legible contrast against their background.
                                bad = page.locator(".academy-button, .academy-languages a").evaluate_all(
                                    r"""elements => elements.filter(el => {
                                    const box=el.getBoundingClientRect(),s=getComputedStyle(el);
                                    if (!box.width || !box.height) return false;
                                    let bg=s.backgroundColor, node=el;
                                    while (bg === 'rgba(0, 0, 0, 0)' && node.parentElement) {
                                      node=node.parentElement; bg=getComputedStyle(node).backgroundColor;
                                    }
                                    const rgb=v=>v.match(/[\d.]+/g).slice(0,3).map(Number);
                                    const lum=v=>rgb(v).map(n=>n/255).map(x=>x<=.04045?x/12.92:
                                        ((x+.055)/1.055)**2.4).reduce((a,v,i)=>a+v*[.2126,.7152,.0722][i],0);
                                    const a=lum(s.color), b=lum(bg);
                                    return box.left < -1 || box.right > innerWidth+1 ||
                                      (Math.max(a,b)+.05)/(Math.min(a,b)+.05)<4.5;
                                    }).map(el=>el.textContent.trim())"""
                                )
                                assert not bad, (width, lang, path, bad)
                        page.goto(f"{origin}/academy?lang=uk")
                        page.locator("#academy-track").select_option("business")
                        page.locator("button[type=submit]").click()
                        assert page.locator(".academy-resource").count() == 2
                        page.locator(".academy-resource .primary").first.click()
                        assert "/academy/process?" in page.url
                        page.locator(".academy-checks input").first.check()
                        assert page.locator(".academy-checks input").first.is_checked()
                        with page.expect_download() as download:
                            page.locator(".academy-downloads .primary").click()
                        assert download.value.suggested_filename.endswith("-uk.md")
                        page.locator(".academy-languages a[hreflang=en]").click()
                        assert page.locator("html").get_attribute("lang") == "en"
                        assert "/academy/process?" in page.url
                        assert errors == []
                        # Check the existing homepage entry point on mobile too.
                        page.goto(origin)
                        if width < 600:
                            page.locator(".of-mobile-menu summary").click()
                            page.locator(".of-mobile-menu a[href='/academy']").click()
                        else:
                            page.locator(".of-desktop-nav a[href='/academy']").click()
                        assert "/academy" in page.url
                        page.close()
            finally:
                server.should_exit = True
                thread.join(timeout=5)
    finally:
        engine().dispose()
        engine.cache_clear()
        session_factory.cache_clear()
