"""Strict draft preflight for the existing bounded interpreter.

The new endpoint never writes or calls providers. It deliberately does not change
the legacy workflow API or engine semantics for already-saved workflows.
"""
from __future__ import annotations

import json
import re
from collections import deque
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from automation.engine import (
    IDENT,
    MAX_STEPS,
    TEMPLATE,
    WorkflowDefinition,
    bounded,
    execute,
)

CONNECTORS = {"http", "google_docs", "google_sheets", "facebook_page", "instagram"}
FORBIDDEN = {"access_token", "api_key", "password", "client_secret", "authorization",
             "bearer_token", "private_key", "refresh_token", "secret", "token"}
ALLOWED = {
    "trigger": set(), "end": set(), "approval": set(),
    "set": {"variable", "value"}, "condition": {"variable", "operator", "value"},
    "transform": {"variable", "operation"},
    "http": {"method", "url", "body", "credential", "save_as"},
    "google_docs": {"action", "title", "credential", "save_as"},
    "google_sheets": {"action", "spreadsheet_id", "range", "rows", "credential", "save_as"},
    "facebook_page": {"action", "page_id", "message", "credential", "save_as"},
    "instagram": {"action", "account_id", "image_url", "caption", "credential", "save_as"},
}
OPERATORS = {"equals", "not_equals", "contains", "not_empty", "greater", "less"}


class DraftPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    definition: WorkflowDefinition
    input: dict[str, Any] = Field(default_factory=dict, max_length=50)


class DraftExport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    definition: WorkflowDefinition


def _secret_keys(value):
    if isinstance(value, dict):
        return any(str(key).casefold() in FORBIDDEN or _secret_keys(item) for key, item in value.items())
    return isinstance(value, list) and any(_secret_keys(item) for item in value)


def _refs(value):
    if isinstance(value, str):
        return set(TEMPLATE.findall(value))
    if isinstance(value, dict):
        return set().union(*(_refs(item) for item in value.values())) if value else set()
    if isinstance(value, list):
        return set().union(*(_refs(item) for item in value)) if value else set()
    return set()


def _ports(node):
    if node.kind == "condition":
        return [node.true_target, node.false_target]
    if node.kind == "end":
        return []
    return [node.next]


def _declared(node):
    if node.kind in {"set", "transform"}:
        return node.config.get("variable")
    if node.kind in CONNECTORS:
        return node.config.get("save_as")
    return None


