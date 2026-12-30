"""Verify shared, active operator navigation without exposing private pages."""

from test_creative_content_studio import db_ready, operator, registered  # noqa: F401
from test_growth_board import add_lead


def test_operator_console_navigation_and_assets(db_ready, monkeypatch):  # noqa: F811
    client = operator(monkeypatch)
    for path in ("/admin", "/support/growth", "/support/desk", "/admin/fleet"):
        response = client.get(path)
        assert response.status_code == 200
        assert 'aria-label="Рабочие разделы"' in response.text
        assert f'href="{path}" aria-current="page"' in response.text
        assert "operator-console.css?v=2" in response.text
        assert "operator-navigation.css?v=1" in response.text
        assert "operator-navigation.js?v=1" in response.text
        assert 'aria-controls="ops-nav"' in response.text
        assert "Ежедневная работа" in response.text
        assert "Финансы и отчёты" in response.text
        assert 'href="/admin/reports/stars"' not in response.text
        assert 'class="ops-footer"' in response.text
    stylesheet = client.get("/studio-assets/operator-console.css?v=2")
    assert stylesheet.status_code == 200
    assert stylesheet.headers["content-type"].startswith("text/css")
    assert "--canvas: #0a0b0d" in stylesheet.text
    assert "grid-auto-columns: minmax(0, 1fr)" in stylesheet.text
    lead = add_lead("Layout fixture")
    detail = client.get(f"/support/growth?lead={lead}")
    assert 'href="/support/growth" aria-current="location"' in detail.text
    assert "lead-detail-grid" in detail.text
    visitor = registered("consolevisitor")
    assert visitor.get("/support/growth").status_code == 403
    assert visitor.get("/admin").status_code == 403



def test_navigation_keeps_finance_and_owner_links_role_scoped(db_ready, monkeypatch):  # noqa: F811
    from sqlalchemy import select
    from test_accounting_admin import finance

    from portal.db import session_factory
    from portal.models import Customer

    client = finance(monkeypatch)
    with session_factory()() as db:
        user_id = db.scalar(select(Customer.id).where(Customer.username == "creativeowner"))
    monkeypatch.setenv("OMNI_NEXUS_OWNER_ID", user_id)
    # Support pages did not previously supply finance_enabled; navigation must stay consistent.
    for path in ("/admin", "/support/desk", "/admin/fleet"):
        response = client.get(path)
        assert response.status_code == 200
        assert 'href="/admin/finance"' in response.text
    report = client.get("/admin/reports")
    assert report.status_code == 200
    assert 'href="/admin/reports/stars"' in report.text
    monkeypatch.delenv("OMNI_NEXUS_OWNER_ID")
    report = client.get("/admin/reports")
    assert 'href="/admin/reports/stars"' not in report.text
