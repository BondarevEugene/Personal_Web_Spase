"""Private visual editing and sandbox attached to existing workflow storage."""
from __future__ import annotations

import base64
import binascii
import json
import re
from datetime import datetime, timedelta
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from api.automation import csrf, require_user, row_for
from automation.engine import WorkflowDefinition
from automation.integration_catalog import PROVIDERS
from automation.process_canvas import (
    CATALOG,
    DEFAULTS,
    FIXTURES,
    PORTS,
    Canvas,
    from_workflow,
    run_canvas,
    template,
    to_workflow,
)
from automation.process_pilot import (
    MAX_FILE,
    MAX_RUNS,
    RETENTION_DAYS,
    Event,
    finish_export,
    pilot_template,
    resume,
    start,
)
from automation.process_sheets import (
    MAX_ROW,
    SheetsExportError,
    configured_target,
    export_row,
)
from portal import managed_bot_graphs as managed
from portal.db import lead_intake_configured, session_factory
from portal.fleet_direct import menu_graph_ready, menu_receipt
from portal.models import (
    AutomationWorkflow,
    Customer,
    ProcessPilotRun,
    ProcessSheetsExport,
    utcnow,
    uuid,
)
from portal.routes import current_customer, form_page
from portal.security import secure_request
from portal.support_admin import require_operator
from portal.telegram_service import confirmation_promise
from portal.telegram_service import settings as support_settings

router = APIRouter(prefix="/automation/canvas", tags=["Process Canvas"])


class SaveCanvas(BaseModel):
    model_config = ConfigDict(extra="forbid")
    canvas: Canvas
    revision: int | None = Field(None, ge=1)


class SandboxRun(BaseModel):
    model_config = ConfigDict(extra="forbid")
    canvas: Canvas
    fixture: Literal["known", "guest", "failure"]


def _data(content):
    return JSONResponse(content, headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})


def _saved(row):
    try:
        definition = WorkflowDefinition.model_validate_json(row.definition_json)
        canvas = from_workflow(definition)
    except (ValueError, KeyError, TypeError):
        raise HTTPException(404, "Полотно не найдено") from None
    return {"id": row.id, "revision": row.revision, "canvas": canvas.model_dump()}


def _render_canvas(request, user, *, binding=None, state=None, management_ready=False):
    catalog = dict(CATALOG)
    if binding and binding.adapter == managed.FOOD_MENU.adapter:
        catalog["trigger"] = ("Тип меню выбран", "Вход · Food_Porn", "channel", {"telegram": "Telegram"})
        catalog["end"] = ("Дальше: согласие и оплата", "Защищённые шаги", "label", {})
    elif binding == managed.FOOD_STOREFRONT:
        catalog["trigger"] = ("Открыто главное меню", "Вход · Food_Porn", "channel", {"telegram": "Telegram"})
        catalog["end"] = ("Заказы, цены, помощь", "Защищённые кнопки", "label", {})
    elif binding:
        catalog["trigger"] = ("Заявка записана", "Вход · рабочий бот", "channel", {"telegram": "Telegram"})
        catalog["reply"] = ("Подтверждение клиенту", "Ответ · Telegram", "message", {})
        catalog["end"] = ("Меню поддержки", "Завершение", "label", {})
    response = form_page(request, "process_canvas.html", user=user, initial={
        "canvas": state["canvas"] if state else template().model_dump(), "catalog": catalog, "ports": PORTS,
        "pilot_canvas": pilot_template().model_dump(),
        "sheets_canvas": pilot_template(sheets=True).model_dump(),
        "sheets_ready": bool(configured_target(user.id)) if not binding else False,
        "defaults": DEFAULTS, "fixtures": {key: label for key, (label, _) in FIXTURES.items()},
        "management": {"key": binding.key, "state": state, "ready": management_ready, "mode": binding.adapter} if binding else None,
    }, providers=PROVIDERS, binding=binding)
    response.headers.update({
        "Cache-Control": "no-store", "X-Robots-Tag": "noindex",
        "Content-Security-Policy": (
            "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
        ),
    })
    return response


@router.get("")
def canvas_page(request: Request):
    secure_request(request)
    with session_factory()() as db:
        user = current_customer(request, db)
        if not user:
            return RedirectResponse("/account/login?next=/automation/canvas", status_code=303)
    return _render_canvas(request, user)


