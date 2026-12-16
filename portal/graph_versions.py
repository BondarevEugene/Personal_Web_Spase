"""Local-only version checkpoints and rollback for one owned Graph Studio draft."""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from api.builder_projects import (
    customer_required,
    project_id,
    project_revision,
    unpack_layout,
)
from api.simple_builder import Scenario, export_scenario, release_preflight
from portal.db import session_factory
from portal.models import BuilderProject, BuilderProjectVersion, utcnow
from portal.routes import form_page
from portal.security import verify_csrf

router = APIRouter(prefix="/account/graph-project", tags=["Graph Studio versions"])
MAX_VERSIONS = 50


@dataclass(frozen=True)
class Changes:
    added: tuple[str, ...]
    removed: tuple[str, ...]
    modified: tuple[str, ...]
    scenario_settings_changed: bool
    layout_changed: bool


def compare_graph(before: Scenario, after: Scenario, older_layout: str, newer_layout: str) -> Changes:
    """Show structural differences from the saved version to the current draft."""
    old = {node.id: node for node in before.nodes}
    new = {node.id: node for node in after.nodes}
    key = sorted(old.keys() & new.keys())
    return Changes(
        tuple(sorted(new.keys() - old.keys())),
        tuple(sorted(old.keys() - new.keys())),
        tuple(ident for ident in key if old[ident] != new[ident]),
        (before.name, before.start) != (after.name, after.start),
        unpack_layout(older_layout) != unpack_layout(newer_layout),
    )


def _owned(db, request: Request, raw: str, *, lock: bool = False):
    customer = customer_required(request, db)
    query = select(BuilderProject).where(
        BuilderProject.id == project_id(raw), BuilderProject.customer_id == customer.id,
    )
    project = db.scalar(query.with_for_update() if lock else query)
    if project is None:
        raise HTTPException(404, "Проект не найден")
    return customer, project


def _versions(db, ident: str):
    return db.scalars(select(BuilderProjectVersion).where(
        BuilderProjectVersion.project_id == ident,
    ).order_by(BuilderProjectVersion.number.desc()).limit(MAX_VERSIONS)).all()


def _get_version(db, project: BuilderProject, number: int):
    row = db.scalar(select(BuilderProjectVersion).where(
        BuilderProjectVersion.project_id == project.id, BuilderProjectVersion.number == number,
    ))
    if row is None:
        raise HTTPException(404, "Версия не найдена")
    if project_revision(row) != row.revision:
        raise HTTPException(409, "Контрольная сумма версии не совпадает")
    return row


def _scenario(content: str) -> Scenario:
    try:
        return Scenario.model_validate_json(content)
    except ValidationError:
        raise HTTPException(422, "Эту версию нельзя прочитать текущим редактором") from None


def _snapshot(db, project, versions, label) -> BuilderProjectVersion:
    revision = project_revision(project)
    for existing in versions:
        if existing.revision == revision:
            return existing
    if len(versions) >= MAX_VERSIONS:
        raise HTTPException(409, "В истории уже 50 версий; скачайте резервную копию текущего черновика")
    version = BuilderProjectVersion(
        project_id=project.id, number=(versions[0].number + 1) if versions else 1,
        revision=revision, label=label,
        scenario_json=project.scenario_json, layout_json=project.layout_json,
    )
    db.add(version)
    return version


def _expected(project, expected: str):
    if project_revision(project) != expected:
        raise HTTPException(409, "Черновик уже изменился. Обновите страницу перед повтором.")


def _go(project_id: str, version: int | None = None, notice: str = ""):
    query = (f"?version={version}" + (f"&result={notice}" if notice else "")) if version else ""
    return RedirectResponse(f"/account/graph-project/{project_id}/versions" + query, status_code=303)


@router.get("/{id}/versions", response_class=HTMLResponse)
def graph_versions(request: Request, id: str, version: int | None = Query(None, ge=1), result: str = ""):
    with session_factory()() as db:
        user, project = _owned(db, request, id)
        versions = _versions(db, project.id)
        selection = _get_version(db, project, version) if version is not None else (versions[0] if versions else None)
        selected_check = changes = None
        if selection is not None:
            selected = _scenario(selection.scenario_json)
            changes = compare_graph(selected, _scenario(project.scenario_json),
                                    selection.layout_json, project.layout_json)
            selected_check = release_preflight(selected)
        response = form_page(
            request, "graph_versions.html", user=user, project=project, versions=versions,
            selection=selection, selected_check=selected_check, changes=changes,
            expected=project_revision(project), result=result if result in {"saved", "restored"} else "",
            limit=MAX_VERSIONS,
        )
        response.headers.update({"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})
        return response


@router.post("/{id}/versions")
def save_graph_version(
    request: Request, id: str, csrf_token: str = Form(""),
    expected: str = Form("", min_length=64, max_length=64), label: str = Form("", max_length=100),
):
    with session_factory()() as db:
        _, project = _owned(db, request, id, lock=True)
        verify_csrf(request, csrf_token)
        _expected(project, expected)
        _scenario(project.scenario_json)
        label = label.strip() or "Контрольная точка"
        if any(ord(char) < 32 for char in label):
            raise HTTPException(422, "Название версии должно быть одной строкой")
        version = _snapshot(db, project, _versions(db, project.id), label)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "Версия сохранена параллельно. Обновите страницу.") from None
        return _go(project.id, version.number, "saved")


@router.post("/{id}/versions/{number}/restore")
def restore_graph_version(
    request: Request, id: str, number: int,
    csrf_token: str = Form(""), expected: str = Form("", min_length=64, max_length=64),
    confirm: str = Form(""),
):
    with session_factory()() as db:
        _, project = _owned(db, request, id, lock=True)
        verify_csrf(request, csrf_token)
        if confirm != "yes":
            raise HTTPException(422, "Подтвердите замену только черновика")
        version = _get_version(db, project, number)
        _expected(project, expected)
        if version.revision == expected:
            return _go(project.id, number, "restored")
        target = _scenario(version.scenario_json)
        _snapshot(db, project, _versions(db, project.id), f"Перед восстановлением v{number}")
        # CAS also protects deployments using SQLite without SELECT FOR UPDATE.
        try:
            changed = db.execute(update(BuilderProject).where(
                BuilderProject.id == project.id,
                BuilderProject.scenario_json == project.scenario_json,
                BuilderProject.layout_json == project.layout_json,
            ).values(
                name=target.name, scenario_json=version.scenario_json, layout_json=version.layout_json,
                updated_at=utcnow(),
            ).execution_options(synchronize_session=False))
            if changed.rowcount != 1:
                raise HTTPException(409, "Черновик уже изменился. Обновите страницу.")
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "Черновик изменён параллельно. Обновите страницу.") from None
        return _go(project.id, number, "restored")


@router.get("/{id}/versions/{number}/export")
def export_graph_version(request: Request, id: str, number: int):
    with session_factory()() as db:
        _, project = _owned(db, request, id)
        version = _get_version(db, project, number)
        scenario, revision = _scenario(version.scenario_json), version.revision
    response = export_scenario(scenario)
    response.headers.update({
        "X-Omni-Project-Revision": revision, "Cache-Control": "no-store",
        "Content-Disposition": f'attachment; filename="omnifactory-graph-v{number}.zip"',
        "X-Content-Type-Options": "nosniff",
    })
    return response