def validate_draft(workflow: WorkflowDefinition, input_data: dict | None = None) -> dict:
    """Check structure and definite variable assignment across every reachable path."""
    bounded(workflow.model_dump())
    if input_data is not None:
        bounded(input_data)
        if any(not IDENT.fullmatch(key) for key in input_data):
            raise ValueError("Имена входов: латинская буква, затем буквы, цифры, _ или -")
        if _secret_keys(input_data):
            raise ValueError("Не вводите ключи доступа или пароли в тестовые данные")
    issues = []
    seen_issues = set()
    def issue(node, code, message, level="error"):
        key = (node, code, message)
        if key not in seen_issues:
            seen_issues.add(key)
            issues.append({"node": node, "code": code, "level": level, "message": message})

    nodes = {node.id: node for node in workflow.nodes}
    if nodes[workflow.start].kind != "trigger":
        issue(workflow.start, "entry", "Начало должно быть событием")
    if sum(node.kind == "trigger" for node in workflow.nodes) != 1:
        issue(workflow.start, "trigger_count", "В схеме должен быть один стартовый триггер")
    for node in workflow.nodes:
        config = node.config
        if node.kind not in ALLOWED:
            issue(node.id, "unsupported", "Этот узел редактируется в другом конструкторе")
            continue
        if set(config) - ALLOWED[node.kind] or _secret_keys(config):
            issue(node.id, "configuration", "Неизвестные поля или секреты в настройках узла")
        if any(target == node.id for target in _ports(node)):
            issue(node.id, "cycle", "Узел не может ссылаться на самого себя в этой проверке")
        if node.kind == "condition":
            if node.next or config.get("operator", "equals") not in OPERATORS:
                issue(node.id, "condition", "Укажите две ветки и допустимый оператор")
        elif node.true_target or node.false_target:
            issue(node.id, "ports", "У этого действия допускается только один выход")
        out = _declared(node)
        if out is not None and (not isinstance(out, str) or (out and not IDENT.fullmatch(out))):
            issue(node.id, "output", "Недопустимое имя выходной переменной")
        if node.kind == "transform" and config.get("operation") not in {"uppercase", "lowercase", "strip"}:
            issue(node.id, "transform", "Выберите поддерживаемую операцию")
        if node.kind == "google_docs" and (config.get("action") != "create" or not str(config.get("title", "")).strip()):
            issue(node.id, "docs", "Укажите название создаваемого документа")
        if node.kind == "google_sheets":
            rows = config.get("rows")
            if config.get("action") != "append" or not isinstance(rows, list) or not 1 <= len(rows) <= 25 or any(
                not isinstance(row, list) or not 1 <= len(row) <= 20 for row in rows or []
            ):
                issue(node.id, "rows", "Укажите 1–25 строк по 1–20 ячеек")
            spreadsheet = str(config.get("spreadsheet_id", ""))
            if not (re.fullmatch(r"[A-Za-z0-9_-]{20,100}", spreadsheet) or TEMPLATE.fullmatch(spreadsheet)):
                issue(node.id, "spreadsheet", "Укажите ID таблицы или ссылку на входную переменную")
        if node.kind in {"facebook_page", "instagram"}:
            key = "page_id" if node.kind == "facebook_page" else "account_id"
            value = str(config.get(key, ""))
            if not (re.fullmatch(r"[0-9]{1,40}", value) or TEMPLATE.fullmatch(value)):
                issue(node.id, "account", "Укажите числовой ID или ссылку на входную переменную")
            if node.kind == "facebook_page" and (config.get("action") != "publish" or not str(config.get("message", ""))):
                issue(node.id, "message", "Укажите текст публикации")
            if node.kind == "instagram" and (config.get("action") != "publish_image"
                    or not (str(config.get("image_url", "")).startswith("https://")
                            or TEMPLATE.fullmatch(str(config.get("image_url", ""))))):
                issue(node.id, "media", "Укажите HTTPS-ссылку на изображение")
        if node.kind == "http":
            url = str(config.get("url", ""))
            if not (url.startswith("https://") or TEMPLATE.fullmatch(url)) or config.get("method", "GET") not in {"GET", "POST"}:
                issue(node.id, "http", "Укажите HTTPS-адрес и метод GET или POST")
        if node.kind in CONNECTORS:
            issue(node.id, "external", "Внешний шаг будет только смоделирован; доступ и права не проверяются", "warning")

    # Reachability + topological order; reject cycles instead of silently truncating a graph.
    reached = set()
    queue = deque([workflow.start])
    while queue:
        current = queue.popleft()
        if current in reached:
            continue
        reached.add(current)
        queue.extend(target for target in _ports(nodes[current]) if target in nodes)
    incoming = {key: set() for key in reached}
    for key in reached:
        for target in _ports(nodes[key]):
            if target in incoming:
                incoming[target].add(key)
    indegree = {key: len(value) for key, value in incoming.items()}
    ready = deque(sorted(key for key, degree in indegree.items() if degree == 0))
    order = []
    depth = {}
    while ready:
        current = ready.popleft()
        order.append(current)
        depth[current] = 1 + max((depth[parent] for parent in incoming[current]), default=0)
        for target in set(_ports(nodes[current])):
            if target in indegree:
                indegree[target] -= 1
                if indegree[target] == 0:
                    ready.append(target)
    if len(order) != len(reached):
        issue(workflow.start, "cycle", "Есть циклический маршрут; тестовый редактор проверяет конечные пути")
    if max(depth.values(), default=0) > MAX_STEPS:
        issue(workflow.start, "step_limit", "Путь превышает 50 шагов движка")
    for node in workflow.nodes:
        if node.id not in reached:
            issue(node.id, "unreachable", "Блок не связан со стартом", "warning")
    if not any(nodes[key].kind == "end" for key in reached):
        issue(workflow.start, "no_end", "Добавьте достижимый блок завершения")

    # Export/import do not know the inputs; only report mappings during a concrete preview.
    if input_data is not None and len(order) == len(reached):
        assigned = {}
        for key in order:
            node = nodes[key]
            shared = set(input_data) if key == workflow.start else set.intersection(
                *(assigned[parent] for parent in incoming[key])) if incoming[key] else set(input_data)
            refs = _refs(node.config)
            if node.kind in {"condition", "transform"}:
                refs.add(node.config["variable"])
            for var in sorted(refs - shared):
                issue(key, "mapping", f"Переменная {var} не задана на каждом входящем пути")
            output = _declared(node)
            assigned[key] = shared | ({output} if isinstance(output, str) and output else set())

    return {"valid": not any(item["level"] == "error" for item in issues),
            "nodes": len(nodes), "reachable": len(reached), "longest_path": max(depth.values(), default=0),
            "issues": issues, "network_calls": 0}


def preview(data: DraftPreview) -> dict:
    review = validate_draft(data.definition, data.input)
    result = execute(data.definition, data.input, live=False, approval=False, preview_details=True).public() if review["valid"] else None
    return {"review": review, "result": result, "mode": "dry_run", "saved": False,
            "external_calls_executed": False}


def export_definition(definition: WorkflowDefinition) -> str:
    review = validate_draft(definition)
    if not review["valid"]:
        raise ValueError("Исправьте ошибки структуры перед выгрузкой")
    # Preserve the ordinary WorkflowDefinition contract: no tenant IDs or additional metadata.
    # Operator credential references are omitted, never rendered as reusable secrets.
    data = definition.model_dump()
    for node in data["nodes"]:
        node["config"].pop("credential", None)
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"
