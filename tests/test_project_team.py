"""The project team directory separates internal and customer views."""

from fastapi.testclient import TestClient
from sqlalchemy import select
from test_creative_content_studio import csrf, db_ready, operator, registered  # noqa: F401

from portal.db import session_factory
from portal.models import ClientProject, ClientProjectNotification, Customer
from portal.project_team import ProjectTeamMember
from server import app

CONTACTS = {
    "email": "synthetic-private@example.invalid",
    "phone": "+380 123 456 789",
    "telegram": "SynthTeam123",
}


def test_project_team_visibility_and_tenant_boundary(db_ready, monkeypatch):  # noqa: F811
    staff = operator(monkeypatch)
    client = registered("teamcustomer")
    other = registered("otherteamcustomer")
    with session_factory()() as db:
        a, b = [
            db.scalar(select(Customer).where(Customer.username == username))
            for username in ("teamcustomer", "otherteamcustomer")
        ]
        projects = [
            ClientProject(org_id=user.org_id, created_by_id=user.id,
                          title=f"Example project {i}", brief="Synthetic team test.")
            for i, user in enumerate((a, b), 1)
        ]
        db.add_all(projects)
        db.flush()
        pid, other_pid = [p.id for p in projects]
        db.commit()
    internal = f"/support/projects/{pid}"
    external = f"/account/projects/{pid}"
    create_route = f"{internal}/team"
    payload = {"full_name": "Synthetic Member", "role": "Analyst", **CONTACTS}

    def post(path, data):
        return staff.post(path, data={"csrf_token": csrf(staff, internal), **data}, follow_redirects=False)

    assert TestClient(app).get(internal).status_code == 401
    assert client.get(internal).status_code == 403
    assert client.post(create_route, data={**payload, "csrf_token": csrf(client, external)}).status_code == 403
    assert staff.post(create_route, data=payload).status_code == 403
    assert post(create_route, {**payload, "email": "invalid"}).status_code == 422
    assert post(create_route, {**payload, "visibility": "contacts"}).status_code == 422
    assert post(create_route, payload).headers["location"] == internal + "#project-team"
    assert CONTACTS["email"] in staff.get(internal).text
    assert "Synthetic Member" not in client.get(external).text
    assert other.get(external).status_code == 404

    def row():
        with session_factory()() as db:
            return db.scalars(select(ProjectTeamMember)).one()

    def update(visibility, **extras):
        current = row()
        return post(create_route, {
            **payload, "member_id": current.id, "expected_update": current.updated_at.isoformat(),
            "visibility": visibility, **extras,
        })

    assert update("profile").status_code == 303
    assert "Synthetic Member" in client.get(external).text
    assert "Analyst" in client.get(external).text
    for value in CONTACTS.values():
        assert value not in client.get(external).text
    stale = row().updated_at.isoformat()
    assert update("contacts", confirm_contacts="yes").status_code == 303
    view = client.get(external)
    assert view.headers["Cache-Control"] == "no-store"
    for value in CONTACTS.values():
        assert value in view.text
    granted = row()
    assert granted.shared_at is not None and granted.shared_by_id is not None
    assert update("private", expected_update=stale).status_code == 409
    assert post(f"/support/projects/{other_pid}/team", {
        **payload, "member_id": granted.id, "expected_update": granted.updated_at.isoformat(),
    }).status_code == 404
    assert update("private").status_code == 303
    assert "Synthetic Member" not in client.get(external).text
    assert row().shared_at is None
    remove = f"{internal}/team/{granted.id}/remove"
    latest = {"expected_update": row().updated_at.isoformat()}
    assert post(remove, latest).status_code == 422
    assert post(remove, {**latest, "confirm_remove": "yes"}).status_code == 303
    assert "Synthetic Member" not in staff.get(internal).text
    with session_factory()() as db:
        assert not db.scalars(select(ClientProjectNotification)).all()
        assert not db.scalars(select(ProjectTeamMember)).all()
