"""The Russian project groups screen keeps the real operator grouping flow."""
import re

from fastapi.testclient import TestClient
from test_creative_content_studio import db_ready, operator, registered  # noqa: F401

from server import app


def test_project_groups_are_operator_only_and_support_real_assignment(db_ready, monkeypatch):  # noqa: F811
    path = "/admin/swarms"
    assert TestClient(app).get(path).status_code == 401
    assert registered("swarmviewer").get(path).status_code == 403
    client = operator(monkeypatch)
    response = client.get(path)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    for label in ('<h1>Группы проектов</h1>', 'К карте ботов', 'Групп пока нет.',
                  'Проектов пока нет.', 'не меняют его сценарии', '/studio-assets/admin-swarms.css'):
        assert label in response.text
    assert '<html lang="ru">' in response.text and 'Swarm Manager' not in response.text
    assert client.get("/studio-assets/admin-swarms.css").status_code == 200

    group_form = {"name": "Сервисные боты", "csrf_token": client.cookies["omni_portal_csrf"]}
    assert client.post(path + "/create", data={**group_form, "csrf_token": "bad-token"}).status_code == 403
    group = client.post(path + "/create", data=group_form)
    assert group.status_code == 200 and group_form["name"] in group.text
    assert "Групп пока нет." not in group.text

    response = client.get("/api/v1/builder/projects/csrf")
    created = client.post("/api/v1/builder/projects", headers={"X-Omni-CSRF": response.json()["csrf_token"]},
                          json={"scenario": {"name": "Сценарий поддержки", "start": "stop",
                                             "nodes": [{"id": "stop", "kind": "end", "text": "Готово"}]}})
    assert created.status_code == 201, created.text
    page = client.get(path)
    assert "Сценарий поддержки" in page.text
    project_id = re.search(r'name="project_id" value="([^"]+)"', page.text)[1]
    option = re.search(r'<option value="([^"]+)"(?: selected)?>Сервисные боты</option>', page.text)
    assert option
    payload = {"csrf_token": client.cookies["omni_portal_csrf"], "project_id": project_id}
    assigned = client.post(path + "/assign", data={**payload, "swarm_id": option[1]})
    assert f'<option value="{option[1]}" selected>Сервисные боты</option>' in assigned.text
    payload["csrf_token"] = client.cookies["omni_portal_csrf"]
    cleared = client.post(path + "/assign", data={**payload, "swarm_id": ""})
    assert '<option value="" selected>Без группы</option>' in cleared.text
