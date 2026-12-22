"""Showcase navigation, editorial copy and primary conversion path."""
from pathlib import Path

from fastapi.testclient import TestClient

from omni_site.creative_store import HOME_HERO_ORIGINAL, HOME_SUMMARY_ORIGINAL, render_home_hero
from server import app

ROOT = Path(__file__).resolve().parents[1]
CLIENT = TestClient(app)


def test_homepage_uses_one_primary_action_and_real_case_routes():
    response = CLIENT.get("/")
    assert response.status_code == 200
    html = response.text
    hero = html.split('<section class="of-wrap of-hero"', 1)[1].split("</section>", 1)[0]
    assert html.count("<h1>") == 1
    assert hero.count('class="of-primary"') == 1
    assert 'href="/studio?from_page=%2F&amp;form=1#contact"' in hero
    assert 'href="#cases"' in hero
    assert 'id="cases"' in html
    assert "Сценарий автоматизации" in hero
    assert 'class="of-orbits"' in hero
    assert "of-linkline" not in hero
    for path in ("/cases/food-porn", "/cases/client-workspace", "/cases/graph-studio"):
        assert f'href="{path}"' in html
        assert CLIENT.get(path).status_code == 200
    studio = CLIENT.get("/studio")
    assert studio.status_code == 200
    assert 'id="contact"' in studio.text and 'id="lead-form"' in studio.text


def test_editorial_override_still_matches_markup_and_escapes_input():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    assert html.count(HOME_HERO_ORIGINAL) == 1
    assert html.count(HOME_SUMMARY_ORIGINAL) == 1
    edited = render_home_hero(html, ("Первый абзац | Второй абзац", "<em>Новый текст</em>"))
    assert HOME_HERO_ORIGINAL not in edited
    assert '<h1>Первый абзац<br><span class="gradient-text">Второй абзац</span></h1>' in edited
    assert "&lt;em&gt;Новый текст&lt;/em&gt;" in edited
    assert 'href="/studio?from_page=%2F&amp;form=1#contact"' in edited


def test_mobile_menu_uses_native_details_with_working_routes():
    markup = CLIENT.get("/").text.split('<details class="of-mobile-menu">', 1)[1].split("</details>", 1)[0]
    assert "<summary>Меню</summary>" in markup
    for route in ("/services", "/cases", "/demo", "/account/login"):
        assert f'href="{route}"' in markup
        assert CLIENT.get(route).status_code == 200


def test_showcase_styles_do_not_leak_to_client_login():
    page = CLIENT.get("/account/login")
    assert page.status_code == 200
    assert 'class="of-home"' not in page.text
    assert "home_page.bundle.css" not in page.text
