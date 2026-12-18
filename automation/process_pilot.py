"""Execute the actual canvas against private web-chat and CRM pilot adapters."""
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from automation.process_canvas import PORTS, Block, Canvas

MAX_FILE = 256 * 1024
MAX_RUNS = 20
RETENTION_DAYS = 7


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["message", "document", "button"]
    text: str = Field(default="", max_length=1200)
    filename: str = Field(default="", max_length=100)
    file_b64: str = Field(default="", max_length=4 * ((MAX_FILE + 2) // 3))

    @model_validator(mode="after")
    def shape(self):
        if self.type == "document":
            if not self.filename or not self.file_b64:
                raise ValueError("Для события «Документ» нужен файл")
        elif self.filename or self.file_b64 or not self.text.strip():
            raise ValueError("Укажите непустой текст события")
        return self


def pilot_template(sheets=False):
    nodes = [
        ("entry", "trigger", "web", 40, 230, {"next": "org"}),
        ("org", "lookup", "email", 240, 230, {"next": "known"}),
        ("known", "condition", "organization", 440, 230, {"true_target": "ticket", "false_target": "guest"}),
        ("guest", "reply", "Организация не найдена. Создаю заявку без привязки.", 440, 410, {"next": "ticket"}),
        ("ticket", "create", "support", 680, 230, {"next": "is_file", "false_target": "alert"}),
        ("alert", "notify", "CRM недоступна. Можно повторить создание заявки.", 680, 65, {"next": "done"}),
        ("is_file", "event_type", "document", 890, 230, {"true_target": "file", "false_target": "question"}),
        ("file", "attach", "incoming", 890, 410, {"next": "question"}),
        ("question", "reply", "Заявка {{ticket}} принята. Когда вам удобно, чтобы мы связались?", 1120, 230,
         {"next": "wait"}),
        ("wait", "wait", "15", 1330, 230, {"next": "update", "false_target": "timeout"}),
        ("update", "update", "incoming", 1550, 230, {"next": "confirm"}),
        ("confirm", "reply", "Спасибо! Уточнение внесено в заявку {{ticket}}.", 1770, 230, {"next": "done"}),
        ("timeout", "notify", "Уточнение не поступило. Заявка остаётся открытой.", 1550, 410, {"next": "done"}),
        ("done", "end", "Готово", 1990, 230, {}),
    ]
    if sheets:
        next(node for node in nodes if node[0] == "confirm")[5]["next"] = "sheets"
        nodes[-1] = ("done", "end", "Готово", 2410, 230, {})
        nodes.extend([
            ("sheets", "sheets", "test_ticket", 1990, 230, {"next": "done", "false_target": "sheet_error"}),
            ("sheet_error", "notify", "Тестовая запись не подтверждена. Можно повторить.", 2190, 420,
             {"next": "done"}),
        ])
    name = "Поддержка → Google Sheets" if sheets else "Поддержка · Закрытый пилот"
    return Canvas(name=name, blocks=[
        Block(id=i, kind=k, value=v, x=x, y=y, links=links) for i, k, v, x, y, links in nodes
    ])


def validate_pilot(canvas: Canvas):
    nodes = {b.id: b for b in canvas.blocks}
    if sum(b.kind == "sheets" for b in canvas.blocks) > 1:
        raise ValueError("В пилоте разрешён один блок Google Sheets")
    entry = next(b for b in canvas.blocks if b.kind == "trigger")
    if entry.value != "web":
        raise ValueError("Закрытый пилот принимает только события веб-чата")
    done, active = set(), set()

    def visit(node):
        if node.id in active:
            raise ValueError("Замкнутые цепочки не поддерживаются в пилоте")
        if node.id in done:
            return
        if set(PORTS[node.kind]) != set(node.links):
            raise ValueError(f"Соедините все выходы блока «{node.id}»")
        if node.kind == "lookup" and node.value != "email":
            raise ValueError("В веб-чате организация определяется только по демо-почте")
        active.add(node.id)
        for target in node.links.values():
            visit(nodes[target])
        active.remove(node.id)
        done.add(node.id)

    visit(entry)
    if done != set(nodes):
        raise ValueError("В схеме есть блоки, не связанные с входным событием")
    return entry.id


def start(canvas, event, *, known, fail_once, now, ident):
    initial = {
        "status": "running", "trace": [], "messages": [], "operator": [], "ticket": None,
        "retry": None, "waiting": None, "matched": False, "known": known, "fail_once": fail_once,
        "incoming": event, "timed_out": False,
    }
    advance(canvas, initial, validate_pilot(canvas), now, ident)
    return initial


def advance(canvas, state, cursor, now, ident):
    nodes = {b.id: b for b in canvas.blocks}
    state["status"] = "running"
    for _ in range(len(nodes)):
        node = nodes[cursor]
        kind, value = node.kind, node.value
        event = state["incoming"]
        ticket = state["ticket"]
        port, result = "next", ""
        if kind == "trigger":
            result = event["type"]
        elif kind == "lookup":
            state["matched"] = state["known"]
            result = "Студия Демо" if state["matched"] else "Не найдена"
        elif kind == "condition":
            port = "true_target" if state["matched"] else "false_target"
            result = PORTS[kind][port]
        elif kind == "event_type":
            port = "true_target" if event["type"] == value else "false_target"
            result = PORTS[kind][port]
        elif kind == "create":
            if state["fail_once"]:
                state["fail_once"] = False
                state["retry"] = {"node": cursor, "event": event}
                port, result = "false_target", "Пилот CRM: временный отказ"
            else:
                if ticket is None:
                    state["ticket"] = {
                        "id": f"PILOT-{ident}", "queue": value,
                        "organization": "Студия Демо" if state["matched"] else "",
                        "subject": event["text"], "attachment": "", "notes": [],
                    }
                result = state["ticket"]["id"]
        elif kind in {"attach", "update", "send_file"}:
            if ticket is None:
                state["status"] = "blocked"
                state["trace"].append({"node": cursor, "result": "Сначала создайте заявку"})
                return
            if kind == "attach":
                ticket["attachment"] = event["filename"] or ticket["attachment"]
                result = ticket["attachment"] or "Во входящем событии нет файла"
            elif kind == "update":
                ticket["notes"].append({"type": event["type"], "text": event["text"]})
                ticket["attachment"] = event["filename"] or ticket["attachment"]
                result = "Та же заявка дополнена"
            else:
                if ticket["attachment"]:
                    state["messages"].append({"text": "Вложение заявки", "file": True})
                    result = "Файл доступен в веб-чате"
                else:
                    result = "В заявке нет файла"
        elif kind in {"reply", "notify"}:
            message = value.replace("{{ticket}}", ticket["id"] if ticket else "—")
            if kind == "reply":
                state["messages"].append({"text": message, "file": False})
            else:
                state["operator"].append(message)
            result = message
        elif kind == "wait":
            if state["retry"]:
                state["status"] = "failed"
                return
            state["status"] = "waiting"
            state["waiting"] = {
                "answer": node.links["next"], "timeout": node.links["false_target"],
                "until": (now + timedelta(minutes=int(value))).isoformat(),
            }
            state["trace"].append({"node": cursor, "result": "Ожидает ответа"})
            return
        elif kind == "sheets":
            if ticket is None:
                state["status"] = "blocked"
                state["trace"].append({"node": cursor, "result": "Сначала создайте заявку"})
                return
            state["export_node"] = cursor
            state["status"] = "export_ready"
            state["trace"].append({"node": cursor, "result": "Ожидает подтверждения выгрузки"})
            return
        elif kind == "end":
            state["status"] = "failed" if state["retry"] else "timed_out" if state["timed_out"] else "completed"
            state["trace"].append({"node": cursor, "result": value})
            return
        state["trace"].append({"node": cursor, "result": result})
        cursor = node.links[port]


def resume(canvas, state, action, event, *, now, ident):
    if action == "retry" and state["status"] == "failed" and state["retry"]:
        checkpoint = state["retry"]
        state["retry"] = None
        state["incoming"] = checkpoint["event"]
        advance(canvas, state, checkpoint["node"], now, ident)
        return True
    if state["status"] != "waiting":
        return False
    waiting = state["waiting"]
    if now >= datetime.fromisoformat(waiting["until"]):
        state["waiting"] = None
        state["timed_out"] = True
        advance(canvas, state, waiting["timeout"], now, ident)
        return True
    if action == "answer" and event is not None:
        state["incoming"] = event
        state["waiting"] = None
        advance(canvas, state, waiting["answer"], now, ident)
        return True
    return False


def finish_export(canvas, state, *, address, error, now, ident):
    cursor = state.pop("export_node")
    node = next(b for b in canvas.blocks if b.id == cursor and b.kind == "sheets")
    port = "next" if address else "false_target"
    state["trace"].append({"node": cursor, "result": address or error})
    advance(canvas, state, node.links[port], now, ident)
    if not address:
        state["export_node"] = cursor
        state["status"] = "export_failed"
    else:
        state["export_address"] = address