def _managed_ready(binding, db, *, route_graph=False):
    if binding.adapter == managed.FOOD_MENU.adapter:
        return menu_graph_ready(db, extended=True, routes=route_graph)
    if binding == managed.FOOD_STOREFRONT:
        version, _ = managed.active_storefront(db)
        return menu_receipt(db, version, storefront=True)["state"] in {"confirmed", "different"}
    return all(support_settings())


def _ready_for_saved_draft(binding, db, state) -> bool:
    if not _managed_ready(binding, db, route_graph=True):
        return False
    return (
        binding != managed.FOOD_MENU
        or not managed.needs_flexible_routes(Canvas.model_validate(state["canvas"]))
        or menu_graph_ready(db, flexible=True)
    )


def _binding(ident):
    binding = managed.BINDINGS.get(ident)
    if binding is None:
        raise HTTPException(404, "Для этого бота нет управляемого сценария.")
    return binding


class ManagedSave(BaseModel):
    model_config = ConfigDict(extra="forbid")
    canvas: Canvas
    revision: int = Field(strict=True, ge=0, le=2_000_000_000)


class ManagedSwitch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(strict=True, ge=1, le=2_000_000_000)
    confirm: bool = Field(strict=True)
    version: int | None = Field(None, strict=True, ge=0, le=2_000_000_000)


@router.get("/managed/{ident}")
def managed_page(request: Request, ident: str):
    secure_request(request)
    with session_factory()() as db:
        if not current_customer(request, db):
            from portal.routes import WORKSPACE_LOGIN_TARGETS

            path = request.url.path
            target = "/account/login?next=" + path if path in WORKSPACE_LOGIN_TARGETS else "/account/login"
            return RedirectResponse(target, status_code=303, headers={"Cache-Control": "no-store"})
        user = require_operator(request, db)
        binding = _binding(ident)
        state = managed.get_state(db, binding)
        food = binding == managed.FOOD_MENU
        if food:
            state["canvas"] = managed.food_branch_canvas(Canvas.model_validate(state["canvas"])).model_dump()
            state["receipt"] = menu_receipt(db, state["active"])
        if binding == managed.FOOD_STOREFRONT:
            state["receipt"] = menu_receipt(db, state["active"], storefront=True)
        ready = _ready_for_saved_draft(binding, db, state)
    return _render_canvas(request, user, binding=binding, state=state, management_ready=ready)


@router.get("/managed/{ident}/runtime")
def managed_runtime(request: Request, ident: str):
    with session_factory()() as db:
        require_operator(request, db)
        binding = _binding(ident)
        if binding not in (managed.FOOD_MENU, managed.FOOD_STOREFRONT):
            raise HTTPException(404)
        storefront = binding == managed.FOOD_STOREFRONT
        active = managed.active_storefront(db)[0] if storefront else managed.food_release_number(db)
        return _data({"active": active, "receipt": menu_receipt(db, active, storefront=storefront),
                      "ready": _ready_for_saved_draft(binding, db, managed.get_state(db, binding))})


@router.get("/managed/{ident}/versions/{version}")
def inspect_managed_version(request: Request, ident: str, version: int):
    with session_factory()() as db:
        require_operator(request, db)
        binding = _binding(ident)
        if not 0 <= version < 2**31:
            raise HTTPException(404)
        try:
            canvas = managed.version_canvas(db, binding, version)
            preview = managed.preview(binding, canvas, confirmation_promise())
            if binding == managed.FOOD_MENU:
                canvas = managed.food_branch_canvas(canvas)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from None
        except ValueError:
            raise HTTPException(422, "Не удалось прочитать архивную схему.") from None
        return _data({"canvas": canvas.model_dump(), "preview": preview["reply"]})


