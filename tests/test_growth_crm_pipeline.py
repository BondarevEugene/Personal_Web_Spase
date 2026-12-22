"""Growth CRM lead pipeline and public consent contracts."""
from pathlib import Path

import pytest
from pydantic import ValidationError

from omni_site.telegram_leads import StudioLead
from portal.growth_admin import STATUSES
from portal.models import GrowthLead

ROOT = Path(__file__).resolve().parents[1]


def test_lead_consent_and_attribution_contract():
    lead = StudioLead(name="Test Client", contact="contact@example.com",
                      topic="CRM", message="Please build a tailored CRM",
                      consent=True, utm_source="newsletter",
                      utm_campaign="november")
    assert lead.consent is True
    assert lead.utm_source == "newsletter"
    assert lead.utm_campaign == "november"
    with pytest.raises(ValidationError):
        StudioLead(name="", contact="x", topic="", message="short")


def test_growth_model_and_statuses():
    assert GrowthLead.__tablename__ == "portal_growth_leads"
    assert set(STATUSES) == {"new", "review", "contacted", "qualified", "won", "lost"}


def test_public_form_and_operator_page_are_wired():
    page = (ROOT / "omni_site/templates/_project_inquiry_form.html").read_text(encoding="utf-8")
    for name in ("studio.html", "project_inquiry.html"):
        shell = (ROOT / "omni_site/templates" / name).read_text(encoding="utf-8")
        assert '{% include "_project_inquiry_form.html" %}' in shell
    js = (ROOT / "omni_site/static/site.js").read_text(encoding="utf-8")
    operator = (ROOT / "portal/templates/growth_inbox.html").read_text(encoding="utf-8")
    assert 'name="consent"' in page
    assert "utm_source" in js and "data.consent === 'yes'" in js
    assert "csrf_token" in operator
    assert "lead.telegram_status" in operator
