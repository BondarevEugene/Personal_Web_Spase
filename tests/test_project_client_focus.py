"""Client next action respects the real approval gates and tenant limits."""

from datetime import datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import select
from test_creative_content_studio import db_ready, registered  # noqa: F401

from portal.db import session_factory
from portal.models import (
    ClientProject,
    ClientProjectApproval,
    ClientProjectDocument,
    ClientProjectEvent,
    ClientProjectMilestone,
    Customer,
)
from portal.project_client_focus import project_focus


def test_focus_distinguishes_waiting_approval_and_acceptance():
    stage = {"total": 1, "completed": 1}
    spec = SimpleNamespace(id="spec", version=2)
    deliver = SimpleNamespace(id="delivery", version=1)
    latest = {"specification": spec, "delivery": deliver}
    assert project_focus("review", "owner", latest, {"old-spec"}, stage).document_id == "spec"
    assert project_focus("review", "owner", latest, {"spec"}, stage).document_id == "delivery"
    assert not project_focus("review", "owner", latest, {"spec", "delivery"}, {"total": 0, "completed": 0}).ready_to_accept
    assert not project_focus("review", "member", latest, {"spec", "delivery"}, stage).ready_to_accept
    assert project_focus("review", "owner", latest, {"spec", "delivery"}, stage).ready_to_accept
    assert project_focus("accepted", "owner", latest, set(), stage).link == "#project-archive"


def test_client_focus_links_exact_revision_and_shows_only_own_conversation(db_ready):  # noqa: F811
    client, outsider = registered("focusowner"), registered("focusout")
    with session_factory()() as db:
        owner = db.scalar(select(Customer).where(Customer.username == "focusowner"))
        outside = db.scalar(select(Customer).where(Customer.username == "focusout"))
        project = ClientProject(org_id=owner.org_id, created_by_id=owner.id, status="review",
                                title="Focus Project", brief="Sample client scope.")
        foreign = ClientProject(org_id=outside.org_id, created_by_id=outside.id, status="requested",
                                title="Foreign project", brief="Foreign client scope.")
        db.add_all([project, foreign])
        db.flush()
        pid, own_org, uid = project.id, owner.org_id, owner.id
        origin = datetime(2026, 10, 2)
        spec = ClientProjectDocument(project_id=pid, created_by_id=uid, document_kind="specification",
                                     version=1, title="Approved spec", body="Sample text", created_at=origin)
        result = ClientProjectDocument(project_id=pid, created_by_id=uid, document_kind="delivery",
                                       version=1, title="Review result", body="Sample result", created_at=origin)
        db.add_all([spec, result])
        db.add_all(ClientProjectDocument(
            project_id=pid, created_by_id=uid, document_kind="other", version=j,
            title=f"Other {j}", body="Sample note", created_at=origin + timedelta(days=j),
        ) for j in range(1, 101))
        db.add(ClientProjectMilestone(project_id=pid, title="Milestone", status="completed"))
        db.add(ClientProjectEvent(project_id=pid, actor_id=uid, event_type="project_message",
                                  summary="Клиент: Наше сообщение <svg>", created_at=origin))
        db.add(ClientProjectEvent(project_id=foreign.id, actor_id=outside.id, event_type="project_message",
                                  summary="FOREIGN_PRIVATE_MESSAGE", created_at=origin))
        db.flush()
        rid, sid = result.id, spec.id
        db.add(ClientProjectApproval(document_id=sid, org_id=own_org, approved_by_id=uid))
        db.commit()
    route = f"/account/projects/{pid}"
    page = client.get(route)
    assert page.status_code == 200 and page.headers["Cache-Control"] == "no-store"
    assert f'href="#project-doc-{rid}"' in page.text
    assert f'id="project-doc-{rid}" open' in page.text
    assert f'action="{route}/accept"' not in page.text
    assert "Наше сообщение &lt;svg&gt;" in page.text and "FOREIGN_PRIVATE_MESSAGE" not in page.text
    assert outsider.get(route).status_code == 404
    with session_factory()() as db:
        db.add(ClientProjectApproval(document_id=rid, org_id=own_org, approved_by_id=uid))
        db.commit()
    assert f'action="{route}/accept"' in client.get(route).text
