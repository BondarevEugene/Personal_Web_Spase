"""Bounded aggregate-only GitHub reads for repository activity."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from http.client import HTTPException, HTTPSConnection
from time import monotonic
from urllib.parse import urlencode

_API_HOST = "api.github.com"
_MAX_BYTES = 96 * 1024
_OWNER = re.compile(r"(?a)[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,37}[a-zA-Z0-9])?\Z")
_REPO = re.compile(r"(?a)[a-zA-Z0-9_.-]{1,100}\Z")
TOKEN_ENV = "OMNI_PROJECT_GITHUB_TOKEN"
TOKEN_REPOS_ENV = "OMNI_PROJECT_GITHUB_TOKEN_REPOS"


class GitHubActivityError(Exception):
    """A deliberately non-sensitive, operator-readable error code."""


@dataclass(frozen=True)
class RepositoryIdentity:
    owner: str
    repo: str

    @property
    def slug(self) -> str:
        return f"{self.owner}/{self.repo}"

    @property
    def web_url(self) -> str:
        return "https://github.com/" + self.slug


@dataclass(frozen=True)
class GitHubActivity:
    provider_repo_id: int
    window_start: date
    window_end: date
    commits: int
    prs_opened: int
    issues_opened: int
    prs_merged: int
    issues_closed: int


def normalize_repository(owner: str, repo: str) -> RepositoryIdentity:
    owner, repo = owner.strip(), repo.strip()
    if not _OWNER.fullmatch(owner) or not _REPO.fullmatch(repo) or repo in {".", ".."}:
        raise ValueError("Укажите отдельно имя владельца и репозитория GitHub, без ссылки")
    return RepositoryIdentity(owner.lower(), repo.lower())


def _valid_count(value) -> bool:
    return type(value) is int and 0 <= value <= 2_147_483_647


def _fetch_json(headers: dict[str, str], path: str, params=None):
    # Using the standard direct HTTPS client keeps private URLs out of httpx request logs.
    # No redirects/proxy/cookies, and never forward or persist upstream errors.
    conn = HTTPSConnection(_API_HOST, timeout=4)
    conn.set_debuglevel(0)
    deadline = monotonic() + 4
    target = path + ("?" + urlencode(params) if params else "")
    try:
        conn.request("GET", target, headers=headers)
        with conn.getresponse() as response:
            if response.status == 202:
                raise GitHubActivityError("preparing")
            if response.status == 204:
                raise GitHubActivityError("statistics_unavailable")
            if response.status in {403, 429} and (
                response.status == 429 or response.getheader("x-ratelimit-remaining") == "0"
                or response.getheader("retry-after")
            ):
                raise GitHubActivityError("github_limit")
            if response.status in {301, 302, 307, 308, 401, 403, 404}:
                raise GitHubActivityError("repository_unavailable")
            if response.status != 200:
                raise GitHubActivityError("github_unavailable")
            body = bytearray()
            while True:
                if monotonic() >= deadline:
                    raise GitHubActivityError("github_unavailable")
                chunk = response.read1(min(16384, _MAX_BYTES + 1 - len(body)))
                if not chunk:
                    break
                body.extend(chunk)
                if len(body) > _MAX_BYTES:
                    raise GitHubActivityError("invalid_response")
            return json.loads(body)
    except (OSError, HTTPException, ValueError, RecursionError):
        raise GitHubActivityError("github_unavailable") from None
    finally:
        conn.close()


def _commit_count(data, start: date, end: date) -> int:
    if not isinstance(data, list) or not 1 <= len(data) <= 54:
        raise GitHubActivityError("invalid_response")
    daily = {}
    for week in data:
        if not isinstance(week, dict):
            raise GitHubActivityError("invalid_response")
        stamp, days = week.get("week"), week.get("days")
        if (type(stamp) is not int or not 0 <= stamp <= 4_102_444_800
                or not isinstance(days, list) or len(days) != 7 or not all(map(_valid_count, days))):
            raise GitHubActivityError("invalid_response")
        first = datetime.fromtimestamp(stamp, UTC).date()
        if first.weekday() != 6 or stamp % 86400 != 0:
            raise GitHubActivityError("invalid_response")
        for i, count in enumerate(days):
            day = first + timedelta(days=i)
            if start <= day <= end:
                if day in daily:
                    raise GitHubActivityError("invalid_response")
                daily[day] = count
    if len(daily) != (end - start).days + 1:
        raise GitHubActivityError("invalid_response")
    total = sum(daily.values())
    if not _valid_count(total):
        raise GitHubActivityError("invalid_response")
    return total


def _search_count(headers: dict[str, str], slug: str, kind: str,
                  when: str, start: date, end: date) -> int:
    # GitHub Search requires at least one result per page. Ignore all item data.
    result = _fetch_json(headers, "/search/issues", {
        "q": f"repo:{slug} is:{kind} {when}:{start.isoformat()}..{end.isoformat()}",
        "per_page": 1,
    })
    if not isinstance(result, dict) or result.get("incomplete_results") is not False:
        raise GitHubActivityError("invalid_response")
    total = result.get("total_count")
    if not _valid_count(total):
        raise GitHubActivityError("invalid_response")
    return total


def _activity(headers: dict[str, str], identity: RepositoryIdentity, today: date, expected_repo_id: int | None):
    slug = normalize_repository(identity.owner, identity.repo).slug
    base = "/repos/" + slug
    repo = _fetch_json(headers, base)
    if not isinstance(repo, dict):
        raise GitHubActivityError("invalid_response")
    repo_id, full_name = repo.get("id"), repo.get("full_name")
    if type(repo_id) is not int or not 0 < repo_id <= 9_223_372_036_854_775_807:
        raise GitHubActivityError("invalid_response")
    if not isinstance(full_name, str) or full_name.lower() != slug or (
        expected_repo_id is not None and expected_repo_id != repo_id
    ):
        raise GitHubActivityError("repository_changed")
    start, end = today - timedelta(days=30), today - timedelta(days=1)
    commits = _commit_count(_fetch_json(headers, base + "/stats/commit_activity"), start, end)
    prs = _search_count(headers, slug, "pr", "created", start, end)
    issues = _search_count(headers, slug, "issue", "created", start, end)
    merged = _search_count(headers, slug, "pr", "merged", start, end)
    closed = _search_count(headers, slug, "issue", "closed", start, end)
    return GitHubActivity(repo_id, start, end, commits, prs, issues, merged, closed)


def read_repository_activity(
    identity: RepositoryIdentity, today: date, *, expected_repo_id: int | None = None,
) -> GitHubActivity:
    headers = {
        "Accept": "application/vnd.github+json",
        "Accept-Encoding": "identity",
        "User-Agent": "OmniFactory-Project-Activity",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    identity = normalize_repository(identity.owner, identity.repo)
    allowed = {item.strip() for item in os.getenv(TOKEN_REPOS_ENV, "").split(",")}
    # Explicit allowlist is mandatory for credential use; other repositories are public-only.
    if identity.slug in allowed:
        token = os.getenv(TOKEN_ENV, "").strip()
        if token:
            headers["Authorization"] = "Bearer " + token
    return _activity(headers, identity, today, expected_repo_id)
