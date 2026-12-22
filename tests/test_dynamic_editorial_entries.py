"""Real editorial CMS lifecycle, publication privacy, conflicts and filtering."""
from __future__ import annotations

import io
import os
import re
import socket
import time
from pathlib import Path
from threading import Thread

import pytest
import uvicorn
from fastapi.testclient import TestClient
from PIL import Image
from test_public_content_control_seo import (  # noqa: F401
    csrf,
    db_ready,
    operator_account,
    register,
)

from omni_site.editorial import ARTICLES
from omni_site.editorial_media import MAX_IMAGE, MAX_UPLOAD
from portal.db import session_factory
from portal.models import PublicArticleRevision
from server import app

SLUG = "editorial-checklist-test"
EDIT = "/support/content/entries/" + SLUG
PUBLIC = "/journal/" + SLUG
TITLE = "Практическая памятка для проверки сценария"


def payload(client):
    return {
        "csrf_token": csrf(client, "/support/content/new"),
        "slug": SLUG, "title": TITLE,
        "excerpt": "Контрольный пример редакции для проверки реального отображения страницы.",
        "kind": "guide", "topic": "Автоматизация", "keywords": "python, проверки",
        "seo_title": "Проверка сценария", "seo_description": "Проверяем сценарий перед запуском.",
        "heading": ["Подготовка сценария", "Результат проверки", "", "", "", "", "", ""],
        "body": [
            "Проверьте входные значения и ожидаемое поведение каждого шага сценария.",
            "<script>alert(1)</script> Сравните полученный ответ с ожидаемым результатом.",
            "", "", "", "", "", "",
        ],
    }


def edit_fields(client, path=EDIT):
    response = client.get(path)
    assert response.status_code == 200
    revision = re.search(r'name="revision" value="([^"]+)"', response.text).group(1)
    return {"csrf_token": client.cookies["omni_portal_csrf"], "revision": revision}


def action(client, verb, *, checked=True):
    fields = edit_fields(client)
    if checked:
        fields["confirm"] = "yes"
    return client.post(EDIT + "/" + verb, data=fields, follow_redirects=False)


def test_new_material_lifecycle_and_public_visibility(db_ready, monkeypatch):  # noqa: F811
    editor = operator_account(db_ready, monkeypatch)
    monkeypatch.setenv("OMNI_PUBLIC_BASE_URL", "https://omni.example.com")
    public = TestClient(app)
    outsider = register("secondreader")
    assert "/support/content/new" in editor.get("/support/content").text
    data = payload(editor)
    saved = editor.post("/support/content/entries", data=data, follow_redirects=False)
    assert saved.status_code == 303, saved.text
    assert saved.headers["location"] == EDIT + "?preview=true"
    preview = editor.get(EDIT + "?preview=true")
    assert preview.headers["cache-control"] == "no-store"
    assert preview.headers["x-robots-tag"] == "noindex, nofollow"
    assert "ПРЕДПРОСМОТР · НЕ ПУБЛИЧНЫЙ" in preview.text and TITLE in preview.text
    assert outsider.get(EDIT + "?preview=true").status_code == 403
    assert public.get(EDIT + "?preview=true").status_code == 401
    assert public.get(PUBLIC).status_code == 404
    assert SLUG not in public.get("/journal").text
    assert SLUG not in public.get("/sitemap.xml").text
    assert action(editor, "publish", checked=False).status_code == 422
    assert public.get(PUBLIC).status_code == 404
    assert action(editor, "publish").status_code == 303

    detail = public.get(PUBLIC)
    assert detail.status_code == 200
    assert TITLE in detail.text and 'name="description" content="Проверяем сценарий перед запуском."' in detail.text
    assert '<link rel="canonical" href="https://omni.example.com' + PUBLIC + '">' in detail.text
    assert '<script>alert(1)</script>' not in detail.text
    assert '&lt;script&gt;alert(1)&lt;/script&gt;' in detail.text
    assert SLUG in public.get("/journal?kind=guide").text
    assert SLUG not in public.get("/journal?kind=news").text
    assert SLUG not in public.get("/journal?kind=article").text
    assert ARTICLES[0].slug in public.get("/journal?kind=article").text
    assert "https://omni.example.com" + PUBLIC in public.get("/sitemap.xml").text

    # Saving a second edition changes no public text.
    data["title"] = "Новая редакция практического материала"
    data["kind"] = "news"
    data.update(edit_fields(editor))
    old_revision = data["revision"]
    assert editor.post(EDIT + "/save", data=data, follow_redirects=False).status_code == 303
    assert TITLE in public.get(PUBLIC).text
    assert data["title"] not in public.get(PUBLIC).text
    assert SLUG in public.get("/journal?kind=guide").text
    stale = edit_fields(editor)
    stale["revision"] = old_revision
    stale["confirm"] = "yes"
    assert editor.post(EDIT + "/publish", data=stale).status_code == 409
    assert action(editor, "archive").status_code == 303
    assert public.get(PUBLIC).status_code == 404
    assert SLUG not in public.get("/journal").text
    assert SLUG not in public.get("/sitemap.xml").text

    with session_factory()() as db:
        record = db.get(PublicArticleRevision, SLUG)
        assert record.published_title == TITLE
        assert record.draft_title == data["title"]

    assert "Архив" in editor.get("/support/content").text
    assert action(editor, "publish").status_code == 303
    assert data["title"] in public.get(PUBLIC).text
    assert SLUG in public.get("/journal?kind=news").text
    assert SLUG not in public.get("/journal?kind=guide").text
    assert SLUG in public.get("/sitemap.xml").text


