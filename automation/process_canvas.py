"""Typed first process template; all connector results are synthetic."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from automation.engine import IDENT, WorkflowDefinition, execute

MARKER = "process-canvas-v1"
CATALOG = {
    "trigger": ("Событие", "Вход", "channel", {"telegram": "Telegram", "web": "Веб-форма"}),
    "lookup": ("Найти организацию", "CRM", "field", {"sender": "ID отправителя", "email": "Эл. почта"}),
    "condition": ("Клиент найден?", "Правило", "variable", {"organization": "Организация"}),
    "create": ("Создать обращение", "CRM", "queue", {"support": "Поддержка", "sales": "Продажи"}),
    "reply": ("Ответить клиенту", "Сообщение", "message", {}),
    "notify": ("Уведомить оператора", "Сообщение", "message", {}),
    "event_type": ("Тип события?", "Правило", "event", {
        "message": "Сообщение", "document": "Документ", "button": "Кнопка",
    }),
    "attach": ("Прикрепить файл", "CRM · Пилот", "source", {"incoming": "Из входящего события"}),
    "wait": ("Дождаться ответа", "Диалог · Пилот", "minutes", {
        "1": "1 минута", "15": "15 минут", "60": "1 час",
    }),
    "update": ("Дополнить заявку", "CRM · Пилот", "source", {"incoming": "Из входящего события"}),
    "send_file": ("Отправить файл", "Диалог · Пилот", "source", {"attachment": "Вложение заявки"}),
    "sheets": ("Записать в Google Sheets", "Интеграция · Пилот", "record", {"test_ticket": "Карточка тестовой заявки"}),
    "menu_file": ("Файл по кнопке", "Рабочий Telegram", "label", {}),
    "menu_route": ("Завтрак или ужин?", "Развилка · Food_Porn", "selector", {"meal": "Выбор клиента"}),
    "operation": ("Действие бота", "Родной обработчик", "handler", {
        "mood": "Тематика", "appearance": "Оформление", "dishes": "Выбор блюд",
        "cuisine": "Кухня мира", "cover": "Фото обложки", "spread": "Фото разворота", "review": "Проверка заказа",
        "home_menu": "Создать меню", "home_examples": "Посмотреть примеры",
        "home_gift": "Создать подарок", "home_book": "Книга про ребёнка",
    }),
    "end": ("Завершить", "Контроль", "label", {}),
}
PORTS = {
    "trigger": {"next": "Получено"}, "lookup": {"next": "Далее"},
    "condition": {"true_target": "Да", "false_target": "Нет"},
    "create": {"next": "Создано", "false_target": "Ошибка"},
    "event_type": {"true_target": "Совпало", "false_target": "Другое"},
    "attach": {"next": "Далее"}, "wait": {"next": "Ответ", "false_target": "Истёк срок"},
    "update": {"next": "Далее"}, "send_file": {"next": "Далее"},
    "sheets": {"next": "Записано", "false_target": "Ошибка"},
    "menu_file": {"next": "Далее"},
    "menu_route": {"true_target": "Завтрак", "false_target": "Ужин"},
    "operation": {"next": "Далее"},
    "reply": {"next": "Далее"}, "notify": {"next": "Далее"}, "end": {},
}
DEFAULTS = {
    "operation": "mood",
    "trigger": "telegram", "lookup": "sender", "condition": "organization", "create": "support",
    "reply": "Заявка {{ticket}} принята.", "notify": "Не удалось создать обращение.",
    "event_type": "document", "attach": "incoming", "wait": "15",
    "update": "incoming", "send_file": "attachment", "sheets": "test_ticket", "end": "Процесс завершён",
}
FIXTURES = {
    "known": ("Известный клиент", {"organization": "Студия Демо", "fail_crm": False}),
    "guest": ("Клиент не найден", {"organization": "", "fail_crm": False}),
    "failure": ("Ошибка создания в CRM", {"organization": "Студия Демо", "fail_crm": True}),
}


class Block(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=IDENT.pattern, max_length=40)
    kind: Literal["trigger", "lookup", "condition", "create", "reply", "notify", "end",
                  "event_type", "attach", "wait", "update", "send_file", "sheets", "operation", "menu_route", "menu_file"]
    value: str = Field(min_length=1, max_length=240)
    x: int = Field(ge=0, le=3500)
    y: int = Field(ge=0, le=2100)
    links: dict[str, str] = Field(default_factory=dict, max_length=2)

    @model_validator(mode="after")
    def shape(self):
        options = CATALOG[self.kind][3]
        if options and self.value not in options or not self.value.strip():
            raise ValueError("Некорректное значение настройки")
        if set(self.links) - set(PORTS[self.kind]):
            raise ValueError("Недоступный выход блока")
        return self


class Canvas(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=2, max_length=100)
    blocks: list[Block] = Field(min_length=1, max_length=25)

    @model_validator(mode="after")
    def shape(self):
        ids = {block.id for block in self.blocks}
        if len(ids) != len(self.blocks) or sum(b.kind == "trigger" for b in self.blocks) != 1:
            raise ValueError("Нужны уникальные блоки и ровно одно входное событие")
        trigger = next(b.id for b in self.blocks if b.kind == "trigger")
        if any(dest not in ids or dest == block.id or dest == trigger
               for block in self.blocks for dest in block.links.values()):
            raise ValueError("Стрелка ведёт к неизвестному блоку, к самому себе или к входному событию")
        return self


def template():
    blocks = [
        ("event", "trigger", "telegram", 24, 126, {"next": "lookup"}),
        ("lookup", "lookup", "sender", 234, 126, {"next": "known"}),
        ("known", "condition", "organization", 444, 126, {"true_target": "create", "false_target": "contact"}),
        ("create", "create", "support", 654, 34, {"next": "confirm", "false_target": "alert"}),
        ("contact", "reply", "Укажите телефон или электронную почту.", 654, 240, {"next": "done"}),
        ("confirm", "reply", "Заявка {{ticket}} принята.", 864, 24, {"next": "done"}),
        ("alert", "notify", "CRM не создала обращение. Нужна проверка оператора.", 864, 135, {"next": "done"}),
        ("done", "end", "Готово", 1074, 126, {}),
    ]
    return Canvas(name="Заявка в студию", blocks=[
        Block(id=i, kind=kind, value=v, x=x, y=y, links=links) for i, kind, v, x, y, links in blocks
    ])


def to_workflow(canvas: Canvas) -> WorkflowDefinition:
    if any(block.kind == "menu_route" for block in canvas.blocks):
        raise ValueError("Развилка по типу меню доступна только в сценарии Food_Porn")
    start = next(b.id for b in canvas.blocks if b.kind == "trigger")
    return WorkflowDefinition.model_validate({
        "name": canvas.name, "start": start, "nodes": [
            {"kind": "canvas_block", "id": b.id, **b.links, "config": {
                "canvas": MARKER, "block": b.kind, "value": b.value, "x": b.x, "y": b.y,
            }} for b in canvas.blocks
        ],
    })


def from_workflow(workflow: WorkflowDefinition) -> Canvas:
    if not all(n.kind == "canvas_block" and n.config.get("canvas") == MARKER for n in workflow.nodes):
        raise ValueError("Это не сохранённое полотно")
    return Canvas(name=workflow.name, blocks=[
        Block(id=n.id, kind=n.config["block"], value=n.config["value"], x=n.config["x"], y=n.config["y"],
              links={port: target for port in ("next", "true_target", "false_target")
                     if (target := getattr(n, port)) is not None})
        for n in workflow.nodes
    ])


def run_canvas(canvas: Canvas, fixture: str):
    return execute(to_workflow(canvas), FIXTURES[fixture][1]).public()


def step(node, variables):
    """Pure adapter for the shared interpreter. Only whitelisted settings are interpreted."""
    block = node.config["block"]
    value = node.config["value"]
    if block not in CATALOG:
        raise ValueError("Неизвестный блок полотна")
    options = CATALOG[block][3]
    if options and value not in options:
        raise ValueError("Некорректная настройка блока")
    routes = PORTS[block]
    if any(not getattr(node, port) for port in routes):
        raise ValueError("Соедините все выходы блока")
    port, inputs, outputs, outcome = "next", {}, {}, "simulated"
    if block == "trigger":
        variables["channel"] = value
        outputs = {"Канал": CATALOG[block][3][value], "Событие": "Новая заявка · Демо"}
    elif block == "lookup":
        inputs = {"Поиск по": CATALOG[block][3][value]}
        # Web submissions have no Telegram sender ID; select email to match them.
        compatible = value == "email" or variables.get("channel") == "telegram"
        organization = variables.get("organization", "") if compatible else ""
        variables["match"] = bool(organization)
        outputs = {"Организация": str(organization)[:120] or "Не найдена"}
    elif block == "condition":
        matched = bool(variables.get("match"))
        port = "true_target" if matched else "false_target"
        inputs = {"Организация найдена": matched}
        outputs = {"Ветка": routes[port]}
    elif block == "create":
        inputs = {"Очередь": CATALOG[block][3][value]}
        if variables.get("fail_crm"):
            port = "false_target"
            outputs = {"Результат": "Тестовый отказ CRM"}
            outcome = "simulated_error"
        else:
            variables["ticket"] = "DEMO-001"
            outputs = {"Номер": variables["ticket"]}
    elif block in {"reply", "notify"}:
        text = value.replace("{{ticket}}", str(variables.get("ticket", "—"))[:80])
        inputs = {"Кому": "Клиент" if block == "reply" else "Оператор"}
        outputs = {"Текст": text, "Доставка": "Не отправлено"}
    elif block == "event_type":
        port = "false_target"
        outputs = {"Ветка": routes[port], "Режим": "Для файлов запустите закрытый пилот"}
    elif block in {"operation", "menu_file"}:
        outputs = {"Шаг": CATALOG[block][3].get(value, value), "Режим": "Проверка без выполнения обработчика"}
    elif block in {"attach", "wait", "update", "send_file", "sheets"}:
        outputs = {"Режим": "Поддерживается в закрытом пилоте"}
    else:
        return None, {"outcome": "completed", "input": {}, "output": {"Итог": value}}
    return getattr(node, port), {
        "port": port, "outcome": outcome, "input": inputs, "output": outputs,
    }
