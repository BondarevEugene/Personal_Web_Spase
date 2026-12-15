"""Growth lead intake and attribution regression tests."""

import pytest
from pydantic import ValidationError

from omni_site.telegram_leads import StudioLead, format_telegram_message
from portal.growth_admin import STATUSES
from portal.models import GrowthLead


def test_lead_requires_explicit_consent_to_be_accepted():
    lead = StudioLead(
        name="Test Client", contact="client@example.com",
        topic="CRM", message="Need a customer portal",
    )
    assert lead.consent is False


def test_lead_attribution_has_bounded_fields():
    with pytest.raises(ValidationError):
        StudioLead(
            name="Test Client", contact="client@example.com",
            topic="CRM", message="Need a customer portal",
            consent=True, utm_source="x" * 81,
        )


def test_telegram_html_escapes_user_content_and_source():
    lead = StudioLead(
        name="<b>Customer</b>", contact="client@example.com",
        topic="CRM", message="Need a customer portal <script>alert(1)</script>",
        source_path="/studio", utm_source="organic", consent=True,
    )
    text = format_telegram_message(lead)
    assert "&lt;b&gt;Customer&lt;/b&gt;" in text
    assert "&lt;script&gt;" in text
    assert "<script>" not in text
    assert "organic" in text


def test_growth_model_is_isolated_from_tenant_customer_records():
    assert GrowthLead.__tablename__ == "portal_growth_leads"
    assert "org_id" not in GrowthLead.__table__.columns
    assert {"name", "contact", "topic", "status", "telegram_status"}.issubset(
        GrowthLead.__table__.columns.keys()
    )


def test_growth_statuses_have_a_conversion_outcome():
    assert "new" in STATUSES
    assert "won" in STATUSES
    assert "lost" in STATUSES


def test_notification_keeps_attribution_and_fits_telegram_limit():
    lead = StudioLead(
        name="<" * 100, contact='"' * 200, topic="'" * 160,
        message="😀<&" * 1000, source_path="/" + "<" * 199,
        utm_source="<campaign>", utm_medium="paid", utm_campaign="launch",
        consent=True,
    )
    notice = format_telegram_message(lead)
    assert "&lt;campaign&gt; / paid / launch" in notice
    assert "<campaign>" not in notice
    assert notice.endswith("…")
    assert len(notice.encode("utf-16-le")) // 2 <= 4096


@pytest.mark.parametrize(("notification", "expected_status"), [
    ("not_configured", "not_configured"),
    ("ok", "sent"),
    ("timeout", "unconfirmed"),
    ("rejected", "unconfirmed"),
])
def test_studio_lead_persists_even_when_notification_is_unavailable(monkeypatch, tmp_path, notification, expected_status):
    import httpx
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import sessionmaker

    from omni_site import telegram_leads
    from server import app

    engine = create_engine(f"sqlite:///{tmp_path / 'growth.sqlite'}")
    GrowthLead.__table__.create(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(telegram_leads, "session_factory", lambda: factory)
    monkeypatch.setattr(telegram_leads, "_CLIENT_HITS", telegram_leads.defaultdict(telegram_leads.deque))
    for key in ("OMNI_STUDIO_BOT_TOKEN", "OMNI_STUDIO_CHAT_ID"):
        monkeypatch.delenv(key, raising=False)
        if notification != "not_configured":
            monkeypatch.setenv(key, "test-only")
    original_client = httpx.AsyncClient
    noticed = []

    def telegram(request):
        noticed.append(request)
        if notification == "timeout":
            raise httpx.ReadTimeout("test timeout", request=request)
        return httpx.Response(200, json={"ok": notification == "ok"})

    monkeypatch.setattr(telegram_leads.httpx, "AsyncClient", lambda **kwargs: original_client(
        transport=httpx.MockTransport(telegram), **kwargs,
    ))
    response = TestClient(app).post("/studio/api/lead", json={
        "name": "Тест", "contact": "a@example.com", "topic": "CRM",
        "message": "Нужна CRM для заявок", "consent": True,
        "utm_source": "newsletter", "utm_medium": "email", "utm_campaign": "launch",
    })
    assert response.status_code == 200 and response.json() == {"ok": True}
    with factory() as db:
        lead = db.scalars(select(GrowthLead)).one()
        assert lead.status == "new"
        assert lead.telegram_status == expected_status
        assert lead.utm_source == "newsletter"
    if notification == "not_configured":
        assert not noticed
    else:
        assert len(noticed) == 1 and b"newsletter / email / launch" in noticed[0].content
    engine.dispose()