@pytest.mark.parametrize("change", [
    {"slug": "../account"}, {"slug": ARTICLES[0].slug}, {"slug": "new"},
    {"kind": "arbitrary"}, {"seo_title": "x" * 61}, {"seo_description": "y" * 161},
    {"heading": ["only heading", ""], "body": ["x" * 55, ""]},
])
def test_invalid_entries_rejected(db_ready, monkeypatch, change):  # noqa: F811
    editor = operator_account(db_ready, monkeypatch)
    data = payload(editor)
    data.update(change)
    assert editor.post("/support/content/entries", data=data).status_code == 422
    assert TestClient(app).get(PUBLIC).status_code == 404


def test_duplicate_and_nonoperator_do_not_modify(db_ready, monkeypatch):  # noqa: F811
    editor = operator_account(db_ready, monkeypatch)
    data = payload(editor)
    # No CSRF, no secret or hidden public record.
    assert editor.post("/support/content/entries", data={k:v for k,v in data.items() if k != "csrf_token"}).status_code == 403
    outsider = register("unapprovededitor")
    data["csrf_token"] = csrf(outsider, "/account")
    assert outsider.post("/support/content/entries", data=data).status_code == 403
    assert outsider.get("/support/content/new").status_code == 403
    data["csrf_token"] = csrf(editor, "/support/content/new")
    assert editor.post("/support/content/entries", data=data, follow_redirects=False).status_code == 303
    data["csrf_token"] = csrf(editor, "/support/content/new")
    data["title"] = "Попытка изменить уже сохранённый черновик"
    assert editor.post("/support/content/entries", data=data).status_code == 409
    assert TITLE in editor.get(EDIT).text



