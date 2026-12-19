"""Versioned graph bindings for our bots; monitoring never grants a write capability."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from itertools import pairwise

from sqlalchemy import ForeignKey, Integer, String, Text, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Mapped, mapped_column

from automation.process_canvas import Block, Canvas
from portal.db import Base

logger = logging.getLogger(__name__)
DEFAULT_REPLY = "Заявка №{{ticket}} принята. {{promise}}"


@dataclass(frozen=True)
class ScenarioBinding:
    key: str
    bot: str
    username: str
    title: str
    adapter: str


SUPPORT_CONFIRMATION = ScenarioBinding(
    "web-factory-confirmation", "web_factory", "Web_FactoryBot",
    "Подтверждение приёма заявки", "support.receipt.v1",
)
# The write-side registry is deployed with a trusted adapter. It is never inferred from
# a username, a Bot Fleet heartbeat, a project name or an external registry response.
FOOD_MENU = ScenarioBinding(
    "food-porn-menu-steps", "food_porn", "MenuDishesForLove_bot",
    "Создание меню · шаги", "food.menu-steps.v1",
)
FOOD_STOREFRONT = ScenarioBinding(
    "food-porn-storefront", "food_porn", "MenuDishesForLove_bot",
    "Главное меню · кнопки", "food.storefront.v1",
)
STOREFRONT_LABELS = {
    "home_menu": "Создать меню", "home_examples": "Посмотреть примеры",
    "home_gift": "Создать подарок", "home_book": "Книга про ребёнка",
}
STOREFRONT_DEFAULT = tuple(STOREFRONT_LABELS)
BINDINGS = {entry.key: entry for entry in (SUPPORT_CONFIRMATION, FOOD_MENU, FOOD_STOREFRONT)}
FOOD_ORDERS = (("mood", "appearance", "dishes"), ("appearance", "mood", "dishes"))
PHOTO_CHAINS = (("cover", "spread", "review"), ("spread", "cover", "review"))
FOOD_INTAKE_ORDERS = tuple(prefix + photos for prefix in FOOD_ORDERS for photos in PHOTO_CHAINS)
FOOD_BRANCH_ORDERS = FOOD_INTAKE_ORDERS + tuple(
    steps[:2] + ("cuisine",) + steps[3:] for steps in FOOD_INTAKE_ORDERS
)
MEAL_ROUTES = {"breakfast": ("b", "true_target", "Завтрак"), "dinner": ("d", "false_target", "Ужин")}
STEP_LABELS = {
    "event": "Клиент выбрал тип меню", "mood": "Выбрать тематику",
    "appearance": "Выбрать оформление", "dishes": "Открыть выбор блюд",
    "cuisine": "Предложить кухню мира", "cover": "Принять фото обложки",
    "spread": "Принять фото разворота", "review": "Открыть проверку заказа", "done": "Продолжить заказ",
}


class ManagedBotGraph(Base):
    __tablename__ = "portal_managed_bot_graphs"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    draft_json: Mapped[str] = mapped_column(Text, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    active: Mapped[int] = mapped_column(Integer, nullable=False)
    latest: Mapped[int] = mapped_column(Integer, nullable=False)
    actor: Mapped[str] = mapped_column(String(36), nullable=False)


class ManagedBotGraphRelease(Base):
    __tablename__ = "portal_managed_bot_graph_releases"
    key: Mapped[str] = mapped_column(ForeignKey("portal_managed_bot_graphs.key"), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    canvas_json: Mapped[str] = mapped_column(Text, nullable=False)
    actor: Mapped[str] = mapped_column(String(36), nullable=False)


def source_canvas(binding: ScenarioBinding, *, legacy_food: bool = False) -> Canvas:
    if binding == FOOD_STOREFRONT:
        sequence = ("event", *STOREFRONT_DEFAULT, "done")
        return Canvas(name=binding.title, blocks=[
            Block(
                id=key, kind={"event": "trigger", "done": "end"}.get(key, "operation"),
                value={"event": "telegram", "done": "Заказы, цены и помощь"}.get(key, key),
                x=22 + i * 224, y=110, links={"next": sequence[i + 1]} if key != "done" else {},
            )
            for i, key in enumerate(sequence)
        ])
    if binding.adapter == FOOD_MENU.adapter:
        chain = ("event", *(FOOD_ORDERS[0] if legacy_food else FOOD_INTAKE_ORDERS[0]), "done")
        return Canvas(name=binding.title, blocks=[
            Block(
                id=key, kind={"event": "trigger", "done": "end"}.get(key, "operation"),
                value={"event": "telegram", "done": "Дальше: заказ в Food_Porn"}.get(key, key),
                x=22 + i * 224, y=110, links={"next": chain[i + 1]} if key != "done" else {},
            )
            for i, key in enumerate(chain)
        ])
    return Canvas(name=binding.title, blocks=[
        Block(id="event", kind="trigger", value="telegram", x=24, y=110, links={"next": "reply"}),
        Block(id="reply", kind="reply", value=DEFAULT_REPLY, x=255, y=110, links={"next": "done"}),
        Block(id="done", kind="end", value="Вернуться в меню поддержки", x=505, y=110, links={}),
    ])


def compile_reply(binding: ScenarioBinding, canvas: Canvas) -> str:
    if binding.adapter != "support.receipt.v1":
        raise ValueError("Адаптер не поддерживает этот сценарий.")
    expected = {n.id: n for n in source_canvas(binding).blocks}
    actual = {n.id: n for n in canvas.blocks}
    if set(actual) != set(expected) or any(
        n.kind != expected[k].kind or n.links != expected[k].links
        or (k != "reply" and n.value != expected[k].value)
        for k, n in actual.items()
    ):
        raise ValueError("Этот адаптер разрешает менять текст, но не порядок обязательных шагов.")
    text = actual["reply"].value.strip()
    if (any(text.count(tag) != 1 for tag in ("{{ticket}}", "{{promise}}"))
            or re.search(r"[{}\x00-\x08\x0b-\x1f\x7f]", text.replace("{{ticket}}", "").replace("{{promise}}", ""))):
        raise ValueError("Оставьте {{ticket}} и {{promise}} по одному разу; используйте обычный текст.")
    return text


def render_reply(template: str, number: str, promise: str) -> str:
    return template.replace("{{ticket}}", number).replace("{{promise}}", promise)


def compile_food_steps(canvas: Canvas) -> tuple[str, ...]:
    legacy = len(canvas.blocks) == 5
    expected = {n.id: n for n in source_canvas(FOOD_MENU, legacy_food=legacy).blocks}
    actual = {n.id: n for n in canvas.blocks}
    if set(actual) == set(expected) and all(
        actual[key].kind == node.kind and actual[key].value == node.value for key, node in expected.items()
    ):
        for ordered in (FOOD_ORDERS if legacy else FOOD_INTAKE_ORDERS):
            chain = ("event", *ordered, "done")
            if not actual["done"].links and all(
                actual[src].links == {"next": dst} for src, dst in pairwise(chain)
            ):
                return ordered
    raise ValueError("Соедините тематику и оформление, затем блюда, два фото и проверку заказа. Шаги нельзя пропускать.")


def is_meal_graph(canvas: Canvas) -> bool:
    return any(block.kind == "menu_route" for block in canvas.blocks)


def compile_food_routes(canvas: Canvas) -> dict[str, tuple[str, ...]]:
    if not is_meal_graph(canvas):
        steps = compile_food_steps(canvas)
        return {meal: steps for meal in MEAL_ROUTES}

    nodes = {block.id: block for block in canvas.blocks}
    error = ValueError(
        "В каждой ветке оставьте блюда, оба фото и проверку заказа. "
        "Тематику, оформление и приветствие можно добавить или убрать."
    )
    if len(canvas.blocks) != len(nodes) or not {"event", "meal", "done"} <= nodes.keys():
        raise error
    for key, kind, value in (
        ("event", "trigger", "telegram"), ("meal", "menu_route", "meal"),
        ("done", "end", "Дальше: заказ в Food_Porn"),
    ):
        if (nodes[key].kind, nodes[key].value) != (kind, value):
            raise error
    if (nodes["event"].links != {"next": "meal"} or nodes["done"].links
            or set(nodes["meal"].links) != {"true_target", "false_target"}):
        raise error
    routes = {}
    visited = {"event", "meal", "done"}
    for meal, (prefix, port, _) in MEAL_ROUTES.items():
        key = nodes["meal"].links[port]
        steps = []
        if key == f"{prefix}_intro":
            intro = nodes.get(key)
            if (intro is None or intro.kind not in {"reply", "menu_file"}
                    or set(intro.links) != {"next"} or
                    (intro.kind == "menu_file" and (len(intro.value) > 64 or "\n" in intro.value))
                    or re.search(r"[\x00-\x08\x0b-\x1f\x7f]", intro.value)):
                raise error
            visited.add(key)
            key = intro.links["next"]
        while key != "done":
            node = nodes.get(key)
            if (node is None or key in visited or node.kind != "operation"
                    or set(node.links) != {"next"}
                    or key != f"{prefix}_{'dishes' if node.value == 'cuisine' else node.value}"):
                raise error
            steps.append(node.value)
            visited.add(key)
            key = node.links["next"]
        if (len(steps) < 4 or steps[-4] not in {"dishes", "cuisine"}
                or tuple(steps[-3:]) not in PHOTO_CHAINS
                or len(steps[:-4]) != len(set(steps[:-4]))
                or not set(steps[:-4]) <= {"mood", "appearance"}):
            raise error
        routes[meal] = tuple(steps)
    if visited != nodes.keys():
        raise error
    return routes


def food_intros(canvas: Canvas) -> dict[str, dict[str, str] | None]:
    by_id = {block.id: block for block in canvas.blocks}
    return {
        meal: {"type": "text" if block.kind == "reply" else "file", "value": block.value}
        if (block := by_id.get(f"{prefix}_intro")) is not None else None
        for meal, (prefix, _, _) in MEAL_ROUTES.items()
    }


def needs_flexible_routes(canvas: Canvas) -> bool:
    return any(food_intros(canvas).values()) or any(
        steps not in FOOD_ORDERS + FOOD_BRANCH_ORDERS
        for steps in compile_food_routes(canvas).values()
    )


def intro_label(intro: dict[str, str] | None) -> str:
    if intro and intro["type"] == "text":
        return f'Сообщение: {intro["value"]} → '
    if intro:
        return f'Кнопка «{intro["value"]}»: JPG-пример меню → '
    return ""


def food_branch_canvas(canvas: Canvas) -> Canvas:
    routes = compile_food_routes(canvas)
    if is_meal_graph(canvas):
        return canvas
    branches = [
        Block(id="event", kind="trigger", value="telegram", x=24, y=148, links={"next": "meal"}),
        Block(id="meal", kind="menu_route", value="meal", x=245, y=148, links={}),
    ]
    for index, (meal, (prefix, port, _)) in enumerate(MEAL_ROUTES.items()):
        steps = routes[meal] if len(routes[meal]) == 6 else routes[meal] + PHOTO_CHAINS[0]
        ids = [f"{prefix}_{step}" for step in steps]
        branches[1].links[port] = ids[0]
        for i, (key, step) in enumerate(zip(ids, steps, strict=True)):
            branches.append(Block(
                id=key, kind="operation", value=step, x=466 + i * 220, y=50 + index * 196,
                links={"next": ids[i + 1] if i + 1 < len(ids) else "done"},
            ))
    branches.append(Block(id="done", kind="end", value="Дальше: заказ в Food_Porn", x=1786, y=148))
    return Canvas(name=canvas.name, blocks=branches)


def food_editor_canvas(canvas: Canvas) -> Canvas:
    """Show legacy drafts without changing releases or stored revisions."""
    if is_meal_graph(canvas):
        compile_food_routes(canvas)
        return canvas
    steps = compile_food_steps(canvas)
    if steps in FOOD_INTAKE_ORDERS:
        return canvas
    expanded = source_canvas(FOOD_MENU)
    expanded.name = canvas.name
    nodes = {node.id: node for node in expanded.blocks}
    chain = ("event", *steps, *PHOTO_CHAINS[0], "done")
    for i, key in enumerate(chain):
        nodes[key].x = 22 + i * 224
        nodes[key].links = {"next": chain[i + 1]} if key != "done" else {}
    return expanded


def compile_storefront(canvas: Canvas) -> tuple[str, ...]:
    expected = {block.id: block for block in source_canvas(FOOD_STOREFRONT).blocks}
    blocks = {block.id: block for block in canvas.blocks}
    error = ValueError("Оставьте все четыре кнопки и соедините их в одну цепочку от входа до завершения.")
    if len(canvas.blocks) != len(blocks) or set(blocks) != set(expected) or any(
        (block.kind, block.value) != (expected[key].kind, expected[key].value)
        for key, block in blocks.items()
    ) or blocks["done"].links:
        raise error
    current = blocks["event"]
    result = []
    for _ in STOREFRONT_DEFAULT:
        following = current.links.get("next")
        if set(current.links) != {"next"} or following not in STOREFRONT_LABELS or following in result:
            raise error
        result.append(following)
        current = blocks[following]
    if current.links != {"next": "done"}:
        raise error
    return tuple(result)


def storefront_path(order: tuple[str, ...]) -> str:
    return " → ".join(STOREFRONT_LABELS[key] for key in order)


def validate_binding(binding: ScenarioBinding, canvas: Canvas) -> None:
    if binding.adapter == FOOD_MENU.adapter:
        compile_food_routes(canvas)
    elif binding == FOOD_STOREFRONT:
        compile_storefront(canvas)
    else:
        compile_reply(binding, canvas)


def preview(binding: ScenarioBinding, canvas: Canvas, promise: str) -> dict:
    if binding == FOOD_STOREFRONT:
        order = compile_storefront(canvas)
        path = ("event", *order, "done")
        captions = {**STOREFRONT_LABELS, "event": "Клиент открыл главное меню"}
        return {
            "status": "completed", "external_calls": False, "reply": storefront_path(order),
            "trace": [{"node": a, "target": b, "port": "next", "output": {"Шаг": captions[a]}}
                      for a, b in pairwise(path)] + [{"node": "done", "output": {"Шаг": "Заказы, цены и помощь"}}],
        }
    if binding.adapter == FOOD_MENU.adapter:
        routes = compile_food_routes(canvas)
        if is_meal_graph(canvas):
            traces, summaries = {}, []
            intros = food_intros(canvas)
            for meal, (prefix, port, label) in MEAL_ROUTES.items():
                ordered = routes[meal]
                ids = [f"{prefix}_{'dishes' if step == 'cuisine' else step}" for step in ordered]
                intro = intros[meal]
                first = f"{prefix}_intro" if intro else ids[0]
                traces[meal] = [
                    {"node": "event", "port": "next", "target": "meal", "output": {"Шаг": STEP_LABELS["event"]}},
                    {"node": "meal", "port": port, "target": first, "output": {"Ветка": label}},
                    *([{"node": first, "target": ids[0], "port": "next",
                        "output": {"Шаг": intro_label(intro).removesuffix(" → ")}}] if intro else []),
                    *({"node": src, "port": "next", "target": dst, "output": {"Шаг": STEP_LABELS[step]}}
                      for (src, dst), step in zip(pairwise((*ids, "done")), ordered, strict=True)),
                    {"node": "done", "output": {"Шаг": STEP_LABELS["done"]}},
                ]
                summaries.append(f"{label}: " + intro_label(intro) + " → ".join(STEP_LABELS[step] for step in ordered))
            return {"status": "completed", "external_calls": False, "reply": "\n\n".join(summaries),
                    "trace": traces["breakfast"], "branches": traces}
        path = ("event", *routes["breakfast"], "done")
        steps = [{"node": src, "port": "next", "target": dst, "output": {"Шаг": STEP_LABELS[src]}}
                 for src, dst in pairwise(path)]
        steps.append({"node": "done", "output": {"Шаг": STEP_LABELS["done"]}})
        return {"status": "completed", "external_calls": False,
                "reply": " → ".join(STEP_LABELS[key] for key in path), "trace": steps}
    text = render_reply(compile_reply(binding, canvas), "DEMO-001", promise)
    return {"status": "completed", "external_calls": False, "reply": text, "trace": [
        {"node": "event", "port": "next", "target": "reply", "output": {"Заявка": "DEMO-001"}},
        {"node": "reply", "port": "next", "target": "done", "output": {"Текст": text, "Доставка": "Не отправлено"}},
        {"node": "done", "output": {"Итог": "Возврат в меню поддержки"}},
    ]}


def get_state(db, binding: ScenarioBinding) -> dict:
    row = db.get(ManagedBotGraph, binding.key)
    history = list(db.scalars(select(ManagedBotGraphRelease.version).where(
        ManagedBotGraphRelease.key == binding.key,
    ).order_by(ManagedBotGraphRelease.version.desc()).limit(30))) if row else []
    if row and row.active and row.active not in history:
        history.append(row.active)
    canvas = Canvas.model_validate_json(row.draft_json) if row else source_canvas(binding)
    if binding == FOOD_MENU:
        canvas = food_editor_canvas(canvas)
    state = {
        "canvas": canvas.model_dump(),
        "revision": row.revision if row else 0, "active": row.active if row else 0, "history": history,
    }
    if binding == FOOD_MENU:
        version, routes, intros = active_flexible_food_routes(db)
        state["live_routes"] = {
            label: intro_label(intros[meal]) + " → ".join(STEP_LABELS[step] for step in routes[meal]) if version else "Встроенный сценарий Food_Porn"
            for meal, (_, _, label) in MEAL_ROUTES.items()
        }
    if binding == FOOD_STOREFRONT:
        _, order = active_storefront(db)
        state["live_routes"] = {"Главное меню": storefront_path(order)}
    return state


class ConcurrentEdit(ValueError):
    pass


def save(db, binding: ScenarioBinding, *, actor: str, canvas: Canvas, revision: int) -> dict:
    validate_binding(binding, canvas)
    if revision == 0:
        db.add(ManagedBotGraph(
            key=binding.key, draft_json=canvas.model_dump_json(),
            revision=1, active=0, latest=0, actor=actor,
        ))
    else:
        result = db.execute(update(ManagedBotGraph).where(
            ManagedBotGraph.key == binding.key, ManagedBotGraph.revision == revision,
        ).values(draft_json=canvas.model_dump_json(), revision=revision + 1, actor=actor))
        if result.rowcount != 1:
            raise ConcurrentEdit("Черновик изменился. Обновите страницу.")
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConcurrentEdit("Черновик уже создан. Обновите страницу.") from exc
    return get_state(db, binding)


def switch(db, binding: ScenarioBinding, *, actor: str, revision: int, to_version: int | None) -> dict:
    row = db.get(ManagedBotGraph, binding.key)
    if row is None or row.revision != revision:
        raise ConcurrentEdit("Черновик или рабочая версия изменились. Обновите страницу.")
    if to_version is None:
        canvas = Canvas.model_validate_json(row.draft_json)
        if binding == FOOD_MENU:
            canvas = food_editor_canvas(canvas)
        validate_binding(binding, canvas)
        number = row.latest + 1
        changes = {"active": number, "latest": number}
    else:
        if to_version:
            release = db.get(ManagedBotGraphRelease, (binding.key, to_version))
            if release is None:
                raise ValueError("Нет такой версии этого сценария.")
            validate_binding(binding, Canvas.model_validate_json(release.canvas_json))
        changes = {"active": to_version}
    result = db.execute(update(ManagedBotGraph).where(
        ManagedBotGraph.key == binding.key, ManagedBotGraph.revision == revision,
    ).values(**changes, actor=actor, revision=revision + 1))
    if result.rowcount != 1:
        raise ConcurrentEdit("Рабочая версия изменилась. Обновите страницу.")
    if to_version is None:
        db.add(ManagedBotGraphRelease(
            key=binding.key, version=number, canvas_json=canvas.model_dump_json(), actor=actor,
        ))
    db.commit()
    return get_state(db, binding)


def version_canvas(db, binding: ScenarioBinding, version: int) -> Canvas:
    if version:
        release = db.get(ManagedBotGraphRelease, (binding.key, version))
        if release is None:
            raise LookupError("Нет такой версии этого сценария.")
        canvas = Canvas.model_validate_json(release.canvas_json)
    else:
        canvas = source_canvas(binding)
    validate_binding(binding, canvas)
    return canvas


def runtime_reply(db, binding: ScenarioBinding, number: str, promise: str) -> str:
    # This adapter is pure. The existing authenticated Telegram handler retains
    # routing, rate limits, permissions, idempotency and the single reply path.
    try:
        with db.begin_nested():
            raw = db.scalar(select(ManagedBotGraphRelease.canvas_json).join(
                ManagedBotGraph, (ManagedBotGraph.key == ManagedBotGraphRelease.key)
                & (ManagedBotGraph.active == ManagedBotGraphRelease.version),
            ).where(ManagedBotGraph.key == binding.key))
        if raw:
            return render_reply(compile_reply(binding, Canvas.model_validate_json(raw)), number, promise)
    except (ValueError, SQLAlchemyError) as exc:
        logger.warning("Managed confirmation unavailable (%s); using built-in text", type(exc).__name__)
    return render_reply(DEFAULT_REPLY, number, promise)


def food_release_number(db) -> int:
    return db.scalar(select(ManagedBotGraph.active).where(ManagedBotGraph.key == FOOD_MENU.key)) or 0


def active_flexible_food_routes(db) -> tuple[int, dict[str, tuple[str, ...]], dict[str, dict[str, str] | None]]:
    state = db.get(ManagedBotGraph, FOOD_MENU.key)
    if state and state.active:
        release = db.get(ManagedBotGraphRelease, (FOOD_MENU.key, state.active))
        if release is None:
            raise ValueError("Active version is missing")
        canvas = Canvas.model_validate_json(release.canvas_json)
        return state.active, compile_food_routes(canvas), food_intros(canvas)
    return 0, {meal: FOOD_ORDERS[0] for meal in MEAL_ROUTES}, dict.fromkeys(MEAL_ROUTES)


def active_food_routes(db) -> tuple[int, dict[str, tuple[str, ...]]]:
    version, routes, intros = active_flexible_food_routes(db)
    if any(intros.values()) or any(steps not in FOOD_ORDERS + FOOD_BRANCH_ORDERS for steps in routes.values()):
        return 0, {meal: FOOD_ORDERS[0] for meal in MEAL_ROUTES}
    return version, routes


def active_food_release(db) -> tuple[int, tuple[str, ...]]:
    """Old readers must never mistake one branch for the complete release."""
    version, routes = active_food_routes(db)
    steps = routes["breakfast"]
    if steps == routes["dinner"] and steps in FOOD_ORDERS + FOOD_INTAKE_ORDERS:
        return version, steps
    return 0, FOOD_ORDERS[0]


def active_storefront(db) -> tuple[int, tuple[str, ...]]:
    row = db.get(ManagedBotGraph, FOOD_STOREFRONT.key)
    if row and row.active:
        release = db.get(ManagedBotGraphRelease, (FOOD_STOREFRONT.key, row.active))
        if release is None:
            raise ValueError("Active storefront is missing")
        return row.active, compile_storefront(Canvas.model_validate_json(release.canvas_json))
    return 0, STOREFRONT_DEFAULT