@router.put("/managed/{ident}/draft")
async def save_managed_draft(request: Request, ident: str):
    # The same size cap as the closed pilot applies before JSON validation.
    payload = await _bounded_payload(request, ManagedSave)
    with session_factory()() as db:
        user = require_operator(request, db)
        csrf(request)
        if not lead_intake_configured():
            raise HTTPException(503, "Постоянная база портала недоступна.")
        try:
            state = managed.save(db, _binding(ident), actor=user.id,
                                 canvas=payload.canvas, revision=payload.revision)
        except managed.ConcurrentEdit as exc:
            raise HTTPException(409, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
    return _data(state)


@router.post("/managed/{ident}/preview")
async def preview_managed_draft(request: Request, ident: str):
    payload = await _bounded_payload(request, ManagedSave)
    with session_factory()() as db:
        require_operator(request, db)
        csrf(request)
        try:
            binding = _binding(ident)
            canvas = managed.food_editor_canvas(payload.canvas) if binding == managed.FOOD_MENU else payload.canvas
            preview = managed.preview(binding, canvas, confirmation_promise())
            if binding == managed.FOOD_MENU:
                version, live, live_intros = managed.active_flexible_food_routes(db)
                draft = managed.compile_food_routes(canvas)
                draft_intros = managed.food_intros(canvas)
                preview["changes"] = [
                    {"meal": label, "before": (managed.intro_label(live_intros[meal]) + " → ".join(managed.STEP_LABELS[step] for step in live[meal])
                                               if version else "Встроенный сценарий Food_Porn"),
                     "after": managed.intro_label(draft_intros[meal]) + " → ".join(managed.STEP_LABELS[step] for step in draft[meal])}
                    for meal, (_, _, label) in managed.MEAL_ROUTES.items() if not version or draft[meal] != live[meal] or draft_intros[meal] != live_intros[meal]
                ]
            if binding == managed.FOOD_STOREFRONT:
                _, live_order = managed.active_storefront(db)
                draft_order = managed.compile_storefront(canvas)
                preview["changes"] = [] if draft_order == live_order else [{
                    "meal": "Главное меню", "before": managed.storefront_path(live_order),
                    "after": managed.storefront_path(draft_order),
                }]
            return _data(preview)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None


@router.post("/managed/{ident}/release")
def release_managed_draft(request: Request, ident: str, payload: ManagedSwitch):
    with session_factory()() as db:
        user = require_operator(request, db)
        csrf(request)
        binding = _binding(ident)
        if not payload.confirm:
            raise HTTPException(422, "Подтвердите изменение рабочего сценария.")
        if not lead_intake_configured():
            raise HTTPException(503, "Постоянная база портала недоступна.")
        if payload.version is None:
            route_graph = binding == managed.FOOD_MENU and managed.is_meal_graph(
                Canvas.model_validate(managed.get_state(db, binding)["canvas"]),
            )
            if not _managed_ready(binding, db, route_graph=route_graph):
                raise HTTPException(409, "Рабочий бот ещё не поддерживает эту схему. Можно проверить черновик.")
        try:
            if binding == managed.FOOD_MENU and payload.version != 0:
                target = (
                    Canvas.model_validate(managed.get_state(db, binding)["canvas"])
                    if payload.version is None else managed.version_canvas(db, binding, payload.version)
                )
                if managed.needs_flexible_routes(target) and not menu_graph_ready(db, flexible=True):
                    raise HTTPException(409, "Бот ещё не подтвердил поддержку новых блоков. Черновик сохранён.")
            return _data(managed.switch(db, binding, actor=user.id, revision=payload.revision,
                                        to_version=payload.version))
        except managed.ConcurrentEdit as exc:
            raise HTTPException(409, str(exc)) from None
        except (ValueError, LookupError) as exc:
            raise HTTPException(422, str(exc)) from None


@router.get("/drafts")
def drafts(request: Request):
    with session_factory()() as db:
        user = require_user(request, db)
        rows = db.scalars(select(AutomationWorkflow).where(AutomationWorkflow.customer_id == user.id)
                          .order_by(AutomationWorkflow.updated_at.desc()).limit(50))
        saved = []
        for row in rows:
            try:
                saved.append(_saved(row))
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise
        return _data({"drafts": saved})


@router.post("/drafts")
def create_draft(request: Request, data: SaveCanvas):
    with session_factory()() as db:
        user = require_user(request, db)
        csrf(request)
        if not lead_intake_configured():
            raise HTTPException(503, "Постоянная база портала недоступна")
        count = db.scalar(select(func.count()).select_from(AutomationWorkflow)
                          .where(AutomationWorkflow.customer_id == user.id))
        if count >= 50:
            raise HTTPException(409, "Достигнут лимит черновиков аккаунта")
        row = AutomationWorkflow(customer_id=user.id, name=data.canvas.name,
                                 definition_json=to_workflow(data.canvas).model_dump_json(), revision=1)
        db.add(row)
        db.commit()
        return _data(_saved(row))


@router.put("/drafts/{ident}")
def update_draft(request: Request, ident: str, data: SaveCanvas):
    with session_factory()() as db:
        user = require_user(request, db)
        csrf(request)
        if not lead_intake_configured():
            raise HTTPException(503, "Постоянная база портала недоступна")
        row = row_for(db, user.id, ident)
        _saved(row)
        if data.revision != row.revision:
            raise HTTPException(409, "Черновик изменился. Откройте сохранённую версию заново.")
        values = {"name": data.canvas.name, "definition_json": to_workflow(data.canvas).model_dump_json(),
                  "revision": row.revision + 1, "updated_at": utcnow()}
        changed = db.execute(update(AutomationWorkflow).where(
            AutomationWorkflow.id == row.id, AutomationWorkflow.customer_id == user.id,
            AutomationWorkflow.revision == data.revision,
        ).values(**values).execution_options(synchronize_session=False))
        if changed.rowcount != 1:
            raise HTTPException(409, "Черновик изменился. Откройте сохранённую версию заново.")
        db.commit()
        return _data({"id": ident, "revision": values["revision"], "canvas": data.canvas.model_dump()})


@router.post("/run")
def run_sandbox(request: Request, data: SandboxRun):
    with session_factory()() as db:
        require_user(request, db)
        csrf(request)
    result = run_canvas(data.canvas, data.fixture)
    return _data({"status": result["status"], "trace": result["trace"], "external_calls": False})


class PilotStart(BaseModel):
    model_config = ConfigDict(extra="forbid")
    canvas: Canvas
    contact: Literal["known", "guest"]
    fail_once: bool = False
    event: Event


class PilotContinue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    turn: int = Field(ge=1)
    action: Literal["answer", "retry", "check"]
    event: Event | None = None


async def _bounded_payload(request, model):
    # FastAPI's default JSON parser reads the whole payload before validation.
    limit = 400_000
    chunks = bytearray()
    async for chunk in request.stream():
        if len(chunks) + len(chunk) > limit:
            raise HTTPException(413, "Размер запроса превышен")
        chunks.extend(chunk)
    try:
        return model.model_validate_json(chunks)
    except ValidationError:
        raise HTTPException(422, "Проверьте поля пилота, текст и файл") from None


def _event(event):
    if event.type != "document":
        return event.model_dump(exclude={"file_b64"}), None
    try:
        raw = base64.b64decode(event.file_b64, validate=True)
    except (ValueError, binascii.Error):
        raise HTTPException(422, "Файл не удалось прочитать") from None
    if not 0 < len(raw) <= MAX_FILE:
        raise HTTPException(422, "Файл должен быть не больше 256 КиБ")
    filename = event.filename
    if not re.fullmatch(r"[\w .()\-]{1,100}", filename) or filename.startswith("."):
        raise HTTPException(422, "Переименуйте файл: допустимы буквы, цифры, пробел, точка, скобки и дефис")
    ext = filename.rsplit(".", 1)[-1].lower()
    signatures = {"pdf": b"%PDF-", "png": b"\x89PNG\r\n\x1a\n", "jpg": b"\xff\xd8\xff", "jpeg": b"\xff\xd8\xff"}
    if ext == "txt":
        try:
            if "\0" in raw.decode("utf-8"):
                raise ValueError
        except ValueError:
            raise HTTPException(422, "Поддерживаются текстовые файлы в UTF-8") from None
    elif ext not in signatures or not raw.startswith(signatures[ext]):
        raise HTTPException(422, "Выберите TXT, PDF, PNG или JPEG")
    return event.model_dump(exclude={"file_b64"}), raw


def _recent():
    return utcnow() - timedelta(days=RETENTION_DAYS)


def _pilot_row(db, customer_id, ident):
    row = db.scalar(select(ProcessPilotRun).where(
        ProcessPilotRun.id == ident, ProcessPilotRun.customer_id == customer_id,
        ProcessPilotRun.created_at >= _recent(),
    ))
    if row is None:
        raise HTTPException(404, "Пилот не найден или истёк срок хранения")
    return row


def _pilot_public(row, state=None, turn=None):
    state = state or json.loads(row.state_json)
    return {
        "id": row.id, "turn": row.turn if turn is None else turn, "status": state["status"],
        "trace": state["trace"], "messages": state["messages"], "operator": state["operator"],
        "ticket": state["ticket"], "until": state["waiting"]["until"] + "Z" if state["waiting"] else None,
        "retry": bool(state["retry"]) and state["status"] == "failed",
        "export_pending": state["status"] in {"export_ready", "export_failed"},
        "export_address": state.get("export_address"),

    }


@router.get("/pilot")
def list_pilot(request: Request):
    with session_factory()() as db:
        user = require_user(request, db)
        if not lead_intake_configured():
            raise HTTPException(503, "Постоянная база портала недоступна")
        rows = db.scalars(select(ProcessPilotRun).where(
            ProcessPilotRun.customer_id == user.id, ProcessPilotRun.created_at >= _recent(),
        ).order_by(ProcessPilotRun.created_at.desc()).limit(MAX_RUNS))
        return _data({"runs": [
            {"id": row.id, "name": json.loads(row.canvas_json)["name"],
             "status": json.loads(row.state_json)["status"]} for row in rows
        ]})


@router.post("/pilot")
async def launch_pilot(request: Request):
    csrf(request)
    data = await _bounded_payload(request, PilotStart)
    return await run_in_threadpool(_launch_pilot, request, data)


def _launch_pilot(request, data):
    with session_factory()() as db:
        user = require_user(request, db)
        if not lead_intake_configured():
            raise HTTPException(503, "Постоянная база портала недоступна")
        event, raw = _event(data.event)
        ident = uuid()
        try:
            state = start(data.canvas, event, known=data.contact == "known", fail_once=data.fail_once,
                          now=utcnow(), ident=ident)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        db.execute(select(Customer.id).where(Customer.id == user.id).with_for_update())
        db.execute(delete(ProcessPilotRun).where(
            ProcessPilotRun.customer_id == user.id, ProcessPilotRun.created_at < _recent(),
        ))
        count = db.scalar(select(func.count()).select_from(ProcessPilotRun)
                          .where(ProcessPilotRun.customer_id == user.id))
        if count >= MAX_RUNS:
            raise HTTPException(409, "Удалите старый прогон. Лимит: 20 прогонов на аккаунт.")
        row = ProcessPilotRun(id=ident, customer_id=user.id, canvas_json=data.canvas.model_dump_json(),
                              state_json=json.dumps(state, ensure_ascii=False), file_data=raw)
        db.add(row)
        db.commit()
        return _data(_pilot_public(row, state))


@router.get("/pilot/{ident}")
def get_pilot(request: Request, ident: str):
    with session_factory()() as db:
        user = require_user(request, db)
        row = _pilot_row(db, user.id, ident)
        return _data(_pilot_public(row))


@router.post("/pilot/{ident}")
async def continue_pilot(request: Request, ident: str):
    csrf(request)
    data = await _bounded_payload(request, PilotContinue)
    return await run_in_threadpool(_continue_pilot, request, ident, data)


def _continue_pilot(request, ident, data):
    with session_factory()() as db:
        user = require_user(request, db)
        row = _pilot_row(db, user.id, ident)
        if row.turn != data.turn:
            raise HTTPException(409, "Прогон уже обновлён. Откройте его заново.")
        if (data.action == "answer") != bool(data.event):
            raise HTTPException(422, "Для ответа требуется событие")
        state = json.loads(row.state_json)
        now = utcnow()
        event, raw = None, None
        waiting = state["waiting"]
        if data.event and waiting and now < datetime.fromisoformat(waiting["until"]):
            event, raw = _event(data.event)
            if row.file_data is not None and raw is not None:
                raise HTTPException(422, "В пилоте поддерживается один файл на заявку")
        canvas = Canvas.model_validate_json(row.canvas_json)
        if not resume(canvas, state, data.action, event, now=now, ident=row.id):
            if data.action == "check":
                return _data(_pilot_public(row, state))
            raise HTTPException(409, "Прогон сейчас не принимает это действие")
        values = {"state_json": json.dumps(state, ensure_ascii=False), "turn": row.turn + 1}
        if raw is not None:
            values["file_data"] = raw
        changed = db.execute(update(ProcessPilotRun).where(
            ProcessPilotRun.id == row.id, ProcessPilotRun.customer_id == user.id, ProcessPilotRun.turn == data.turn,
        ).values(**values).execution_options(synchronize_session=False))
        if changed.rowcount != 1:
            raise HTTPException(409, "Прогон уже обновлён. Откройте его заново.")
        db.commit()
        return _data(_pilot_public(row, state, values["turn"]))


@router.delete("/pilot/{ident}")
def delete_pilot(request: Request, ident: str):
    with session_factory()() as db:
        user = require_user(request, db)
        csrf(request)
        row = _pilot_row(db, user.id, ident)
        db.delete(row)
        db.commit()
        return _data({"deleted": True})


@router.get("/pilot/{ident}/attachment")
def download_pilot(request: Request, ident: str):
    with session_factory()() as db:
        user = require_user(request, db)
        row = _pilot_row(db, user.id, ident)
        ticket = json.loads(row.state_json)["ticket"]
        if not ticket or not ticket["attachment"] or row.file_data is None:
            raise HTTPException(404, "Вложение не найдено")
        return Response(row.file_data, media_type="application/octet-stream", headers={
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "X-Robots-Tag": "noindex",
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(ticket["attachment"], safe=""),
        })



class SheetsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    turn: int = Field(ge=1)
    confirm: Literal[True]


@router.post("/pilot/{ident}/sheets")
async def confirm_sheets(request: Request, ident: str):
    csrf(request)
    data = await _bounded_payload(request, SheetsRequest)
    return await run_in_threadpool(_export_sheets, request, ident, data)


def _export_sheets(request, ident, data):
    with session_factory()() as db:
        user = require_user(request, db)
        row = _pilot_row(db, user.id, ident)
        target = configured_target(user.id)
        if target is None or not lead_intake_configured():
            raise HTTPException(409, "Тестовая таблица Google Sheets не подключена")
        state = json.loads(row.state_json)
        if state.get("export_address"):
            return _data(_pilot_public(row, state))
        if row.turn != data.turn or state["status"] not in {"export_ready", "export_failed"}:
            raise HTTPException(409, "Нет шага Google Sheets, ожидающего выгрузки")
        canvas = Canvas.model_validate_json(row.canvas_json)
        if not any(b.kind == "sheets" and b.id == state.get("export_node") for b in canvas.blocks):
            raise HTTPException(409, "Шаг выгрузки не найден в сохранённой схеме")
        ticket = state["ticket"]
        if not ticket or ticket["id"] != f"PILOT-{row.id}":
            raise HTTPException(409, "Выгружать можно только тестовую заявку этого прогона")
        reservation = db.scalar(select(ProcessSheetsExport).where(ProcessSheetsExport.run_id == row.id))
        if reservation is None:
            reservation = ProcessSheetsExport(run_id=row.id, target_hash=target.fingerprint)
            db.add(reservation)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                raise HTTPException(409, "Выгрузка уже запущена. Обновите состояние прогона.") from None
        if reservation.target_hash != target.fingerprint:
            raise HTTPException(409, "Назначение изменилось. Запустите новый тестовый прогон.")
        index = reservation.id + 1
        if index > MAX_ROW:
            raise HTTPException(409, "Исчерпан лимит тестовых строк")
        # Never export user input, messages, identities, filenames or attachments.
        values = [ticket["id"], "TEST", "sales" if ticket["queue"] == "sales" else "support",
                  row.created_at.isoformat(timespec="seconds") + "Z"]
        address, error = None, None
        try:
            address = export_row(target, index, values)
        except SheetsExportError as exc:
            error = str(exc)
        state["trace"] = state["trace"][-75:]
        state["operator"] = state["operator"][-15:]
        state["messages"] = state["messages"][-25:]
        state["waiting"] = None
        finish_export(canvas, state, address=address, error=error, now=utcnow(), ident=row.id)
        changed = db.execute(update(ProcessPilotRun).where(
            ProcessPilotRun.id == row.id, ProcessPilotRun.customer_id == user.id, ProcessPilotRun.turn == data.turn,
        ).values(state_json=json.dumps(state, ensure_ascii=False), turn=data.turn + 1)
            .execution_options(synchronize_session=False))
        if changed.rowcount != 1:
            raise HTTPException(409, "Прогон уже обновлён. Откройте его заново.")
        db.commit()
        return _data(_pilot_public(row, state, data.turn + 1))
