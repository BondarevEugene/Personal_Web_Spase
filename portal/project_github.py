"""Internal GitHub binding and selective client access to aggregate counts."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    select,
)
from sqlalchemy.orm import Mapped, mapped_column

from portal.db import Base, session_factory
from portal.models import utcnow
from portal.project_github_client import (
    GitHubActivityError,
    RepositoryIdentity,
    normalize_repository,
    read_repository_activity,
)
from portal.security import verify_csrf
from portal.support_admin import require_operator

router = APIRouter()
_RESULT_CODES = frozenset({
    "saved", "refreshed", "removed", "preparing", "github_limit", "cooldown", "repository_unavailable",
    "repository_changed", "github_unavailable", "invalid_response", "statistics_unavailable", "conflict",
})


class ProjectGitHubBinding(Base):
    __tablename__ = "portal_project_github_bindings"

    project_id: Mapped[str] = mapped_column(
        ForeignKey("portal_client_projects.id", ondelete="CASCADE"), primary_key=True,
    )
    owner: Mapped[str] = mapped_column(String(39), nullable=False)
    repo: Mapped[str] = mapped_column(String(100), nullable=False)
    share_summary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(), nullable=False, default=utcnow)
    attempted_at: Mapped[datetime | None] = mapped_column(DateTime())
    provider_repo_id: Mapped[int | None] = mapped_column(BigInteger())
    as_of: Mapped[datetime | None] = mapped_column(DateTime())
    window_start: Mapped[date | None] = mapped_column(Date())
    window_end: Mapped[date | None] = mapped_column(Date())
    commits: Mapped[int | None] = mapped_column(Integer)
    prs_opened: Mapped[int | None] = mapped_column(Integer)
    issues_opened: Mapped[int | None] = mapped_column(Integer)
    prs_merged: Mapped[int | None] = mapped_column(Integer)
    issues_closed: Mapped[int | None] = mapped_column(Integer)

    @property
    def web_url(self) -> str:
        return normalize_repository(self.owner, self.repo).web_url


@dataclass(frozen=True)
class PublishedActivity:
    as_of: datetime
    window_start: date
    window_end: date
    commits: int
    prs_opened: int
    issues_opened: int
    prs_merged: int
    issues_closed: int


def _snapshot(*fields):
    return PublishedActivity(*fields) if all(field is not None for field in fields) else None


def repo_operator_context(db, project_id, result=""):
    binding = db.get(ProjectGitHubBinding, project_id)
    return {
        "github_repo": binding,
        "github_activity": _snapshot(
            binding.as_of, binding.window_start, binding.window_end,
            binding.commits, binding.prs_opened, binding.issues_opened, binding.prs_merged, binding.issues_closed,
        ) if binding else None,
        "github_check": result if result in _RESULT_CODES else "",
    }


def repo_client_context(db, project_id):
    b = ProjectGitHubBinding
    values = db.execute(select(
        b.as_of, b.window_start, b.window_end, b.commits, b.prs_opened, b.issues_opened, b.prs_merged, b.issues_closed,
    ).where(b.project_id == project_id, b.share_summary.is_(True))).first()
    return {"github_activity": _snapshot(*values) if values else None}


def _result(project_id, code):
    return RedirectResponse(f"/support/projects/{project_id}?github_check={code}#project-github", status_code=303)


def _reset_snapshot(binding):
    binding.attempted_at = binding.provider_repo_id = binding.as_of = None
    binding.window_start = binding.window_end = None
    binding.commits = binding.prs_opened = binding.issues_opened = None
    binding.prs_merged = binding.issues_closed = None


@router.post("/{id}/github")
def save_repository(
    request: Request, id: str, csrf_token: str = Form(""),
    owner: str = Form("", max_length=39), repo: str = Form("", max_length=100),
    share_summary: str = Form("", max_length=3), confirm_share: str = Form("", max_length=3),
    expected_update: str = Form("", max_length=32),
):
    from portal.client_projects import operator_project

    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        require_operator(request, db)
        project = operator_project(db, id)
        db.refresh(project, with_for_update=True)
        project_id = project.id
        binding = db.get(ProjectGitHubBinding, project_id)
        if (binding.updated_at.isoformat() if binding else "") != expected_update:
            return _result(project_id, "conflict")
        try:
            identity = normalize_repository(owner, repo)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        if share_summary == "yes" and confirm_share != "yes":
            raise HTTPException(422, "Подтвердите показ клиенту сводных показателей")
        if binding is None:
            binding = ProjectGitHubBinding(project_id=project_id)
            db.add(binding)
        elif (binding.owner, binding.repo) != (identity.owner, identity.repo):
            _reset_snapshot(binding)
        binding.owner, binding.repo = identity.owner, identity.repo
        binding.share_summary = share_summary == "yes"
        binding.updated_at = utcnow()
        db.commit()
    return _result(project_id, "saved")


@router.post("/{id}/github/refresh")
def refresh_repository(
    request: Request, id: str, csrf_token: str = Form(""), expected_update: str = Form("", max_length=32),
):
    from portal.client_projects import operator_project

    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        require_operator(request, db)
        project = operator_project(db, id)
        db.refresh(project, with_for_update=True)
        project_id = project.id
        binding = db.get(ProjectGitHubBinding, project_id)
        if binding is None:
            raise HTTPException(404, "Репозиторий не выбран")
        if binding.updated_at.isoformat() != expected_update:
            return _result(project_id, "conflict")
        now = utcnow()
        if binding.attempted_at and now - binding.attempted_at < timedelta(seconds=60):
            return _result(project_id, "cooldown")
        binding.attempted_at = now
        identity = RepositoryIdentity(binding.owner, binding.repo)
        repo_id = binding.provider_repo_id
        db.commit()

    try:
        activity = read_repository_activity(identity, now.date(), expected_repo_id=repo_id)
    except GitHubActivityError as exc:
        code = str(exc)
        return _result(project_id, code if code in _RESULT_CODES else "github_unavailable")

    with session_factory()() as db:
        project = operator_project(db, project_id)
        db.refresh(project, with_for_update=True)
        binding = db.get(ProjectGitHubBinding, project_id)
        if binding is None or binding.updated_at.isoformat() != expected_update or binding.attempted_at != now:
            return _result(project_id, "conflict")
        binding.provider_repo_id = activity.provider_repo_id
        binding.as_of = utcnow()
        binding.window_start, binding.window_end = activity.window_start, activity.window_end
        binding.commits, binding.prs_opened, binding.issues_opened = (
            activity.commits, activity.prs_opened, activity.issues_opened,
        )
        binding.prs_merged, binding.issues_closed = activity.prs_merged, activity.issues_closed
        db.commit()
    return _result(project_id, "refreshed")


@router.post("/{id}/github/remove")
def remove_repository(
    request: Request, id: str, csrf_token: str = Form(""),
    expected_update: str = Form("", max_length=32), confirm_remove: str = Form("", max_length=3),
):
    from portal.client_projects import operator_project

    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        require_operator(request, db)
        project = operator_project(db, id)
        db.refresh(project, with_for_update=True)
        project_id = project.id
        binding = db.get(ProjectGitHubBinding, project_id)
        if binding is None:
            raise HTTPException(404, "Репозиторий не выбран")
        if binding.updated_at.isoformat() != expected_update:
            return _result(project_id, "conflict")
        if confirm_remove != "yes":
            raise HTTPException(422, "Подтвердите отвязку репозитория и удаление локальной сводки")
        db.delete(binding)
        db.commit()
    return _result(project_id, "removed")
