"""Inquiries keep the page that prompted contact without writing on page views."""

from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_creative_content_studio import db_ready, operator  # noqa: F401

from omni_site import telegram_leads
from omni_site.blueprint_studio import make_blueprint
from omni_site.inquiry_context import TOPICS
from portal.db import session_factory
from portal.models import GrowthLead
from server import app


class _Form(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.inputs = {}
        self.links = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "input" and values.get("type") == "hidden":
            self.inputs[values.get("name")] = values.get("value")
        if tag == "a" and values.get("href"):
            self.links.append(values["href"])


@pytest.mark.parametrize(("path", "topic"), [
    ("/services/telegram-bots", TOPICS[1]),
    ("/cases/client-workspace", TOPICS[0]),
    ("/demo/automation", TOPICS[2]),
])
def test_contextual_call_to_action_works_before_javascript(path, topic):
    client = TestClient(app)
    page = client.get(path, params={"utm_source": "instagram", "utm_campaign": "demo_winter", "other": "ignored"})
    url = next(link for link in _Form(page.text).links
               if parse_qs(urlsplit(link).query).get("from_page") == [path])
    assert parse_qs(urlsplit(url).query) == {
        "from_page": [path], "utm_source": ["instagram"], "utm_campaign": ["demo_winter"],
    }
    assert url.endswith("#contact")
    studio = client.get(url)
    assert studio.status_code == 200
    assert f"<option selected>{topic}</option>" in studio.text
    assert f'href="{path}">' in studio.text
    assert _Form(studio.text).inputs["source_path"] == path
    assert studio.headers["cache-control"] == "no-store"


def test_blueprint_link_passes_type_not_generated_brief():
    b = make_blueprint(sector="telegram", team="solo", process="manual", priority="speed", integrations=())
    query = parse_qs(urlsplit(b.lead_url).query)
    assert query == {"topic": [TOPICS[1]], "from_page": ["/demo/blueprint"]}
    page = TestClient(app).get(b.lead_url)
    assert "<option selected>Telegram Bot / Mini App</option>" in page.text
    assert b.objective not in page.text


def test_unrecognized_origin_and_unsafe_query_do_not_become_links():
    page = TestClient(app).get("/studio", params={
        "from_page": "//example.invalid", "topic": "<script>alert(1)</script>",
        "utm_source": "person@example.invalid", "utm_medium": "a" * 81,
    })
    form = _Form(page.text)
    assert form.inputs["source_path"] == "/studio"
    assert "utm_source" not in form.inputs and "utm_medium" not in form.inputs
    assert "example.invalid" not in page.text
    assert "<option selected>" not in page.text


def test_context_passes_consent_and_is_visible_only_in_operator_crm(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.delenv("OMNI_STUDIO_BOT_TOKEN", raising=False)
    monkeypatch.delenv("RAILWAY_ENVIRONMENT_ID", raising=False)
    monkeypatch.setattr(telegram_leads, "_CLIENT_HITS", telegram_leads.defaultdict(telegram_leads.deque))
    client = TestClient(app)
    response = client.get("/studio", params={
        "from_page": "/cases/client-workspace", "utm_source": "instagram", "utm_campaign": "case01",
    })
    form = _Form(response.text)
    payload = {
        **form.inputs, "name": "Synthetic client", "contact": "synthetic@example.invalid",
        "topic": TOPICS[4], "message": "Проверка заявки с изменённым направлением.",
    }
    with session_factory()() as db:
        assert not db.scalars(select(GrowthLead)).all()
    api = "/studio/api/lead"
    assert client.post(api, json=payload).status_code == 422
    payload["consent"] = True
    assert client.post(api, json=payload).json() == {"ok": True}
    assert client.post(api, json={
        **payload, "source_path": "https://example.invalid/private?secret=1",
        "utm_source": "person@example.invalid",
    }).json() == {"ok": True}
    with session_factory()() as db:
        lead = db.scalars(select(GrowthLead).where(GrowthLead.source_path == "/cases/client-workspace")).one()
        invalid = db.scalars(select(GrowthLead).where(GrowthLead.source_path == "/studio")).one()
        assert invalid.utm_source == ""
        assert lead.topic == TOPICS[4] and lead.utm_source == "instagram" and lead.utm_campaign == "case01"
    route = "/support/growth"
    assert client.get(route, params={"lead": lead.id}).status_code == 401
    staff = operator(monkeypatch)
    page = staff.get(route, params={"lead": lead.id})
    assert page.status_code == 200
    assert 'href="/cases/client-workspace">Страница: Client Workspace</a>' in page.text
    assert "instagram / case01" in page.text

@pytest.mark.parametrize("topic", TOPICS)
def test_home_qualification_uses_real_routes_and_carries_stage(topic):
    client = TestClient(app)
    homepage = client.get("/")
    assert homepage.status_code == 200
    assert 'action="/studio#contact" method="get"' in homepage.text
    assert f'name="topic" value="{topic}"' in homepage.text
    assert 'name="from_page" value="/"' in homepage.text
    assert 'name="stage" required' in homepage.text
    page = client.get("/studio", params={
        "from_page": "/", "topic": topic, "stage": "build",
        "utm_source": "instagram", "utm_campaign": "brief01",
    })
    assert page.status_code == 200
    assert 'class="of-request"' in page.text
    assert 'id="contact"' in page.text and 'id="lead-form"' in page.text
    assert 'class="hero-stage reveal"' not in page.text
    assert f"<option selected>{topic}</option>" in page.text
    assert '<option value="build" selected>Нужно создать первую рабочую версию</option>' in page.text
    assert _Form(page.text).inputs["source_path"] == "/"
    assert _Form(page.text).inputs["utm_campaign"] == "brief01"
    assert 'method="post" action="/studio/api/lead"' in page.text

def test_home_qualification_stores_only_consented_lead_with_stage(db_ready, monkeypatch):  # noqa: F811
    monkeypatch.delenv("OMNI_STUDIO_BOT_TOKEN", raising=False)
    monkeypatch.delenv("RAILWAY_ENVIRONMENT_ID", raising=False)
    monkeypatch.setattr(telegram_leads, "_CLIENT_HITS", telegram_leads.defaultdict(telegram_leads.deque))
    client = TestClient(app)
    invalid = client.get("/studio", params={"stage": "<script>unsafe</script>"})
    assert "<script>unsafe</script>" not in invalid.text
    assert '<option value="evolve" selected>' not in invalid.text
    form = client.get("/studio", params={
        "from_page": "/", "topic": TOPICS[0], "stage": "evolve",
        "utm_campaign": "brief_2026",
    })
    assert '<option value="evolve" selected>' in form.text
    payload = {
        **_Form(form.text).inputs, "name": "Synthetic client", "contact": "synthetic@example.invalid",
        "topic": TOPICS[0], "message": "Сейчас заявки остаются в нескольких чатах.",
        "stage": "evolve",
    }
    with session_factory()() as db:
        assert not db.scalars(select(GrowthLead)).all()
    assert client.post("/studio/api/lead", json=payload).status_code == 422
    payload["consent"] = True
    assert client.post("/studio/api/lead", json={**payload, "stage": "untrusted"}).status_code == 422
    assert client.post("/studio/api/lead", json=payload).json() == {"ok": True}
    with session_factory()() as db:
        lead = db.scalars(select(GrowthLead)).one()
        assert lead.source_path == "/" and lead.topic == TOPICS[0]
        assert lead.utm_campaign == "brief_2026"
        assert lead.message == "Стадия проекта: Есть система, нужно улучшить или связать\n\n" + payload["message"]
        assert lead.telegram_status == "not_configured"
    assert client.get("/support/growth").status_code == 401


def test_direct_home_cta_uses_focused_form_without_preselecting_goal():
    client = TestClient(app)
    url = "/studio?from_page=%2F&form=1#contact"
    assert 'href="/studio?from_page=%2F&amp;form=1#contact"' in client.get("/").text
    page = client.get(url)
    assert page.status_code == 200
    assert 'class="of-request"' in page.text
    assert 'id="lead-form"' in page.text and "<option selected>" not in page.text
    assert _Form(page.text).inputs["source_path"] == "/"
    assert client.get("/studio").status_code == 200
    assert "Архитектура." in client.get("/studio").text
