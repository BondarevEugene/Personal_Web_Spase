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
