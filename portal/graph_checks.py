"""Synthetic customer-defined checks, run by the bounded local graph simulator."""
from __future__ import annotations

from itertools import zip_longest
from typing import Literal

from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select

from api.builder_projects import project_id, project_revision
from api.simple_builder import (
    NODE_ID,
    Scenario,
    SimulationRequest,
    export_scenario,
    simulate_scenario,
)
from portal.db import session_factory
from portal.graph_versions import _get_version, _owned, _scenario, _versions
from portal.graph_web import web_preview, web_server_export
from portal.models import BuilderProjectCheck, utcnow
from portal.routes import form_page
from portal.security import verify_csrf

router = APIRouter(prefix="/account/graph-project", tags=["Graph Studio scenario checks"])
LIMIT = 20
STATES = {
    "completed": "Диалог завершён",
    "awaiting_input": "Ждёт текст",
    "awaiting_choice": "Ждёт выбор",
    "invalid_input": "Некорректный ввод",
    "invalid_choice": "Нет такой кнопки",
    "step_limit": "Превышен лимит шагов",
}


class CheckSpec(BaseModel):
    expected: Literal["completed", "awaiting_input", "awaiting_choice"]
    path: list[str] = Field(min_length=1, max_length=50)
    choices: dict[str, int] = Field(default_factory=dict, max_length=20)
    inputs: dict[str, str] = Field(default_factory=dict, max_length=20)
    last_text: str = Field(default="", max_length=300)


def _pairs(raw: str) -> dict[str, str]:
    pairs = {}
    for line in raw.splitlines():
        if not line.strip():
            continue
        key, eq, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not eq or not NODE_ID.fullmatch(key) or key in pairs or not 1 <= len(value) <= 300:
            raise ValueError("Укажите по одному значению на строку: ID_блока=ответ")
        pairs[key] = value
    if len(pairs) > 20:
        raise ValueError("До 20 значений каждого типа")
    return pairs


def parse_check(expected: str, path: str, choices: str, inputs: str, last_text: str) -> CheckSpec:
    given = _pairs(choices)
    if any(value not in "12345678" or len(value) != 1 for value in given.values()):
        raise ValueError("Порядковый номер кнопки: от 1 до 8")
    nodes = path.replace(",", " ").split()
    if not 1 <= len(nodes) <= 50 or not all(NODE_ID.fullmatch(node) for node in nodes):
        raise ValueError("Введите от 1 до 50 ID блоков по порядку через пробел или запятую")
    if expected not in {"completed", "awaiting_input", "awaiting_choice"}:
        raise ValueError("Выберите ожидаемый итог")
    return CheckSpec(expected=expected, path=nodes, choices={k: int(v) - 1 for k, v in given.items()},
                     inputs=_pairs(inputs), last_text=last_text.strip())


def run_check(spec: CheckSpec, scenario: Scenario) -> dict:
    data = simulate_scenario(SimulationRequest(scenario=scenario, choices=spec.choices, inputs=spec.inputs))
    trace = data["trace"]
    actual = [step["id"] for step in trace]
    reached_choices = {step["id"] for step in trace if "selected_option" in step}
    reached_inputs = {step["id"] for step in trace if step["kind"] == "input" and step.get("next")}
    unused = sorted((spec.choices.keys() - reached_choices) | (spec.inputs.keys() - reached_inputs))
    mismatch = next((
        (i, expected or "конец", observed or "конец")
        for i, (expected, observed) in enumerate(zip_longest(spec.path, actual), 1)
        if expected != observed
    ), None)
    text_ok = not spec.last_text or (trace and spec.last_text in trace[-1]["text"])
    passed = data["status"] == spec.expected and mismatch is None and not unused and bool(text_ok)
    return {
        "passed": passed, "actual": actual, "step": mismatch, "status": data["status"],
        "unused": unused, "text_ok": bool(text_ok),
    }


def _list(db, ident):
    return db.scalars(select(BuilderProjectCheck).where(
        BuilderProjectCheck.project_id == ident,
    ).order_by(BuilderProjectCheck.updated_at.desc(), BuilderProjectCheck.id).limit(LIMIT)).all()


def _one(db, project, raw):
    row = db.scalar(select(BuilderProjectCheck).where(
        BuilderProjectCheck.project_id == project.id, BuilderProjectCheck.id == project_id(raw),
    ))
    if row is None:
        raise HTTPException(404, "Проверка не найдена")
    return row


def _cases(db, project):
    try:
        return [(row, CheckSpec.model_validate_json(row.spec_json)) for row in _list(db, project.id)]
    except ValidationError:
        raise HTTPException(409, "Не удалось прочитать одну из проверок.") from None


def _context(db, project, selection: int | None):
    if selection:
        version = _get_version(db, project, selection)
        scenario_json, revision = version.scenario_json, version.revision
    else:
        scenario_json, revision = project.scenario_json, project_revision(project)
    return _scenario(scenario_json), revision


