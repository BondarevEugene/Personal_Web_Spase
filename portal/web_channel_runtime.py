"""Standalone Python web channel. The exported app listens on loopback only."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import time
from contextlib import closing
from hashlib import sha256
from hmac import compare_digest
from html import escape
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from secrets import token_hex
from urllib.parse import parse_qs
from wsgiref.simple_server import make_server

COOKIE = "omni_web_chat"
TTL = 86400
MAX_SESSIONS = 200
STEPS = 50
VARIABLE = re.compile(r"\{\{([A-Za-z][A-Za-z0-9_-]{0,39})\}\}")
SID = re.compile(r"[0-9a-f]{48}")
STYLE = """
:root{color-scheme:dark;font:16px/1.5 system-ui;background:#111317;color:#edf0f7}
body{padding:1rem;margin:auto;max-width:42rem}h1{font-size:clamp(1.3rem,5vw,2rem);overflow-wrap:anywhere}
section{border:1px solid #3b4152;border-radius:1rem;background:#1b1f28;padding:.9rem}
ol{list-style:none;margin:0;padding:0}li{white-space:pre-wrap;overflow-wrap:anywhere;padding:.55rem .75rem;
background:#293142;border-radius:.7rem;margin:.4rem 12% .4rem 0}li.you{margin:.4rem 0 .4rem 12%;background:#333963}
form{display:flex;gap:.5rem;flex-wrap:wrap;margin-top:.8rem}
input,button{font:inherit;border-radius:.6rem;min-height:44px;padding:.5rem;border:1px solid #65718a;box-sizing:border-box}
input{flex:1 1 10rem;min-width:0;background:#11151b;color:inherit}button{background:#b8c5ff;color:#171e36;
font-weight:700;cursor:pointer;max-width:100%;overflow-wrap:anywhere}p{color:#c1cae0}
"""


def connect(path):
    return sqlite3.connect(path, timeout=5)


def render(value, variables, limit):
    return VARIABLE.sub(lambda m: variables.get(m[1], ""), value)[:limit]


def advance(nodes, state, current):
    values, messages = state["values"], state["messages"]
    state["pending"] = None
    state["terminal"] = None
    while current:
        if state["steps"] >= STEPS:
            state["status"] = "Достигнут лимит в 50 блоков."
            return
        state["steps"] += 1
        node = nodes[current]
        kind = node["kind"]
        if kind == "set_variable":
            values[node["variable"]] = render(node["value"], values, 300)
        elif kind == "condition":
            actual = values.get(node["variable"], "")
            expected = render(node["value"], values, 300)
            matched = {
                "equals": actual == expected, "not_equals": actual != expected,
                "contains": expected in actual, "not_empty": bool(actual.strip()),
            }[node["operator"]]
            current = node["true_target"] if matched else node["false_target"]
            continue
        else:
            text = render(node["text"], values, 2000)
            if text:
                messages.append(["bot", text])
            if kind in {"photo", "document"}:
                messages.append(["bot", "Медиа не подключено в локальном веб-чате."])
            if kind in {"input", "choice"}:
                state["pending"] = current
                state["status"] = "Введите ответ." if kind == "input" else "Выберите ответ."
                return
        if kind == "end":
            state["terminal"] = current
        current = node["next"]
    state["status"] = "Диалог завершён."


def fresh(graph, nodes):
    state = {"values": {}, "messages": [], "pending": None, "steps": 0, "status": ""}
    advance(nodes, state, graph["start"])
    return state


def action(graph, nodes, state, fields):
    selected = fields.get("action", "")
    if selected == "reset":
        return fresh(graph, nodes)
    node = nodes.get(state["pending"])
    if not node:
        raise ValueError
    if node["kind"] == "input" and selected == "answer":
        value = fields.get("answer", "")
        if not value.strip() or len(value) > 300:
            raise ValueError
        target = node["next"]
        state["values"][node["variable"]] = value
    elif node["kind"] == "choice" and selected in tuple(str(i) for i in range(len(node["options"]))):
        selected_option = node["options"][int(selected)]
        value, target = selected_option["label"], selected_option["target"]
    else:
        raise ValueError
    state["messages"].append(["you", value])
    advance(nodes, state, target)
    return state


def page(graph, nodes, state, version, csrf, error=""):
    title = escape(graph["name"])
    transcript = "".join(f'<li class="{role}">{escape(text)}</li>' for role, text in state["messages"])
    hidden = f'<input type="hidden" name="csrf" value="{csrf}"><input type="hidden" name="version" value="{version}">'
    controls = ""
    node = nodes.get(state["pending"])
    if node:
        if node["kind"] == "input":
            controls = ('<input name="answer" aria-label="Ваш ответ" maxlength="300" required autocomplete="off">'
                        '<button name="action" value="answer">Ответить</button>')
        else:
            controls = "".join(
                f'<button name="action" value="{i}">{escape(item["label"])}</button>'
                for i, item in enumerate(node["options"])
            )
        controls = '<form method="post" action="/">' + hidden + controls + '</form>'
    error = f'<p role="alert">{escape(error)}</p>' if error else ""
    return (
        '<!doctype html><html lang="ru"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<title>{title}</title><style>{STYLE}</style></head><body><main>'
        f'<p>OmniFactory · Локальный веб-чат</p><h1>{title}</h1>'
        '<p>Только вымышленные данные. Ответы сохраняются на этом компьютере на срок до 24 часов '
        'с момента последнего ответа. Просроченные записи удаляются при следующем обращении.</p>'
        f'<section aria-label="Диалог"><ol aria-label="Сообщения">{transcript}</ol>'
        f'<p role="status">{escape(state["status"])}</p>{error}{controls}'
        f'<form method="post" action="/">{hidden}<button name="action" value="reset">'
        'Начать заново</button></form></section></main></body></html>'
    )


def create_app(contract_path, db_path):
    contract = json.loads(Path(contract_path).read_text(encoding="utf-8"))
    graph = contract["scenario"]
    nodes = {node["id"]: node for node in graph["nodes"]}
    scope = contract["revision"]
    cookie_name = f"{COOKIE}_{scope[:12]}"
    with closing(connect(db_path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS sessions (
            scope TEXT NOT NULL, sid TEXT NOT NULL, expires INTEGER NOT NULL,
            version INTEGER NOT NULL, state TEXT NOT NULL, PRIMARY KEY (scope, sid))""")

    def application(env, start):
        headers = [
            ("Content-Type", "text/html; charset=utf-8"), ("Cache-Control", "no-store"),
            ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
            ("Content-Security-Policy", ("default-src 'none'; style-src 'unsafe-inline'; "
             "form-action 'self'; base-uri 'none'; frame-ancestors 'none'")),
        ]

        def respond(status, message="", extra=()):
            data = message.encode("utf-8")
            start(status, [*headers, *extra, ("Content-Length", str(len(data)))])
            return [data]

        if env["PATH_INFO"] != "/":
            return respond("404 Not Found", "Страница не найдена.")
        host = env.get("HTTP_HOST", "")
        if not re.fullmatch(r"(?:127\.0\.0\.1|localhost)(?::[0-9]{1,5})?", host):
            return respond("403 Forbidden", "Доступен только локальный веб-чат.")
        method = env.get("REQUEST_METHOD")
        if method not in {"GET", "POST"}:
            return respond("405 Method Not Allowed", extra=(("Allow", "GET, POST"),))
        cookies = SimpleCookie()
        try:
            cookies.load(env.get("HTTP_COOKIE", ""))
        except CookieError:
            pass
        sid = cookies[cookie_name].value if cookie_name in cookies else ""
        if not SID.fullmatch(sid):
            sid = ""
        now = int(time.time())
        with closing(connect(db_path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM sessions WHERE expires <= ?", (now,))
            found = db.execute("SELECT version, state FROM sessions WHERE scope=? AND sid=?", (scope, sid)).fetchone()
            extra = []
            if not found:
                if method == "POST":
                    return respond("403 Forbidden", "Откройте чат заново.")
                if db.execute("SELECT count(*) FROM sessions").fetchone()[0] >= MAX_SESSIONS:
                    return respond("503 Service Unavailable", "Лимит локальных сессий.")
                sid = token_hex(24)
                found = (0, json.dumps(fresh(graph, nodes), ensure_ascii=False))
                db.execute("INSERT INTO sessions VALUES (?, ?, ?, ?, ?)", (scope, sid, now + TTL, *found))
                extra.append(("Set-Cookie", f"{cookie_name}={sid}; Path=/; HttpOnly; SameSite=Strict; Max-Age={TTL}"))
            version, raw = found
            state = json.loads(raw)
            csrf = sha256(("omni-web-post:" + sid).encode()).hexdigest()
            if method == "GET":
                return respond("200 OK", page(graph, nodes, state, version, csrf), extra)
            try:
                size = int(env.get("CONTENT_LENGTH") or "0")
                if not 1 <= size <= 8192 or env.get("CONTENT_TYPE", "").split(";")[0] != (
                    "application/x-www-form-urlencoded"
                ):
                    raise ValueError
                items = parse_qs(env["wsgi.input"].read(size).decode("utf-8"), max_num_fields=5,
                                 keep_blank_values=True, errors="strict")
                if any(len(values) != 1 for values in items.values()):
                    raise ValueError
                fields = {name: values[0] for name, values in items.items()}
            except ValueError:
                return respond("400 Bad Request", "Некорректный ответ.")
            if not compare_digest(fields.get("csrf", "").encode(), csrf.encode()):
                return respond("403 Forbidden", "Откройте чат заново.")
            if fields.get("version") != str(version):
                return respond("409 Conflict", page(graph, nodes, state, version, csrf, "Диалог уже обновился."))
            try:
                state = action(graph, nodes, state, fields)
            except ValueError:
                return respond("422 Unprocessable Entity",
                               page(graph, nodes, state, version, csrf, "Выберите кнопку или введите 1–300 символов."))
            db.execute("UPDATE sessions SET version=?, state=?, expires=? WHERE scope=? AND sid=?",
                       (version + 1, json.dumps(state, ensure_ascii=False), now + TTL, scope, sid))
            return respond("303 See Other", extra=(
                ("Location", "/"),
                ("Set-Cookie", f"{cookie_name}={sid}; Path=/; HttpOnly; SameSite=Strict; Max-Age={TTL}"),
            ))

    return application


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="OmniFactory: локальный веб-чат")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--database", type=Path, default=Path(__file__).with_name("chat.sqlite3"))
    args = parser.parse_args()
    with make_server("127.0.0.1", args.port, create_app(Path(__file__).with_name("scenario.json"), args.database)) as http:
        print(f"http://127.0.0.1:{http.server_port}", flush=True)
        try:
            http.serve_forever()
        except KeyboardInterrupt:
            pass
