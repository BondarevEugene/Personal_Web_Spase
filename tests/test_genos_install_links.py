"""Public GEN-OS installation links stay separate from private release access."""
from html.parser import HTMLParser
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from server import app

CLIENT = TestClient(app)
INSTALL_ORIGIN = "https://gen-os-production.up.railway.app"
INSTALL = INSTALL_ORIGIN + "/install"
LANDINGS = ("/", "/projects", "/cases", "/studio")
LANGUAGES = {"ru", "uk", "en"}


class Links(HTMLParser):
    def __init__(self, markup):
        super().__init__()
        self.genos = []
        self.feed(markup)

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        values = dict(attrs)
        href = values.get("href", "")
        if href.startswith(INSTALL_ORIGIN):
            self.genos.append((href, values.get("hreflang")))


@pytest.mark.parametrize("path", LANDINGS + ("/services", "/journal", "/trust"))
def test_public_install_links_are_fixed_and_do_not_disclose_release_assets(path):
    response = CLIENT.get(path)
    assert response.status_code == 200
    links = Links(response.text).genos
    assert links
    for href, language in links:
        assert language in LANGUAGES
        assert href == INSTALL + "?lang=" + language
    assert "/releases/download/" not in response.text
    assert "/mobile/releases/gen-os/" not in response.text


@pytest.mark.parametrize("path", ("/", "/projects"))
def test_product_cards_explain_free_pwa_and_invitation_only_apk(path):
    page = CLIENT.get(path)
    assert page.status_code == 200
    assert {language for _, language in Links(page.text).genos} == LANGUAGES
    assert "iPhone" in page.text
    assert "Android" in page.text
    assert "PWA" in page.text
    assert "APK" in page.text
    assert "по приглашению" in page.text


def test_public_card_and_existing_paths_render_in_chromium():
    playwright_api = pytest.importorskip("playwright.sync_api")
    with playwright_api.sync_playwright() as playwright, playwright.chromium.launch() as browser:
        for width in (320, 390, 1440):
            context = browser.new_context(viewport={"width": width, "height": 900})
            page = context.new_page()

            def route_local(route):
                parsed = urlsplit(route.request.url)
                if parsed.netloc != "omni.test":
                    route.abort()
                    return
                path = parsed.path + ("?" + parsed.query if parsed.query else "")
                response = CLIENT.get(path)
                route.fulfill(
                    status=response.status_code,
                    content_type=response.headers.get("content-type", "text/plain"),
                    body=response.content,
                )

            page.route("**/*", route_local)
            for path in LANDINGS:
                page.goto("http://omni.test" + path, wait_until="domcontentloaded")
                links = page.locator(f'a[href="{INSTALL}?lang=ru"]')
                assert links.count() > 0, (path, width)
                playwright_api.expect(links.first).to_be_visible()
                assert links.first.evaluate(
                    "(el) => { const r = el.getBoundingClientRect(); return r.left >= -1 && r.right <= innerWidth + 1; }"
                ), (path, width)
                if path != "/studio":
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), (path, width)
                else:
                    # The existing Studio layout has unrelated horizontal overflow on narrow screens.
                    # The footer-only change must not introduce or widen it.
                    with_link = page.evaluate("document.documentElement.scrollWidth")
                    without_link = links.first.evaluate(
                        "(el) => { el.hidden = true; const w = document.documentElement.scrollWidth; "
                        "el.hidden = false; return w; }"
                    )
                    assert with_link <= max(width, without_link) + 1, (path, width)
                if path == "/":
                    card = page.locator(".of-genos-card")
                    playwright_api.expect(card).to_be_visible()
                    assert card.evaluate("(el) => el.scrollWidth <= el.clientWidth + 1"), width
                    for lang in LANGUAGES:
                        playwright_api.expect(card.locator(f'a[hreflang="{lang}"]')).to_be_visible()
                    playwright_api.expect(card.locator(".of-genos-platforms > span")).to_have_count(3)
                elif path == "/projects":
                    playwright_api.expect(page.get_by_role("heading", name="GEN-OS", exact=True)).to_be_visible()
            context.close()
