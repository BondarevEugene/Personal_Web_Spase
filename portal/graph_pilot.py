"""Account-only hosted pilot. No external delivery and no writes to Growth CRM."""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import (
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    delete,
    func,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, mapped_column

from api.builder_projects import project_id
from api.graph_release_evidence import graph_inventory
from api.simple_builder import release_preflight
from portal.db import Base, lead_intake_configured, session_factory
from portal.graph_versions import _get_version, _owned, _scenario, _versions
from portal.models import utcnow, uuid
from portal.routes import form_page
from portal.security import verify_csrf
from portal.web_channel_runtime import action, fresh

router = APIRouter(prefix="/account/graph-project", tags=["Closed Graph Studio pilot"])
MAX_RELEASES = 100
MAX_RUNS = 100
INACTIVITY = timedelta(days=1)


class PilotRelease(Base):
    __tablename__ = "portal_graph_pilot_releases"
    __table_args__ = (UniqueConstraint("project_id", "sequence", name="uq_graph_pilot_release_sequence"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("portal_builder_projects.id", ondelete="CASCADE"))
    sequence: Mapped[int] = mapped_column(Integer)
    version_number: Mapped[int] = mapped_column(Integer)
    revision: Mapped[str] = mapped_column(String(64))
    outcome_node: Mapped[str] = mapped_column(String(40))
    operation: Mapped[str] = mapped_column(String(10))
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow)


class PilotRun(Base):
    __tablename__ = "portal_graph_pilot_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid)
    release_id: Mapped[str] = mapped_column(ForeignKey("portal_graph_pilot_releases.id", ondelete="CASCADE"), index=True)
    turn: Mapped[int] = mapped_column(Integer, default=0)
    state_json: Mapped[str] = mapped_column(Text)
    receipt_topic: Mapped[str | None] = mapped_column(String(300))
    received_at: Mapped[datetime | None] = mapped_column(DateTime())
    updated_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow)


def _ensure_storage():
    if not lead_intake_configured():
        raise HTTPException(503, "Для закрытого пилота требуется постоянная база портала")


def _root(ident: str) -> str:
    return f"/account/graph-project/{ident}/pilot"


def _releases(db, project):
    return db.scalars(select(PilotRelease).where(
        PilotRelease.project_id == project.id,
    ).order_by(PilotRelease.sequence.desc()).limit(MAX_RELEASES)).all()


def _run_rows(project):
    return select(PilotRun, PilotRelease).join(PilotRelease).where(PilotRelease.project_id == project.id)


def _runtime(db, project, release):
    version = _get_version(db, project, release.version_number)
    if version.revision != release.revision:
        raise HTTPException(409, "Снимок публикации изменился")
    graph = _scenario(version.scenario_json).model_dump()
    return graph, {node["id"]: node for node in graph["nodes"]}


def _page(request, **context):
    response = form_page(request, "graph_pilot.html", **context)
    response.headers.update({
        "Cache-Control": "no-store",
        "X-Robots-Tag": "noindex",
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'",
    })
    return response


def _commit(db):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Пилот уже изменился. Обновите страницу.") from None


def _matches(active, expected):
    if (active.sequence if active else 0) != expected:
        raise HTTPException(409, "Активная версия уже изменилась. Обновите страницу.")


@router.get("/{id}/pilot")
def dashboard(request: Request, id: str, version: int | None = Query(None, ge=1, le=50)):
    with session_factory()() as db:
        user, project = _owned(db, request, id)
        _ensure_storage()
        releases = _releases(db, project)
        active = releases[0] if releases else None
        runs = db.execute(_run_rows(project).where(
            (PilotRun.received_at.is_not(None)) | (PilotRun.updated_at > utcnow() - INACTIVITY),
        ).order_by(PilotRun.updated_at.desc()).limit(MAX_RUNS)).all()
        versions = _versions(db, project.id)
        selection = _get_version(db, project, version) if version else (versions[0] if versions else None)
        scenario = _scenario(selection.scenario_json) if selection else None
        terminals, ready = [], False
        if scenario:
            reachable = graph_inventory(scenario)["terminal_nodes"]
            terminals = [node for node in scenario.nodes if node.id in reachable]
            ready = release_preflight(scenario)["ready"] and not any(
                node.kind in {"photo", "document"} for node in scenario.nodes
            )
        return _page(request, user=user, project=project, root=_root(project.id), active=active,
                     versions=versions, selection=selection, terminals=terminals, ready=ready,
                     releases=releases, runs=runs)


@router.post("/{id}/pilot/release")
def activate(
    request: Request, id: str, csrf_token: str = Form(""),
    expected: int = Form(ge=0, le=MAX_RELEASES),
    version_number: int = Form(0, ge=0, le=50), outcome_node: str = Form("", max_length=40),
    rollback_to: int = Form(0, ge=0, le=MAX_RELEASES),
):
    with session_factory()() as db:
        _, project = _owned(db, request, id, lock=True)
        verify_csrf(request, csrf_token)
        _ensure_storage()
        releases = _releases(db, project)
        active = releases[0] if releases else None
        _matches(active, expected)
        if rollback_to:
            if version_number or outcome_node:
                raise HTTPException(422, "Выберите одно действие")
            previous = next((r for r in releases if r.sequence == rollback_to and r.sequence < expected), None)
            if previous is None:
                raise HTTPException(422, "Выберите более раннюю публикацию")
            version_number, outcome_node = previous.version_number, previous.outcome_node
        version = _get_version(db, project, version_number)
        scenario = _scenario(version.scenario_json)
        if not release_preflight(scenario)["ready"]:
            raise HTTPException(422, "Сначала исправьте ошибки в проверках сценария")
        if any(node.kind in {"photo", "document"} for node in scenario.nodes):
            raise HTTPException(422, "Закрытый веб-пилот поддерживает текст и кнопки, но не медиа")
        if outcome_node not in graph_inventory(scenario)["terminal_nodes"]:
            raise HTTPException(422, "Укажите ID достижимого блока «Завершение» для заявки")
        if active and (active.revision, active.outcome_node) == (version.revision, outcome_node):
            return RedirectResponse(_root(project.id), status_code=303)
        if expected >= MAX_RELEASES:
            raise HTTPException(409, "Достигнут лимит публикаций закрытого пилота")
        db.add(PilotRelease(
            project_id=project.id, sequence=expected + 1, version_number=version.number,
            revision=version.revision, outcome_node=outcome_node, operation="rollback" if rollback_to else "publish",
        ))
        _commit(db)
        return RedirectResponse(_root(project.id), status_code=303)


