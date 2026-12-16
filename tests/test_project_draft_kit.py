"""Safe project-scoped drafts in the customer and operator workspace."""

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from test_creative_content_studio import db_ready, operator, registered  # noqa: F401

from portal.db import session_factory
from portal.models import ClientProject, ClientProjectDocument, Customer
from portal.project_draft_kit import DRAFTS, project_title_for_draft, render_draft
from server import app


def test_markdown_title_does_not_become_document_markup():
    raw = "Portal\n# Подмена [link](https://example.invalid) <img>\u202e"
    title = project_title_for_draft(raw)
    assert title == "Portal # Подмена [link](https://example.invalid) <img>"
    markdown = render_draft(DRAFTS["project-brief"], raw)
    assert markdown.count("\n# ") == 0
    assert "\\# Подмена \\[link\\]" in markdown
    assert "\\<img\\>" in markdown
    assert "Черновик для заполнения" in markdown


def test_drafts_preview_download_and_isolation(db_ready, monkeypatch):  # noqa: F811
    client = registered("draftcustomer")
    other = registered("otherdraftcustomer")
    staff = operator(monkeypatch)
    guest = TestClient(app)
    with session_factory()() as db:
        owner = db.scalar(select(Customer).where(Customer.username == "draftcustomer"))
        project = ClientProject(
            org_id=owner.org_id, created_by_id=owner.id, title="Тест <svg> проекта",
            brief="Private existing brief, not a template value", status="planning",
        )
        db.add(project)
        db.flush()
        project_id = project.id
        db.add(ClientProjectDocument(
            project_id=project_id, created_by_id=owner.id, document_kind="specification",
            version=1, title="Existing version", body="The private published specification.",
        ))
        db.commit()

    public_path = f"/account/projects/{project_id}/drafts"
    staff_path = f"/support/projects/{project_id}/drafts"
    assert guest.get(public_path, follow_redirects=False).status_code == 303
    assert guest.get(public_path + "/project-brief", follow_redirects=False).status_code == 303
    assert other.get(public_path).status_code == 404
    assert other.get(public_path + "/project-brief").status_code == 404
    assert guest.get(staff_path).status_code == 401
    assert client.get(staff_path + "/project-brief").status_code == 403

    for user, path in ((client, public_path), (staff, staff_path)):
        preview = user.get(path)
        assert preview.status_code == 200
        assert preview.headers["cache-control"] == "no-store"
        assert preview.headers["x-robots-tag"] == "noindex"
        assert "Черновики документов" in preview.text and "&lt;svg&gt;" in preview.text
        assert "<svg>" not in preview.text
        assert preview.text.count("<details>") == 6
        assert "Посмотреть пример" in preview.text
        for slug, draft in DRAFTS.items():
            assert draft.title in preview.text
            downloaded = user.get(path + "/" + slug)
            assert downloaded.status_code == 200
            assert downloaded.headers["content-disposition"] == f'attachment; filename="omnifactory-{slug}-draft.md"'
            assert downloaded.headers["content-type"] == "text/plain; charset=utf-8"
            assert downloaded.headers["x-content-type-options"] == "nosniff"
            assert downloaded.headers["cache-control"] == "no-store"
            assert downloaded.text.startswith("# " + draft.title)
            assert "Черновик для заполнения" in downloaded.text
            assert "Проект: Тест \\<svg\\> проекта" in downloaded.text
            assert "Private existing brief" not in downloaded.text
            assert "private published specification" not in downloaded.text
        assert user.get(path + "/unknown").status_code == 404
        assert user.post(path).status_code == 405

    with session_factory()() as db:
        assert db.scalar(select(func.count()).select_from(ClientProjectDocument)) == 1
