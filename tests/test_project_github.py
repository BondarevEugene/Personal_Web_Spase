"""Fixed GitHub reads and operator/customer boundaries, no live traffic."""

import io
import json
from datetime import UTC, date, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_creative_content_studio import csrf, db_ready, operator, registered  # noqa: F401

from portal import project_github, project_github_client
from portal.db import session_factory
from portal.models import ClientProject, Customer
from portal.project_github import ProjectGitHubBinding
from server import app


class _Response(io.BytesIO):
    def __init__(self, body, status, headers):
        super().__init__(body if isinstance(body, bytes) else json.dumps(body).encode())
        self.status = status
        self.headers = headers

    def getheader(self, key):
        return self.headers.get(key)


def _github(monkeypatch, today, changes=None, *, allow=True):
    calls = []
    changes = changes if changes is not None else {}
    end = today - timedelta(days=1)
    earlier = today - timedelta(days=40)
    sunday = earlier - timedelta(days=(earlier.weekday() + 1) % 7)
    stats = [
        {"week": int(datetime.combine(sunday + timedelta(days=7 * i), datetime.min.time(), UTC).timestamp()),
         "days": [1] * 7, "total": 7}
        for i in range(7)
    ]

    class _Connection:
        def __init__(self, host, timeout):
            assert (host, timeout) == ("api.github.com", 4)

        def set_debuglevel(self, level):
            assert level == 0

        def request(self, method, target, headers):
            assert method == "GET" and target.startswith("/") and not target.startswith("//")
            assert headers.get("Authorization") == ("Bearer test-only" if allow else None)
            self.target = target
            calls.append(target)

        def getresponse(self):
            path = urlsplit(self.target).path
            if path in changes:
                body, status, headers = changes[path]
            elif path == "/repos/private-owner/private-repo":
                body, status, headers = {
                    "id": 1234, "full_name": "Private-Owner/Private-Repo", "description": "private repository prose",
                }, 200, {}
            elif path == "/repos/private-owner/private-repo/stats/commit_activity":
                body, status, headers = stats, 200, {}
            else:
                assert path == "/search/issues"
                query = parse_qs(urlsplit(self.target).query)
                q = query["q"][0]
                assert q.startswith("repo:private-owner/private-repo is:")
                when = q.split()[-1].split(":")[0]
                assert when in {"created", "merged", "closed"}
                assert q.endswith(f"{when}:{(today - timedelta(days=30)).isoformat()}..{end.isoformat()}")
                assert query["per_page"] == ["1"]
                body, status, headers = {
                    "incomplete_results": False, "total_count": {"created": 3, "merged": 5, "closed": 7}[when],
                    "items": [{"title": "restricted issue prose", "user": "confidential account"}],
                }, 200, {}
            return _Response(body, status, headers)

        def close(self):
            pass

    monkeypatch.setenv(project_github_client.TOKEN_ENV, "test-only")
    monkeypatch.setenv(
        project_github_client.TOKEN_REPOS_ENV,
        "private-owner/private-repo" if allow else "private-owner/other-repo",
    )
    monkeypatch.setattr(project_github_client, "HTTPSConnection", _Connection)
    return calls


@pytest.mark.parametrize(("owner", "repo"), [
    ("https://github.com/team", "valid"), ("team", "../secret"), ("team", "x?token=secret"),
    ("team", ".."), ("x" * 40, "valid"),
])
def test_repository_rejects_non_identity_input(owner, repo):
    with pytest.raises(ValueError):
        project_github_client.normalize_repository(owner, repo)


@pytest.mark.parametrize(("changes", "expected"), [
    ({"/repos/private-owner/private-repo": ({}, 302, {"location": "https://elsewhere.invalid"})},
     "repository_unavailable"),
    ({"/repos/private-owner/private-repo/stats/commit_activity": ({}, 202, {})}, "preparing"),
    ({"/repos/private-owner/private-repo/stats/commit_activity": ({}, 204, {})}, "statistics_unavailable"),
    ({"/search/issues": ({"incomplete_results": True, "total_count": 1}, 200, {})}, "invalid_response"),
    ({"/search/issues": (b"x" * 100_000, 200, {})}, "invalid_response"),
])
def test_source_anomalies_do_not_emit_partial_or_follow_redirects(monkeypatch, changes, expected):
    today = date(2026, 12, 16)
    calls = _github(monkeypatch, today, changes)
    with pytest.raises(project_github_client.GitHubActivityError, match=expected):
        project_github_client.read_repository_activity(
            project_github_client.normalize_repository("Private-Owner", "Private-Repo"), today,
        )
    assert not any("elsewhere.invalid" in target for target in calls)


def test_other_repositories_use_no_deployment_token(monkeypatch):
    today = date(2026, 12, 16)
    calls = _github(monkeypatch, today, allow=False)
    summary = project_github_client.read_repository_activity(
        project_github_client.normalize_repository("Private-Owner", "Private-Repo"), today,
    )
    assert len(calls) == 6 and summary.commits == 30