def _render(request, db, user, project, version, scenario, revision, cases, results=None, blocked=""):
    response = form_page(
        request, "graph_checks.html", user=user, project=project,
        scenario=scenario, revision=revision, states=STATES,
        versions=_versions(db, project.id), selection=version, cases=cases,
        results=results, blocked=blocked, limit=LIMIT,
    )
    response.headers.update({"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})
    return response


@router.get("/{id}/checks", response_class=HTMLResponse)
def open_checks(request: Request, id: str, version: int = Query(0, ge=0)):
    with session_factory()() as db:
        user, project = _owned(db, request, id)
        scenario, revision = _context(db, project, version)
        return _render(request, db, user, project, version, scenario, revision, _cases(db, project))


@router.get("/{id}/checks/web", response_class=HTMLResponse)
def open_web_preview(
    request: Request, id: str, revision: str = Query(pattern=r"^[0-9a-f]{64}$"),
    version: int = Query(0, ge=0), download: bool = Query(False),
):
    with session_factory()() as db:
        _, project = _owned(db, request, id)
        scenario, selected_revision = _context(db, project, version)
        if revision != selected_revision:
            raise HTTPException(409, "Черновик изменился. Откройте страницу проверки заново.")
        return web_preview(request, scenario, selected_revision, version, download)


@router.get("/{id}/checks/web-server")
def download_web_server(
    request: Request, id: str, revision: str = Query(pattern=r"^[0-9a-f]{64}$"),
    version: int = Query(0, ge=0),
):
    with session_factory()() as db:
        _, project = _owned(db, request, id)
        scenario, selected_revision = _context(db, project, version)
        if revision != selected_revision:
            raise HTTPException(409, "Черновик изменился. Откройте страницу проверки заново.")
        return web_server_export(scenario, selected_revision)


@router.post("/{id}/checks")
def save_check(
    request: Request, id: str, csrf_token: str = Form(""),
    check_id: str = Form("", max_length=36), expected_update: str = Form("", max_length=32),
    name: str = Form("", max_length=100), expected: str = Form(""),
    path: str = Form("", max_length=2050), choices: str = Form("", max_length=900),
    inputs: str = Form("", max_length=6900), last_text: str = Form("", max_length=300),
):
    with session_factory()() as db:
        _, project = _owned(db, request, id, lock=True)
        verify_csrf(request, csrf_token)
        try:
            spec = parse_check(expected, path, choices, inputs, last_text)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        name = name.strip()
        if not 2 <= len(name) <= 100 or any(ord(c) < 32 for c in name):
            raise HTTPException(422, "Название проверки: 2–100 символов, одна строка")
        if check_id:
            row = _one(db, project, check_id)
            if row.updated_at.isoformat() != expected_update:
                raise HTTPException(409, "Проверка была изменена, откройте страницу заново")
        else:
            if len(_list(db, project.id)) >= LIMIT:
                raise HTTPException(409, f"Можно сохранить не более {LIMIT} проверок")
            row = BuilderProjectCheck(project_id=project.id)
            db.add(row)
        row.name, row.spec_json, row.updated_at = name, spec.model_dump_json(), utcnow()
        db.commit()
        return RedirectResponse(f"/account/graph-project/{project.id}/checks", status_code=303)


@router.post("/{id}/checks/{check_id}/remove")
def remove_check(
    request: Request, id: str, check_id: str, csrf_token: str = Form(""),
    expected_update: str = Form("", max_length=32), confirm: str = Form(""),
):
    with session_factory()() as db:
        _, project = _owned(db, request, id, lock=True)
        verify_csrf(request, csrf_token)
        row = _one(db, project, check_id)
        if confirm != "yes":
            raise HTTPException(422, "Подтвердите удаление проверки")
        if row.updated_at.isoformat() != expected_update:
            raise HTTPException(409, "Проверка была изменена, откройте страницу заново")
        db.delete(row)
        db.commit()
        return RedirectResponse(f"/account/graph-project/{project.id}/checks", status_code=303)


@router.post("/{id}/checks/run", response_class=HTMLResponse)
def run_checks(
    request: Request, id: str, csrf_token: str = Form(""),
    revision: str = Form("", min_length=64, max_length=64), version: int = Form(0, ge=0),
    action: str = Form("run"),
):
    with session_factory()() as db:
        user, project = _owned(db, request, id)
        verify_csrf(request, csrf_token)
        scenario, selected_revision = _context(db, project, version)
        if revision != selected_revision:
            raise HTTPException(409, "Черновик изменился. Откройте страницу проверки заново.")
        cases = _cases(db, project)
        results = [(case, spec, run_check(spec, scenario)) for case, spec in cases]
        if action == "export":
            if not results or not all(item["passed"] for _, _, item in results):
                response = _render(request, db, user, project, version, scenario, selected_revision,
                                   cases, results, "ZIP не выдан: нужен успешный прогон всех сохранённых проверок.")
                response.status_code = 422
                return response
            response = export_scenario(scenario)
            response.headers.update({
                "X-Omni-Project-Revision": selected_revision,
                "X-Omni-Scenario-Checks": str(len(results)),
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            })
            return response
        if action != "run":
            raise HTTPException(422, "Неизвестное действие")
        return _render(request, db, user, project, version, scenario, selected_revision, cases, results)