def test_editorial_mobile_real_browser(db_ready, monkeypatch):  # noqa: F811
    editor = operator_account(db_ready, monkeypatch)
    playwright_api = pytest.importorskip("playwright.sync_api")
    with socket.socket() as listener, playwright_api.sync_playwright() as playwright:
        chromium = os.getenv("OMNI_TEST_CHROMIUM") or playwright.chromium.executable_path
        if not Path(chromium).exists():
            if os.getenv("OMNI_REQUIRE_WEB_BROWSER"):
                pytest.fail("Chromium required")
            pytest.skip("Chromium unavailable")
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="warning"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and time.monotonic() < deadline:
                time.sleep(.02)
            assert server.started
            with playwright.chromium.launch(executable_path=chromium) as browser:
                page = browser.new_page(viewport={"width": 390, "height": 844})
                page.context.add_cookies([{"name": key, "value": value, "url": origin}
                                          for key, value in editor.cookies.items()])
                page.goto(origin + "/support/content")
                page.get_by_role("link", name="+ Создать материал").click()
                page.wait_for_url("**/support/content/new")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                data = payload(editor)
                page.locator('[name="slug"]').fill(SLUG)
                page.locator('[name="kind"]').select_option("guide")
                for field in ("title", "excerpt", "topic", "keywords", "seo_title", "seo_description"):
                    page.locator(f'[name="{field}"]').fill(data[field])
                for i in range(2):
                    page.locator('[name="heading"]').nth(i).fill(data["heading"][i])
                    page.locator('[name="body"]').nth(i).fill(data["body"][i])
                page.locator('[name="body"]').nth(0).evaluate("el => {el.selectionStart = 0; el.selectionEnd = 8}")
                page.get_by_role("button", name="Жирный").nth(0).click()
                assert page.locator('[name="body"]').nth(0).input_value().startswith("**")
                page.get_by_role("button", name="Создать черновик").click()
                page.wait_for_url("**/entries/" + SLUG + "?preview=true")
                playwright_api.expect(page.locator("#private-preview")).to_be_visible()
                page.locator('[name="image"]').set_input_files({"name": "cover.png", "mimeType": "image/png", "buffer": png_bytes("#efcead")})
                page.locator('[name="alt"]').fill("Обложка тестового материала")
                page.get_by_role("button", name="Загрузить в черновик").click()
                page.wait_for_url("**/entries/" + SLUG + "?preview=true#private-preview")
                playwright_api.expect(page.locator("#private-preview img")).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.get_by_text("Проверил сохранённый черновик.", exact=False).click()
                page.get_by_role("button", name="Опубликовать сохранённый черновик").click()
                page.wait_for_url("**/entries/" + SLUG)
                playwright_api.expect(page.get_by_role("link", name="Открыть публичную страницу ↗")).to_be_visible()
                page.goto(origin + "/journal?kind=guide")
                playwright_api.expect(page.get_by_role("link", name=TITLE)).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.get_by_role("link", name=TITLE).click()
                page.wait_for_url("**" + PUBLIC)
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.set_viewport_size({"width": 1440, "height": 900})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.goto(origin + EDIT)
                page.get_by_text("Скрыть из журнала", exact=False).click()
                page.get_by_role("button", name="Переместить в архив").click()
                page.wait_for_url("**/entries/" + SLUG)
                playwright_api.expect(page.get_by_text("В архиве — страница скрыта", exact=False)).to_be_visible()
                assert page.goto(origin + PUBLIC).status == 404
        finally:
            server.should_exit = True
            thread.join(5)



def png_bytes(color):
    stream = io.BytesIO()
    Image.new("RGB", (32, 24), color).save(stream, format="PNG")
    return stream.getvalue()


def upload_image(client, content, *, mime="image/png", slot=0, alt="Иллюстрация материала"):
    return client.post(
        EDIT + "/media", data={**edit_fields(client), "slot": slot, "alt": alt},
        files={"image": ("editorial-image", content, mime)}, follow_redirects=False,
    )


def media_path(client, slot=0):
    markup = client.get(EDIT + "?preview=true").text
    return re.search(r'/support/content/entries/' + SLUG + r'/media/' + str(slot) + r'/[a-f0-9]{64}', markup).group()


def public_image(private_path):
    return private_path.replace("/support/content/entries/", "/journal/")