@router.post("/{id}/pilot/runs")
def start(request: Request, id: str, csrf_token: str = Form(""),
          expected: int = Form(ge=1, le=MAX_RELEASES)):
    with session_factory()() as db:
        _, project = _owned(db, request, id, lock=True)
        verify_csrf(request, csrf_token)
        _ensure_storage()
        releases = _releases(db, project)
        active = releases[0] if releases else None
        _matches(active, expected)
        # A write before counting serializes competing starts on SQLite too.
        release_ids = select(PilotRelease.id).where(PilotRelease.project_id == project.id)
        db.execute(delete(PilotRun).where(
            PilotRun.release_id.in_(release_ids), PilotRun.received_at.is_(None),
            PilotRun.updated_at <= utcnow() - INACTIVITY,
        ))
        if db.scalar(select(func.count()).select_from(PilotRun).where(PilotRun.release_id.in_(release_ids))) >= MAX_RUNS:
            raise HTTPException(409, "Достигнут лимит диалогов закрытого пилота")
        graph, nodes = _runtime(db, project, active)
        run = PilotRun(release_id=active.id, state_json=json.dumps(fresh(graph, nodes), ensure_ascii=False))
        db.add(run)
        _commit(db)
        return RedirectResponse(f"{_root(project.id)}/runs/{run.id}", status_code=303)


def delete_project_pilot(db, ident: str):
    # Match the project delete contract even on SQLite with foreign keys off.
    keys = select(PilotRelease.id).where(PilotRelease.project_id == ident)
    db.execute(delete(PilotRun).where(PilotRun.release_id.in_(keys)))
    db.execute(delete(PilotRelease).where(PilotRelease.project_id == ident))


def _find_run(db, project, run_id):
    pair = db.execute(_run_rows(project).where(PilotRun.id == project_id(run_id))).one_or_none()
    if pair is None:
        raise HTTPException(404, "Диалог не найден")
    run, release = pair
    if run.received_at is None and run.updated_at <= utcnow() - INACTIVITY:
        raise HTTPException(410, "Время диалога истекло. Начните новый.")
    return run, release


@router.get("/{id}/pilot/runs/{run_id}")
def dialog(request: Request, id: str, run_id: str):
    with session_factory()() as db:
        user, project = _owned(db, request, id)
        _ensure_storage()
        run, release = _find_run(db, project, run_id)
        graph, nodes = _runtime(db, project, release)
        state = json.loads(run.state_json)
        return _page(request, user=user, project=project, root=_root(project.id), run=run,
                     graph=graph, release=release, state=state, pending=nodes.get(state.get("pending")),
                     can_submit=state.get("terminal") == release.outcome_node and not run.received_at)


@router.post("/{id}/pilot/runs/{run_id}")
def reply(
    request: Request, id: str, run_id: str, csrf_token: str = Form(""),
    turn: int = Form(ge=0, le=51), choice: str = Form("", max_length=10), answer: str = Form("", max_length=300),
):
    with session_factory()() as db:
        _, project = _owned(db, request, id)
        verify_csrf(request, csrf_token)
        _ensure_storage()
        run, release = _find_run(db, project, run_id)
        url = f"{_root(project.id)}/runs/{run.id}"
        if run.received_at and choice == "submit":
            return RedirectResponse(url, status_code=303)
        if run.turn != turn:
            raise HTTPException(409, "Ответ уже принят. Обновите диалог.")
        graph, nodes = _runtime(db, project, release)
        state = json.loads(run.state_json)
        values = {"turn": turn + 1, "updated_at": utcnow()}
        if choice == "submit":
            if answer or state.get("terminal") != release.outcome_node:
                raise HTTPException(422, "Этот путь не завершился заявкой")
            topic = state["values"].get("topic", "").strip() or "Тестовая заявка"
            values.update(receipt_topic=topic, received_at=values["updated_at"], state_json="{}")
        else:
            if choice not in {"answer", *(str(i) for i in range(8))}:
                raise HTTPException(422, "Выберите ответ")
            try:
                state = action(graph, nodes, state, {"action": choice, "answer": answer})
            except ValueError:
                raise HTTPException(422, "Выберите доступный ответ или введите от 1 до 300 символов") from None
            values["state_json"] = json.dumps(state, ensure_ascii=False)
        changed = db.execute(update(PilotRun).where(
            PilotRun.id == run.id, PilotRun.turn == turn, PilotRun.received_at.is_(None),
        ).values(**values).execution_options(synchronize_session=False))
        if changed.rowcount != 1:
            raise HTTPException(409, "Ответ уже принят. Обновите диалог.")
        _commit(db)
        return RedirectResponse(url, status_code=303)
