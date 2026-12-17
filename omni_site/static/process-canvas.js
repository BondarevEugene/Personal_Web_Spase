"use strict";
(() => {
  const $ = (id) => document.getElementById(`pc-${id}`);
  const boot = document.getElementById("process-bootstrap");
  const {canvas: example, catalog, ports, defaults, fixtures} = JSON.parse(boot.dataset.initial);
  const copy = (value) => JSON.parse(JSON.stringify(value));
  const svg = "http://www.w3.org/2000/svg";
  const view = $("board").parentElement;
  let canvas = copy(example), selection = null, arm = null, trace = [], dirty = false, busy = false;
  let saved = null, drafts = [];
  const notice = (message) => { $("status").textContent = message; };
  const el = (tag, text) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const btn = (text, listener) => {
    const button = el("button", text); button.type = "button";
    button.addEventListener("click", listener); return button;
  };
  const option = (text, value) => {
    const node = el("option", text); node.value = value; return node;
  };
  const field = (title, control) => {
    const label = el("label", title); label.append(control); return label;
  };
  const titleOf = (b) => catalog[b.kind][0];
  const find = (id) => canvas.blocks.find((b) => b.id === id);
  const mayLink = (target, source) => target.id !== source.id && target.kind !== "trigger";

  function drawEdges() {
    const layer = $("edges"); layer.replaceChildren();
    for (const block of canvas.blocks) {
      for (const [port, id] of Object.entries(block.links)) {
        const target = find(id);
        if (!target) continue;
        const x = block.x + 168, y = block.y + 39 + (port === "false_target" ? 15 : 0);
        const tx = target.x - 4, ty = target.y + 39;
        const bend = Math.max(42, Math.abs(tx - x) / 2);
        const path = document.createElementNS(svg, "path");
        path.setAttribute("d", `M${x} ${y} C${x+bend} ${y} ${tx-bend} ${ty} ${tx} ${ty}`);
        path.setAttribute("class", trace.some((t) => t.node === block.id && t.port === port && t.target === id)
          ? "pc-wire active" : "pc-wire");
        path.dataset.port = port; path.dataset.from = block.id; layer.append(path);
        if (Object.keys(ports[block.kind]).length > 1) {
          const label = document.createElementNS(svg, "text");
          label.setAttribute("class", "pc-edge-label");
          label.setAttribute("x", String(x + 7)); label.setAttribute("y", String(y - 4));
          label.textContent = ports[block.kind][port]; layer.append(label);
        }
      }
    }
  }

  function sizeBoard() {
    $("board").style.width = `${Math.max(500, ...canvas.blocks.map((b) => b.x + 208))}px`;
    $("board").style.height = `${Math.max(390, ...canvas.blocks.map((b) => b.y + 115))}px`;
  }

  function activate(block) {
    if (arm) {
      const source = find(arm.id);
      if (!source || !mayLink(block, source)) {
        notice("Выберите другой блок. Во входное событие стрелки не ведут."); return;
      }
      source.links[arm.port] = block.id;
      selection = source.id; arm = null;
      markEdited(); notice("Стрелка соединена."); render(); return;
    }
    selection = block.id; render();
    $("blocks").querySelector(`[data-id="${block.id}"]`)?.focus({preventScroll: true});
  }

  function render() {
    sizeBoard();
    $("blocks").replaceChildren();
    for (const block of canvas.blocks) {
      let pointer = null;
      let dragged = false;
      const node = btn(titleOf(block), () => { if (!dragged) activate(block); dragged = false; });
      node.className = trace.some((t) => t.node === block.id) ? "pc-node active" : "pc-node";
      node.dataset.id = block.id; node.dataset.kind = block.kind;
      node.setAttribute("aria-pressed", String(selection === block.id));
      const options = catalog[block.kind][3];
      node.append(el("small", options[block.value] || block.value));
      const position = () => { node.style.left = `${block.x}px`; node.style.top = `${block.y}px`; };
      position();
      node.addEventListener("pointerdown", (e) => {
        if (e.button !== 0 || arm) return;
        dragged = false;
        pointer = {id: e.pointerId, sx: e.clientX, sy: e.clientY, x: block.x, y: block.y};
        node.setPointerCapture(e.pointerId);
      });
      node.addEventListener("pointermove", (e) => {
        if (!pointer || pointer.id !== e.pointerId) return;
        const dx = e.clientX - pointer.sx, dy = e.clientY - pointer.sy;
        if (!dragged && Math.abs(dx) + Math.abs(dy) < 6) return;
        dragged = true;
        block.x = Math.max(0, Math.min(3500, Math.round(pointer.x + dx)));
        block.y = Math.max(0, Math.min(2100, Math.round(pointer.y + dy)));
        position(); sizeBoard(); drawEdges();
      });
      const endDrag = () => {
        pointer = null;
        if (dragged) { dirty = true; notice("Позиция изменена. Сохраните черновик."); }
      };
      node.addEventListener("pointerup", endDrag); node.addEventListener("pointercancel", endDrag);
      $("blocks").append(node);
    }
    drawEdges(); drawInspector(); drawTrace();
  }

  function markEdited() { dirty = true; trace = []; }
  function drawInspector() {
    const sink = $("inspector"); sink.replaceChildren();
    const block = find(selection);
    if (!block) { sink.textContent = "Нажмите на блок, чтобы изменить обработчик."; return; }
    sink.append(el("strong", titleOf(block)), el("p", catalog[block.kind][1]));
    const kind = block.kind;
    const labels = {trigger:"Источник события «Новая заявка»", lookup:"Искать по", condition:"Проверить",
      create:"Очередь обращения", reply:"Текст клиенту", notify:"Текст оператору", end:"Итог"};
    const options = catalog[kind][3];
    const control = el(Object.keys(options).length ? "select" : "textarea");
    if (control.tagName === "SELECT") {
      for (const [value, title] of Object.entries(options)) control.append(option(title, value));
    } else {
      control.rows = 2; control.maxLength = 240;
    }
    control.value = block.value;
    control.addEventListener("change", () => {
      if (!control.value.trim()) { control.value = block.value; notice("Настройка не может быть пустой."); return; }
      if (block.value !== control.value) { block.value = control.value; markEdited(); render(); }
    });
    sink.append(field(labels[kind], control));
    for (const [port, label] of Object.entries(ports[kind])) {
      const select = el("select"); select.append(option("Не соединено", ""));
      for (const target of canvas.blocks.filter((b) => mayLink(b, block))) {
        select.append(option(`${titleOf(target)} · ${target.value.slice(0, 24)}`, target.id));
      }
      select.value = block.links[port] || "";
      select.addEventListener("change", () => {
        if (select.value) block.links[port] = select.value;
        else delete block.links[port];
        arm = null; markEdited(); render();
      });
      sink.append(field(`Выход «${label}»`, select));
      sink.append(btn(arm?.port === port ? "Отменить выбор" : `Провести стрелку «${label}»`, () => {
        arm = arm?.port === port ? null : {id: block.id, port};
        notice(arm ? "Нажмите на блок назначения." : "Выбор стрелки отменён."); drawInspector();
      }));
    }
    if (kind !== "trigger") {
      sink.append(btn("Удалить блок", () => {
        canvas.blocks = canvas.blocks.filter((b) => b.id !== block.id);
        for (const source of canvas.blocks) {
          for (const port of Object.keys(source.links)) if (source.links[port] === block.id) delete source.links[port];
        }
        selection = null; arm = null; markEdited(); render();
      }));
    }
    const executed = trace.findLast((t) => t.node === block.id);
    if (executed) {
      const lines = (data) => Object.entries(data || {}).map(([k,v]) => `${k}: ${v}`).join("\n") || "—";
      sink.append(el("p", "Вход"), el("pre", lines(executed.input)), el("p", "Выход"),
        el("pre", executed.error || lines(executed.output)));
    }
  }

  function drawTrace() {
    $("history").replaceChildren();
    for (const [index, step] of trace.entries()) {
      const block = find(step.node);
      const item = el("li");
      const label = step.port && block ? ` → ${ports[block.kind][step.port]}` : "";
      item.append(btn(`${index + 1}. ${block ? titleOf(block) : "Лимит"}${label}`, () => {
        if (!block) return;
        selection = block.id; arm = null; render();
        view.scrollTo({left: Math.max(0, block.x - 30), top: Math.max(0, block.y - 20)});
      }));
      $("history").append(item);
    }
  }

  async function api(path, method = "GET", data) {
    const response = await fetch(`/automation/canvas/${path}`, {
      method, credentials: "same-origin", headers: {"Content-Type":"application/json","X-Omni-CSRF":boot.dataset.csrf},
      body: data === undefined ? undefined : JSON.stringify(data),
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(typeof payload.detail === "string" ? payload.detail :
      "Проверьте название, настройки блоков и стрелки.");
    return payload;
  }
  async function refreshDrafts() {
    drafts = (await api("drafts")).drafts;
    $("drafts").replaceChildren(option("Выбрать…", ""));
    for (const draft of drafts) $("drafts").append(option(`${draft.canvas.name} · v${draft.revision}`, draft.id));
    if (saved) $("drafts").value = saved.id;
  }
  function setCanvas(data, identity) {
    canvas = copy(data); saved = identity; dirty = false; trace = []; selection = null; arm = null;
    $("title").value = canvas.name; view.scrollTo(0, 0); render();
  }
  async function perform(action) {
    if (busy) return;
    busy = true; $("run").disabled = true; $("save").disabled = true;
    try { await action(); } catch (error) { notice(error.message || "Ошибка запроса."); }
    finally { busy = false; $("run").disabled = false; $("save").disabled = false; }
  }
  for (const [key, label] of Object.entries(fixtures)) $("fixture").append(option(label, key));
  for (const kind of Object.keys(catalog).filter((name) => name !== "trigger")) {
    $("palette").append(btn(catalog[kind][0], () => {
      if (canvas.blocks.length >= 25) { notice("Достигнут лимит в 25 блоков."); return; }
      let n = 1; while (find(`block_${n}`)) n++;
      const block = {id:`block_${n}`, kind, value:defaults[kind], x:Math.min(3500, view.scrollLeft + 32),
        y:Math.min(2100, view.scrollTop + 245 + 8 * n), links:{}};
      canvas.blocks.push(block); selection = block.id; arm = null; markEdited(); render();
      view.scrollTo({left: Math.max(0, block.x - 20), top: Math.max(0, block.y - 25)});
    }));
  }
  $("load").addEventListener("click", () => {
    const draft = drafts.find((d) => d.id === $("drafts").value);
    if (!draft || (dirty && !window.confirm("Открыть черновик и отбросить несохранённые правки?"))) return;
    setCanvas(draft.canvas, draft); notice(`Открыт черновик v${draft.revision}.`);
  });
  $("new").addEventListener("click", () => {
    if (dirty && !window.confirm("Загрузить шаблон и отбросить несохранённые правки?")) return;
    setCanvas(example, null); notice("Загружен шаблон заявки. Сохранение создаст новый черновик.");
  });
  $("title").addEventListener("input", () => { canvas.name = $("title").value.trim(); markEdited(); drawEdges(); drawTrace(); });
  $("save").addEventListener("click", () => perform(async () => {
    const snapshot = copy(canvas);
    const result = await api(saved ? `drafts/${saved.id}` : "drafts", saved ? "PUT" : "POST",
      {canvas:snapshot, revision:saved?.revision || null});
    saved = result; dirty = JSON.stringify(snapshot) !== JSON.stringify(canvas);
    await refreshDrafts(); notice(`Черновик v${saved.revision} сохранён.`);
  }));
  $("run").addEventListener("click", () => perform(async () => {
    const snapshot = JSON.stringify(canvas);
    const result = await api("run", "POST", {canvas:JSON.parse(snapshot), fixture:$("fixture").value});
    if (snapshot !== JSON.stringify(canvas)) { notice("Полотно изменилось. Запустите проверку снова."); return; }
    trace = result.trace; arm = null; selection = trace.find((t) => t.error)?.node || trace[0]?.node || null;
    render(); notice(result.status === "completed" ? "Прогон завершён. Ничего не отправлено." :
      "Прогон остановлен. Посмотрите последний шаг.");
  }));
  setCanvas(example, null);
  refreshDrafts().catch((error) => notice(error.message));
})();