def test_media_draft_and_public_snapshots_are_isolated(db_ready, monkeypatch):  # noqa: F811
    editor = operator_account(db_ready, monkeypatch)
    assert editor.post("/support/content/entries", data=payload(editor), follow_redirects=False).status_code == 303
    public = TestClient(app)
    outsider = register("mediaviewer")
    assert upload_image(editor, png_bytes("#654321")).status_code == 303
    old = media_path(editor)
    private = editor.get(old)
    assert private.status_code == 200
    assert private.headers["cache-control"] == "private, no-store"
    assert private.headers["content-type"] == "image/jpeg"
    assert private.content.startswith(b"\xff\xd8") and len(private.content) <= MAX_IMAGE
    assert public.get(old).status_code == 401
    assert outsider.get(old).status_code == 403
    assert public.get(public_image(old)).status_code == 404

    assert upload_image(editor, png_bytes("#224466"), slot=1).status_code == 303
    inline = media_path(editor, 1)
    assert public.get(public_image(inline)).status_code == 404
    assert upload_image(editor, png_bytes("#332211"), slot=2).status_code == 303
    # Three slots max: cannot add fourth; bad slot, missing sections rejected.
    assert upload_image(editor, png_bytes("#887766"), slot=3).status_code == 422
    assert action(editor, "publish").status_code == 303
    assert public.get(public_image(old)).content == private.content
    assert public_image(old) in public.get("/journal?kind=guide").text
    assert public_image(inline) in public.get(PUBLIC).text

    assert upload_image(editor, png_bytes("#008844"), alt="Другая обложка").status_code == 303
    new = media_path(editor)
    assert new != old and public.get(public_image(new)).status_code == 404
    assert public.get(public_image(old)).status_code == 200
    # Saving a new textual edition must keep draft images; old public unchanged.
    data = payload(editor)
    data["title"] = "Памятка с новой редакцией и изображением"
    data.update(edit_fields(editor))
    assert editor.post(EDIT + "/save", data=data, follow_redirects=False).status_code == 303
    assert new == media_path(editor)
    assert public.get(public_image(old)).status_code == 200
    assert action(editor, "publish").status_code == 303
    assert public.get(public_image(old)).status_code == 404
    assert public.get(public_image(new)).status_code == 200
    assert action(editor, "archive").status_code == 303
    assert public.get(public_image(new)).status_code == 404
    assert editor.get(new).status_code == 200
    assert action(editor, "publish").status_code == 303
    assert public.get(public_image(new)).status_code == 200
    fields = {**edit_fields(editor), "slot": 0}
    assert editor.post(EDIT + "/media/remove", data=fields, follow_redirects=False).status_code == 303
    assert public.get(public_image(new)).status_code == 200
    assert action(editor, "publish").status_code == 303
    assert public.get(public_image(new)).status_code == 404


@pytest.mark.parametrize(("blob", "mime"), [
    (b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>", "image/svg+xml"),
    (b"fake image content", "image/png"),
    (b"x" * (MAX_UPLOAD + 1), "image/png"),
    (png_bytes("#123456"), "image/jpeg"),
])
def test_media_invalid_or_oversized_uploads_rejected(db_ready, monkeypatch, blob, mime):  # noqa: F811
    editor = operator_account(db_ready, monkeypatch)
    assert editor.post("/support/content/entries", data=payload(editor), follow_redirects=False).status_code == 303
    assert upload_image(editor, blob, mime=mime).status_code == 422
    assert "/media/0/" not in editor.get(EDIT + "?preview=true").text


def test_author_format_is_safe_and_visible_in_preview_and_public_page(db_ready, monkeypatch):  # noqa: F811
    editor = operator_account(db_ready, monkeypatch)
    data = payload(editor)
    data["body"][0] = (
        "**Жирный** *Курсив* <script>alert(9)</script>\n\n"
        "- Первый\n- Второй\n\n1. Один\n2. Два\n\n"
        "> Цитата автора\n\n[Источник](https://example.org/resource) "
        "[опасный](javascript:alert(1))"
    )
    assert editor.post("/support/content/entries", data=data, follow_redirects=False).status_code == 303
    preview = editor.get(EDIT + "?preview=true").text
    assert "ПРЕДПРОСМОТР" in preview
    assert action(editor, "publish").status_code == 303
    public = TestClient(app).get(PUBLIC).text
    for markup in (preview, public):
        for tag in ("<strong>Жирный</strong>", "<em>Курсив</em>", "<ul><li>Первый</li>",
                    "<ol><li>Один</li>", "<blockquote>Цитата автора</blockquote>",
                    'href="https://example.org/resource"', "&lt;script&gt;alert(9)&lt;/script&gt;"):
            assert tag in markup
        assert "<script>alert(9)</script>" not in markup
        assert 'href="javascript:' not in markup