def test_existing_numeric_identity_protects_changed_repository(monkeypatch):
    today = date(2026, 12, 16)
    calls = _github(monkeypatch, today)
    with pytest.raises(project_github_client.GitHubActivityError, match="repository_changed"):
        project_github_client.read_repository_activity(
            project_github_client.normalize_repository("Private-Owner", "Private-Repo"),
            today, expected_repo_id=4321,
        )
    assert calls == ["/repos/private-owner/private-repo"]


def test_project_repo_routes_and_client_context_are_independent(db_ready, monkeypatch):  # noqa: F811
    operator_client, customer, outsider = operator(monkeypatch), registered("repoclient"), registered("repooutsider")
    with session_factory()() as db:
        user = db.scalar(select(Customer).where(Customer.username == "repoclient"))
        project = ClientProject(org_id=user.org_id, created_by_id=user.id,
                                title="Synthetic repository project", brief="Test with no real repository access.")
        db.add(project)
        db.flush()
        pid = project.id
        db.commit()
    routes = f"/support/projects/{pid}"
    customer_url = f"/account/projects/{pid}"
    now = datetime(2026, 12, 16, 12)
    monkeypatch.setattr(project_github, "utcnow", lambda: now)
    changes = {}
    calls = _github(monkeypatch, now.date(), changes)
    repo = {"owner": "Private-Owner", "repo": "Private-Repo"}

    def post(path, data):
        return operator_client.post(routes + path, data={
            "csrf_token": csrf(operator_client, routes), **data,
        }, follow_redirects=False)

    def version():
        with session_factory()() as db:
            return db.get(ProjectGitHubBinding, pid).updated_at.isoformat()

    assert TestClient(app).get(routes).status_code == 401
    assert customer.get(routes).status_code == 403
    assert outsider.get(customer_url).status_code == 404
    assert customer.post(routes + "/github", data={
        **repo, "csrf_token": csrf(customer, customer_url),
    }).status_code == 403
    assert operator_client.post(routes + "/github", data=repo).status_code == 403
    assert post("/github", {**repo, "share_summary": "yes"}).status_code == 422
    assert "saved" in post("/github", repo).headers["location"]
    assert calls == []
    expected = version()
    assert "refreshed" in post("/github/refresh", {"expected_update": expected}).headers["location"]
    assert len(calls) == 6
    assert "cooldown" in post("/github/refresh", {"expected_update": expected}).headers["location"]
    assert len(calls) == 6
    before = customer.get(customer_url)
    assert before.status_code == 200
    assert "Сводка разработки пока не опубликована." in before.text
    assert "Коммиты в основной ветке" not in before.text
    internal = operator_client.get(routes)
    assert "https://github.com/private-owner/private-repo" in internal.text
    assert 'name="expected_update"' in internal.text and "Обновить сводку" in internal.text
    with session_factory()() as db:
        assert project_github.repo_client_context(db, pid) == {"github_activity": None}
        binding = db.get(ProjectGitHubBinding, pid)
        assert (binding.commits, binding.prs_opened, binding.issues_opened) == (30, 3, 3)
        assert (binding.prs_merged, binding.issues_closed) == (5, 7)
        assert binding.provider_repo_id == 1234
    now += timedelta(minutes=1)
    changes["/repos/private-owner/private-repo/stats/commit_activity"] = ({}, 202, {})
    assert "preparing" in post("/github/refresh", {"expected_update": expected}).headers["location"]
    assert "saved" in post("/github", {
        **repo, "expected_update": expected, "share_summary": "yes", "confirm_share": "yes",
    }).headers["location"]
    after = customer.get(customer_url)
    assert after.headers["Cache-Control"] == "no-store"
    with session_factory()() as db:
        summary = project_github.repo_client_context(db, pid)
        assert summary["github_activity"].commits == 30
        assert "github_repo" not in summary
    assert "<strong>30</strong>" in after.text
    assert "<strong>5</strong>" in after.text and "Слито запросов" in after.text
    assert "<strong>7</strong>" in after.text and "Закрыто задач" in after.text
    assert "а не процент готовности и не факт выпуска" in after.text
    assert "private-repo" not in after.text.lower()
    assert "restricted issue prose" not in after.text and "test-only" not in after.text
    assert "conflict" in post("/github", {**repo, "expected_update": expected}).headers["location"]
    assert "saved" in post("/github", {
        "owner": "Other-Owner", "repo": "Other-Repo", "expected_update": version(),
    }).headers["location"]
    assert operator_client.get(routes).status_code == 200
    with session_factory()() as db:
        record = project_github.repo_operator_context(db, pid)
        assert record["github_repo"].repo == "other-repo" and record["github_activity"] is None
        assert project_github.repo_client_context(db, pid) == {"github_activity": None}
    assert post("/github/remove", {"expected_update": version()}).status_code == 422
    assert "removed" in post("/github/remove", {
        "expected_update": version(), "confirm_remove": "yes",
    }).headers["location"]
    with session_factory()() as db:
        assert db.get(ProjectGitHubBinding, pid) is None
