"use strict";
(() => {
    const script = JSON.parse(document.getElementById("scenario").textContent);
    const nodes = new Map(script.nodes.map(node => [node.id, node]));
    const messages = document.getElementById("messages");
    const actions = document.getElementById("actions");
    const status = document.getElementById("status");
    let values, count;
    const nonblank = value => /[^\u0009-\u000d\u001c-\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]/u.test(value);
    const render = value => value.replace(/\{\{([A-Za-z][A-Za-z0-9_-]{0,39})\}\}/g,
        (_, key) => values.get(key) ?? "");
    const say = (text, reply = false) => {
        if (!text) return;
        const item = document.createElement("li");
        item.textContent = text;
        if (reply) item.className = "reply";
        messages.append(item);
    };
    const button = (label, type = "button") => {
        const control = document.createElement("button");
        control.type = type;
        control.textContent = label;
        return control;
    };
    function advance(current, focus = false) {
        actions.replaceChildren();
        status.textContent = "";
        while (current) {
            if (count >= 50) {
                status.textContent = "Достигнут лимит в 50 блоков. Начните заново.";
                return;
            }
            count++;
            const node = nodes.get(current);
            if (node.kind === "condition") {
                const actual = values.get(node.variable) ?? "";
                const expected = render(node.value);
                const matched = {
                    equals: () => actual === expected,
                    not_equals: () => actual !== expected,
                    contains: () => actual.includes(expected),
                    not_empty: () => nonblank(actual),
                }[node.operator]();
                current = matched ? node.true_target : node.false_target;
                continue;
            }
            if (node.kind === "set_variable") {
                values.set(node.variable, render(node.value));
                current = node.next;
                continue;
            }
            say(render(node.text));
            if (node.kind === "photo") say("Фото не загружается в офлайн-демо.");
            if (node.kind === "document") say("Документ не загружается в офлайн-демо.");
            if (node.kind === "choice") {
                for (const choice of node.options) {
                    const control = button(choice.label);
                    control.addEventListener("click", () => {
                        say(choice.label, true);
                        advance(choice.target, true);
                    });
                    actions.append(control);
                }
                status.textContent = "Выберите ответ.";
                if (focus) actions.firstElementChild?.focus();
                return;
            }
            if (node.kind === "input") {
                const answer = document.createElement("div");
                answer.className = "answer";
                const field = document.createElement("input");
                field.type = "text";
                field.setAttribute("aria-label", "Ваш ответ");
                field.autocomplete = "off";
                field.enterKeyHint = "send";
                const send = button("Ответить");
                const accept = () => {
                    const value = field.value;
                    if (!nonblank(value) || Array.from(value).length > 300) {
                        status.textContent = "Введите от 1 до 300 символов, не только пробелы.";
                        field.focus();
                        return;
                    }
                    values.set(node.variable, value);
                    say(value, true);
                    advance(node.next, true);
                };
                send.addEventListener("click", accept);
                field.addEventListener("keydown", event => {
                    if (event.key === "Enter" && !event.isComposing) {
                        event.preventDefault();
                        accept();
                    }
                });
                answer.append(field, send);
                actions.append(answer);
                status.textContent = "Введите ответ.";
                if (focus) field.focus();
                return;
            }
            current = node.next;
        }
        status.textContent = "Диалог завершён.";
    }
    function reset() {
        messages.replaceChildren();
        values = new Map();
        count = 0;
        advance(script.start);
    }
    document.getElementById("restart").addEventListener("click", reset);
    reset();
})();
