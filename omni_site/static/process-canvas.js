"use strict";
(() => {
  const $ = (id) => document.getElementById(`pc-${id}`);
  const boot = document.getElementById("process-bootstrap");
  const {canvas: example, pilot_canvas: pilotExample, sheets_canvas: sheetsExample, sheets_ready: sheetsReady, catalog, ports, defaults, fixtures, management} = JSON.parse(boot.dataset.initial);
  const copy = (value) => JSON.parse(JSON.stringify(value));
  const svg = "http://www.w3.org/2000/svg";
  const view = $("board").parentElement;
  let canvas = copy(example), selection = null, arm = null, trace = [], dirty = false, busy = false;
  let managementState = management?.state, releaseOutdated = false;
  let routeMeal = "breakfast", mealTraces = null;
  const foodSteps = management?.mode === "food.menu-steps.v1";
  const storefront = management?.mode === "food.storefront.v1";
  const monitored = foodSteps || storefront;
  let saved = null, drafts = [], insert = null, pan = null;
  const camera = {x: 0, y: 0, scale: 1};
  const clamp = (n, min, max) => Math.max(min, Math.min(max, n));
  const width = 168, height = 78;
  const mobile = () => matchMedia("(max-width: 640px)").matches;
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
  const titleOf = (b) => b.kind === "operation" ? catalog.operation[3][b.value] : catalog[b.kind][0];
  const find = (id) => canvas.blocks.find((b) => b.id === id);
  const routePrefix = () => routeMeal === "dinner" ? "d_" : "b_";
  const routePort = () => routeMeal === "dinner" ? "false_target" : "true_target";
  const lane = (key) => find(routePrefix() + key);
  function menuBranchOrder() {
    const prefix = routePrefix(), found = [];
    let id = find("meal").links[routePort()];
    while (id?.startsWith(prefix) && !found.includes(id.slice(2))) {
      const node = find(id);
      if (!node) break;
      found.push(id.slice(2)); id = node.links.next;
    }
    return found;
  }
  function wireMenuBranch(keys) {
    find("meal").links[routePort()] = lane(keys[0]).id;
    keys.forEach((key, i) => {
      const block = lane(key);
      block.x = 466 + i * 220;
      block.y = routeMeal === "dinner" ? 246 : 50;
      block.links.next = i + 1 < keys.length ? lane(keys[i + 1]).id : "done";
    });
    const end = find("done");
    end.x = Math.max(1786, ...canvas.blocks.filter((block) => /^[bd]_/.test(block.id)).map((block) => block.x + 220));
    markEdited(); render();
    notice("Черновик изменён. Прогон не отправляет сообщения и файлы.");
  }
  const mayLink = (target, source) => target.id !== source.id && target.kind !== "trigger";

  function paintCamera() {
    $("board").style.transform = `translate(${camera.x}px,${camera.y}px) scale(${camera.scale})`;
    view.style.setProperty("--grid", `${20 * camera.scale}px`);
    view.style.setProperty("--grid-x", `${camera.x}px`);
    view.style.setProperty("--grid-y", `${camera.y}px`);
    $("fit").textContent = `${Math.round(camera.scale * 100)}%`;
  }

  function zoom(scale, x = view.clientWidth / 2, y = view.clientHeight / 2) {
    const next = clamp(scale, .18, 1.8), ratio = next / camera.scale;
    camera.x = x - (x - camera.x) * ratio;
    camera.y = y - (y - camera.y) * ratio;
    camera.scale = next; paintCamera();
  }

  function fit() {
    const left = Math.min(...canvas.blocks.map((b) => b.x));
    const top = Math.min(...canvas.blocks.map((b) => b.y));
    const w = Math.max(...canvas.blocks.map((b) => b.x + width)) - left + 64;
    const h = Math.max(...canvas.blocks.map((b) => b.y + height)) - top + 64;
    const availableH = Math.max(120, view.clientHeight - 150);
    camera.scale = clamp(Math.min(1, view.clientWidth / w, availableH / h), .18, 1);
    camera.x = Math.max(24, (view.clientWidth - w * camera.scale) / 2 + 32 * camera.scale) - left * camera.scale;
    camera.y = Math.max(66, (availableH - h * camera.scale) / 2 + 65) - top * camera.scale;
    paintCamera();
  }

  function world(clientX, clientY) {
    const rect = view.getBoundingClientRect();
    return [(clientX - rect.left - camera.x) / camera.scale, (clientY - rect.top - camera.y) / camera.scale];
  }
  const portY = (port) => port === "false_target" ? 57 : port === "true_target" ? 23 : 39;
  function curve(x, y, tx, ty) {
    const bend = Math.max(32, Math.abs(tx - x) / 2);
    return `M${x} ${y} C${x+bend} ${y} ${tx-bend} ${ty} ${tx} ${ty}`;
  }

  function drawEdges() {
    const layer = $("edges"), actions = $("edge-actions");
    layer.replaceChildren(); actions.replaceChildren();
    for (const block of canvas.blocks) {
      for (const [port, id] of Object.entries(block.links)) {
        const target = find(id);
        if (!target) continue;
        const x = block.x + width, y = block.y + portY(port);
        const tx = target.x, ty = target.y + height / 2;
        const path = document.createElementNS(svg, "path");
        path.setAttribute("d", curve(x, y, tx, ty));
        path.setAttribute("class", trace.some((t) => t.node === block.id && t.port === port && t.target === id)
          ? "pc-wire active" : "pc-wire");
        path.dataset.port = port; path.dataset.from = block.id; layer.append(path);
        const midX = (x + tx) / 2, midY = (y + ty) / 2;
        const add = btn("+", () => openPalette({source: block.id, port, target: id, x: midX, y: midY}));
        add.className = "pc-insert"; add.dataset.from = block.id; add.dataset.port = port;
        add.style.left = `${midX}px`; add.style.top = `${midY}px`;
        add.setAttribute("aria-label", `Вставить блок в переход «${ports[block.kind][port]}» из «${titleOf(block)}»`);
        if (!management) actions.append(add);
        if (Object.keys(ports[block.kind]).length > 1) {
          const label = document.createElementNS(svg, "text");
          label.setAttribute("class", "pc-edge-label");
          label.setAttribute("text-anchor", "middle");
          label.setAttribute("x", String(x + Math.max(19, Math.min(45, (tx-x)/2))));
          label.setAttribute("y", String(y + (port === "false_target" ? 15 : -9)));
          label.textContent = ports[block.kind][port]; layer.append(label);
        }
      }
    }
  }

  function closeDrawer() {
    selection = null; $("drawer").hidden = true;
    for (const node of $("blocks").querySelectorAll(".pc-card")) node.setAttribute("aria-pressed", "false");
  }

  function armPort(block, port) {
    arm = arm?.id === block.id && arm.port === port ? null : {id:block.id, port};
    for (const node of $("blocks").querySelectorAll(".pc-port[data-port]")) {
      node.setAttribute("aria-pressed", String(node.closest(".pc-node").dataset.id === arm?.id && node.dataset.port === arm?.port));
    }
    notice(arm ? "Выберите вход или нажмите на блок назначения." : "Выбор стрелки отменён.");
  }

  function connectTo(target) {
    const source = arm && find(arm.id);
    if (!source || !target || !mayLink(target, source)) {
      notice("Выберите другой блок. Во входное событие стрелки не ведут."); return;
    }
    source.links[arm.port] = target.id; arm = null;
    markEdited(); notice("Стрелка соединена. Сохраните черновик."); render();
  }

  function activate(block) {
    if (arm) { connectTo(block); return; }
    selection = block.id; closePalette(); render();
    $("blocks").querySelector(`[data-id="${block.id}"] .pc-card`)?.focus({preventScroll: true});
  }

  function makePort(block, port) {
    const input = port === "input";
    const control = btn("", (event) => {
      if (input) { if (arm) connectTo(block); else activate(block); }
      else if (event.detail === 0) armPort(block, port);
    });
    control.className = "pc-port"; control.style.left = input ? "0px" : `${width}px`;
    control.style.top = `${input ? height/2 : portY(port)}px`;
    if (management) control.disabled = true;
    control.setAttribute("aria-label", input ? `Вход: ${titleOf(block)}` : `Выход «${ports[block.kind][port]}»: ${titleOf(block)}`);
    if (input) return control;
    control.dataset.port = port;
    control.setAttribute("aria-pressed", String(arm?.id === block.id && arm.port === port));
    let pointer = null, dragged = false;
    control.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      e.stopPropagation();
      pointer = {x:e.clientX, y:e.clientY, id:e.pointerId}; dragged = false;
      control.setPointerCapture(e.pointerId);
    });
    control.addEventListener("pointermove", (e) => {
      if (!pointer || pointer.id !== e.pointerId) return;
      if (!dragged && Math.hypot(e.clientX-pointer.x, e.clientY-pointer.y) < 5) return;
      dragged = true; const [x,y] = world(e.clientX,e.clientY);
      $("ghost").hidden = false;
      $("ghost").removeAttribute("hidden");
      $("ghost").setAttribute("d", curve(block.x+width, block.y+portY(port), x, y));
    });
    control.addEventListener("pointerup", (e) => {
      if (!pointer || pointer.id !== e.pointerId) return;
      pointer = null; $("ghost").setAttribute("hidden", "");
      if (dragged) {
        const target = document.elementFromPoint(e.clientX, e.clientY)?.closest(".pc-node");
        arm = {id:block.id, port};
        const targetBlock = target && find(target.dataset.id);
        if (targetBlock && mayLink(targetBlock, block)) connectTo(targetBlock);
        else { arm = null; notice("Стрелка не соединена. Перетащите её на другой блок."); render(); }
      } else armPort(block, port);
    });
    control.addEventListener("pointercancel", () => {pointer = null; $("ghost").setAttribute("hidden", "");});
    return control;
  }

  function drawStorefrontOrder() {
    const root = $("storefront-order");
    if (!root) return;
    const keys = [];
    let current = find("event");
    while (keys.length < 4) {
      const next = current?.links.next;
      if (!next || !next.startsWith("home_") || keys.includes(next)) break;
      keys.push(next);
      current = find(next);
    }
    root.replaceChildren();
    function move(index, offset) {
      const target = index + offset;
      if (keys.length !== 4 || target < 0 || target >= keys.length) return;
      [keys[index], keys[target]] = [keys[target], keys[index]];
      const chain = ["event", ...keys, "done"];
      chain.forEach((key, position) => {
        const node = find(key);
        node.links = position < chain.length - 1 ? {next:chain[position + 1]} : {};
        node.x = 22 + position * 224;
        node.y = 110;
      });
      markEdited();
      render();
      notice("Порядок кнопок изменён в черновике. Рабочий бот не затронут.");
      root.children[target]?.querySelector(offset < 0 ? "button:first-of-type" : "button:last-of-type")?.focus();
    }
    keys.forEach((key, index) => {
      const item = el("li"), title = titleOf(find(key));
      const up = btn("↑", () => move(index, -1));
      const down = btn("↓", () => move(index, 1));
      up.setAttribute("aria-label", `Поднять: ${title}`);
      down.setAttribute("aria-label", `Опустить: ${title}`);
      up.disabled = !index;
      down.disabled = index === keys.length - 1;
      item.append(el("span", title), up, down);
      root.append(item);
    });
  }

  function render() {
    if (storefront) drawStorefrontOrder();
    if (foodSteps) {
      const steps = menuBranchOrder().filter((key) => ["mood", "appearance"].includes(key));
      $("include-mood").checked = steps.includes("mood");
      $("include-appearance").checked = steps.includes("appearance");
      $("menu-order").disabled = steps.length < 2;
      $("menu-order").value = steps[0] || "mood";
      const intro = lane("intro");
      $("menu-intro").value = intro?.kind || "";
      $("intro-text-field").hidden = !intro;
      $("intro-caption").textContent = intro?.kind === "menu_file" ? "Текст кнопки" : "Сообщение клиенту";
      $("intro-text").maxLength = intro?.kind === "menu_file" ? 64 : 240;
      $("intro-text").rows = intro?.kind === "menu_file" ? 1 : 2;
      $("intro-text").value = intro?.value || "";
      $("photo-order").value = lane("dishes").links.next.slice(2);
      $("dish-entry").value = lane("dishes").value;
    }
    $("blocks").replaceChildren();
    for (const block of canvas.blocks) {
      let pointer = null, dragged = false;
      const node = el("div");
      node.className = trace.some((t) => t.node === block.id) ? "pc-node active" : "pc-node";
      node.dataset.id = block.id; node.dataset.kind = block.kind;
      if (foodSteps && /^[bd]_/.test(block.id)) {
        node.dataset.meal = block.id.startsWith("b_") ? "breakfast" : "dinner";
        node.classList.toggle("branch-selected", block.id.startsWith(routePrefix()));
      }
      const card = btn("", () => { if (!dragged) activate(block); dragged = false; });
      card.className = "pc-card";
      card.setAttribute("aria-label", titleOf(block));
      card.setAttribute("aria-pressed", String(selection === block.id));
      const type = el("span", node.dataset.meal ?
        (node.dataset.meal === "breakfast" ? "ЗАВТРАК" : "УЖИН") : catalog[block.kind][1]); type.className = "pc-type";
      const options = catalog[block.kind][3];
      card.append(type, el("strong", titleOf(block)), el("small", options[block.value] || block.value));
      node.append(card);
      if (block.kind !== "trigger") node.append(makePort(block, "input"));
      for (const port of Object.keys(ports[block.kind])) node.append(makePort(block, port));
      const position = () => { node.style.left = `${block.x}px`; node.style.top = `${block.y}px`; };
      position();
      card.addEventListener("pointerdown", (e) => {
        if (e.button !== 0 || arm) return;
        dragged = false;
        pointer = {id: e.pointerId, sx: e.clientX, sy: e.clientY, x: block.x, y: block.y};
        card.setPointerCapture(e.pointerId);
      });
      card.addEventListener("pointermove", (e) => {
        if (!pointer || pointer.id !== e.pointerId) return;
        const dx = e.clientX - pointer.sx, dy = e.clientY - pointer.sy;
        if (!dragged && Math.abs(dx) + Math.abs(dy) < 6) return;
        dragged = true;
        block.x = clamp(Math.round(pointer.x + dx/camera.scale), 0, 3500);
        block.y = clamp(Math.round(pointer.y + dy/camera.scale), 0, 2100);
        position(); drawEdges();
      });
      const endDrag = () => {
        if (!pointer) return;
        pointer = null;
        if (dragged) { dirty = true; notice("Позиция изменена. Сохраните черновик."); }
      };
      card.addEventListener("pointerup", endDrag); card.addEventListener("pointercancel", endDrag);
      $("blocks").append(node);
    }
    drawEdges(); drawInspector(); drawTrace();
  }

  function closePalette() {
    $("palette").hidden = true; $("add").setAttribute("aria-expanded", "false"); insert = null;
  }

  function openPalette(edge = null) {
    insert = edge; $("palette").hidden = false; $("add").setAttribute("aria-expanded", "true");
    if (mobile()) closeDrawer();
    $("palette-title").textContent = edge ? "Вставить в стрелку" : "Добавить блок";
    const list = $("palette-items"); list.replaceChildren();
    for (const kind of Object.keys(catalog)) {
      if (["trigger", "operation", "menu_route"].includes(kind) || edge && (Object.keys(ports[kind]).length !== 1 || !("next" in ports[kind]))) continue;
      list.append(btn(catalog[kind][0], () => addBlock(kind)));
    }
    if (!edge) list.append(btn("Каталог внешних приложений", () => {
      closePalette(); $("integration-modal").showModal();
    }));
    list.querySelector("button")?.focus({preventScroll:true});
  }

  function addBlock(kind) {
    if (canvas.blocks.length >= 25) { notice("Достигнут лимит в 25 блоков."); return; }
    const edge = insert, source = edge && find(edge.source), target = edge && find(edge.target);
    if (edge && (!source || !target || source.links[edge.port] !== edge.target)) {
      closePalette(); notice("Стрелка изменилась. Выберите её снова."); return;
    }
    let n = 1; while (find(`block_${n}`)) n++;
    const cx = (view.clientWidth / 2-camera.x)/camera.scale, cy = (view.clientHeight / 2-camera.y)/camera.scale;
    const x = clamp(Math.round(edge ? edge.x-84 : cx-84), 0, 3500);
    const y = clamp(Math.round(edge ? edge.y+75 : cy-39), 0, 2100);
    const place = (offsetX, offsetY) => ({
      x:clamp(x+offsetX,0,3500), y:clamp(y+offsetY,0,2100),
    });
    const candidates = [place(0,0)];
    for (let radius=1; radius<=5; radius++) {
      for (let column=-radius; column<=radius; column++) {
        for (let row=-radius; row<=radius; row++) {
          if (Math.max(Math.abs(column),Math.abs(row)) === radius) candidates.push(place(column*188,row*100));
        }
      }
    }
    const position = candidates.find((p) => canvas.blocks.every((b) =>
      p.x+width+8 < b.x || b.x+width+8 < p.x || p.y+height+8 < b.y || b.y+height+8 < p.y
    )) || {x,y};
    const block = {id:`block_${n}`, kind, value:defaults[kind], ...position, links:edge ? {next:target.id} : {}};
    if (edge) source.links[edge.port] = block.id;
    canvas.blocks.push(block); closePalette(); arm = null; selection = block.id; markEdited(); render();
    const px = camera.x+block.x*camera.scale, py = camera.y+block.y*camera.scale;
    if (px<20 || px+width*camera.scale>view.clientWidth-20 || py<62 || py+height*camera.scale>view.clientHeight-100) {
      camera.x = view.clientWidth/2-(block.x+width/2)*camera.scale;
      camera.y = view.clientHeight/2-(block.y+height/2)*camera.scale; paintCamera();
    }
    notice(edge ? "Блок вставлен. Обе стрелки соединены." : "Блок добавлен. Соедините его портами.");
  }

  function showHistory(open) {
    $("history-panel").hidden = !open; $("toggle-history").setAttribute("aria-expanded", String(open));
    if (open && mobile()) closeDrawer();
  }

  view.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || e.target.closest("button")) return;
    pan = {id:e.pointerId,x:e.clientX,y:e.clientY,sx:camera.x,sy:camera.y,moved:false};
    view.setPointerCapture(e.pointerId);
  });
  view.addEventListener("pointermove", (e) => {
    if (!pan || pan.id !== e.pointerId) return;
    const dx = e.clientX-pan.x, dy = e.clientY-pan.y;
    if (!pan.moved && Math.hypot(dx,dy) < 5) return;
    pan.moved = true; view.classList.add("panning");
    camera.x = clamp(pan.sx+dx,-7200,2500); camera.y = clamp(pan.sy+dy,-5200,1800); paintCamera();
  });
  function endPan(e) {
    if (!pan || pan.id !== e.pointerId) return;
    if (!pan.moved && e.type !== "pointercancel") {
      arm = null; closeDrawer(); closePalette(); render();
    }
    pan = null; view.classList.remove("panning");
  }
  view.addEventListener("pointerup", endPan); view.addEventListener("pointercancel", endPan);
  view.addEventListener("wheel", (e) => {
    e.preventDefault(); const rect = view.getBoundingClientRect();
    if (e.ctrlKey || e.metaKey) zoom(camera.scale * Math.exp(-e.deltaY*.003), e.clientX-rect.left,e.clientY-rect.top);
    else { camera.x = clamp(camera.x-e.deltaX,-7200,2500); camera.y = clamp(camera.y-e.deltaY,-5200,1800); paintCamera(); }
  }, {passive:false});
  view.addEventListener("keydown", (e) => {
    if (e.target !== view) return;
    const offsets = {ArrowLeft:[45,0], ArrowRight:[-45,0], ArrowUp:[0,45], ArrowDown:[0,-45]};
    if (!offsets[e.key]) return;
    e.preventDefault(); camera.x+=offsets[e.key][0]; camera.y+=offsets[e.key][1]; paintCamera();
  });
  $("zoom-in").addEventListener("click", () => zoom(camera.scale * 1.23));
  $("zoom-out").addEventListener("click", () => zoom(camera.scale / 1.23));
  $("fit").addEventListener("click", fit);
  $("add").addEventListener("click", () => $("palette").hidden ? openPalette() : closePalette());
  $("close-palette").addEventListener("click", closePalette);
  $("close-inspector").addEventListener("click", closeDrawer);
  $("toggle-history").addEventListener("click", () => showHistory($("history-panel").hidden));
  $("close-history").addEventListener("click", () => showHistory(false));
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (arm) { arm=null; render(); notice("Выбор стрелки отменён."); }
    else if (!$("palette").hidden) closePalette();
    else if (!$("drawer").hidden) closeDrawer();
    else if (!$("history-panel").hidden) showHistory(false);
  });

  function markEdited() { dirty = true; trace = []; mealTraces = null; }
  function drawInspector() {
    const sink = $("inspector"); sink.replaceChildren();
    const block = find(selection);
    $("drawer").hidden = !block;
    if (!block) return;
    $("node-title").textContent = titleOf(block);
    const kind = block.kind;
    const labels = {trigger:"Источник события", lookup:"Искать по", condition:"Проверить", menu_route:"Ветку определяет",
      create:"Очередь обращения", menu_file:"Текст кнопки", operation:"Рабочий обработчик", reply:"Текст клиенту", notify:"Текст оператору", end:"Итог"};
    const options = catalog[kind][3];
    const control = el(Object.keys(options).length ? "select" : "textarea");
    if (control.tagName === "SELECT") {
      for (const [value, title] of Object.entries(options)) control.append(option(title, value));
    } else {
      control.rows = 2; control.maxLength = 240;
    }
    control.value = block.value;
    if (management && kind !== "reply" && kind !== "menu_file") control.disabled = true;
    if (kind === "menu_file") control.maxLength = 64;
    control.addEventListener("change", () => {
      if (!control.value.trim()) { control.value = block.value; notice("Настройка не может быть пустой."); return; }
      if (block.value !== control.value) { block.value = control.value; markEdited(); render(); }
    });
    sink.append(field(labels[kind], control));
    if (management && !foodSteps && kind === "reply") sink.append(el("p", "Сохраните {{ticket}} (номер заявки) и {{promise}} (срок ответа)."));
    for (const [port, label] of Object.entries(management ? {} : ports[kind])) {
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
        armPort(block, port);
        if (mobile() && arm) $("drawer").hidden = true;
        else drawInspector();
      }));
    }
    if (foodSteps && ["mood", "appearance", "intro"].includes(block.id.slice(2)) && /^[bd]_/.test(block.id)) {
      sink.append(btn("Удалить шаг", () => {
        routeMeal = block.id.startsWith("d_") ? "dinner" : "breakfast";
        $("meal-route").value = routeMeal;
        const keys = menuBranchOrder().filter((key) => lane(key).id !== block.id);
        canvas.blocks = canvas.blocks.filter((node) => node.id !== block.id);
        selection = null; wireMenuBranch(keys);
      }));
    }
    if (!management && kind !== "trigger") {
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
    $("steps").textContent = trace.length ? String(trace.length) : "";
    if (!trace.length) $("history").append(el("li", "Сначала нажмите «Прогнать»."));
    for (const [index, step] of trace.entries()) {
      const block = find(step.node);
      const item = el("li");
      const label = step.port && block ? ` → ${ports[block.kind][step.port]}` : "";
      item.append(btn(`${index + 1}. ${block ? titleOf(block) : "Лимит"}${label}`, () => {
        if (!block) return;
        if (mobile()) showHistory(false);
        selection = block.id; arm = null; render();
        camera.x = 38 - block.x * camera.scale;
        camera.y = 100 - block.y * camera.scale; paintCamera();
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
    canvas = copy(data); saved = identity; dirty = false; trace = []; mealTraces = null; selection = null; arm = null;
    $("menu").open = false; closePalette(); showHistory(false);
    $("title").value = canvas.name; fit();
    if (mobile()) {
      const start = canvas.blocks.find((block) => block.kind === "trigger");
      camera.scale = .76; camera.x = 26-start.x*camera.scale; camera.y = 110-start.y*camera.scale;
      paintCamera();
    }
    render();
  }
  async function perform(action) {
    if (busy) return;
    busy = true; $("run").disabled = true; $("save").disabled = true;
    syncReleaseControls();
    try { await action(); } catch (error) { notice(error.message || "Ошибка запроса."); }
    finally {
      busy = false; $("run").disabled = false; $("save").disabled = false;
      syncReleaseControls();
    }
  }
  for (const [key, label] of Object.entries(fixtures)) $("fixture").append(option(label, key));
  $("fixture").value = "known";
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
    if (management) {
      managementState = await api(`managed/${management.key}/draft`, "PUT",
        {canvas:snapshot, revision:managementState.revision});
      dirty = JSON.stringify(snapshot) !== JSON.stringify(canvas);
      drawReleaseState(); notice(monitored ? "Черновик сохранён. Рабочий сценарий не изменён." :
        "Черновик сохранён. Ответ рабочего бота не изменён.");
      return;
    }
    const result = await api(saved ? `drafts/${saved.id}` : "drafts", saved ? "PUT" : "POST",
      {canvas:snapshot, revision:saved?.revision || null});
    saved = result; dirty = JSON.stringify(snapshot) !== JSON.stringify(canvas);
    await refreshDrafts(); notice(`Черновик v${saved.revision} сохранён.`);
  }));
  $("run").addEventListener("click", () => perform(async () => {
    const snapshot = JSON.stringify(canvas);
    const result = management
      ? await api(`managed/${management.key}/preview`, "POST",
        {canvas:JSON.parse(snapshot), revision:managementState.revision})
      : await api("run", "POST", {canvas:JSON.parse(snapshot), fixture:$("fixture").value});
    if (snapshot !== JSON.stringify(canvas)) { notice("Полотно изменилось. Запустите проверку снова."); return; }
    mealTraces = result.branches || null;
    trace = mealTraces?.[routeMeal] || result.trace;
    arm = null; selection = trace.find((t) => t.error)?.node || trace[0]?.node || null;
    if (management && result.reply) selection = monitored ? null : "reply";
    else if (mobile() && result.status === "completed") selection = null;
    render();
    if (!mobile()) showHistory(true);
    notice(result.status === "completed" ? (mealTraces ? "Обе ветки проверены. Ничего не отправлено." : "Прогон завершён. Ничего не отправлено.") :
      "Прогон остановлен. Посмотрите последний шаг.");
  }));

  $("integrations").addEventListener("click", () => $("integration-modal").showModal());
  $("integration-search").addEventListener("input", () => {
    const query = $("integration-search").value.trim().toLowerCase();
    let matched = 0;
    for (const card of $("integration-list").children) {
      card.hidden = !card.dataset.search.toLowerCase().includes(query);
      if (!card.hidden) matched++;
    }
    $("integration-empty").hidden = matched > 0;
  });
  const pilotStates = {
    waiting:"Ожидает ответа", failed:"Ошибка CRM", completed:"Завершён",
    timed_out:"Истёк срок ожидания", blocked:"Проверьте порядок блоков",
    export_ready:"Ожидает подтверждения Google Sheets", export_failed:"Google Sheets не подтвердил запись",
  };
  let run = null, pilotBusy = false;
  async function pilotAction(action) {
    if (pilotBusy) return;
    pilotBusy = true;
    const controls = ["pilot-list", "pilot-template", "sheets-template", "pilot-send", "pilot-retry",
      "pilot-check", "pilot-delete", "pilot-to-sheets"];
    controls.forEach(id => { $(id).disabled = true; });
    try { await action(); }
    catch (error) { $("pilot-note").textContent = error.message || "Ошибка пилота."; }
    finally {
      controls.forEach(id => { $(id).disabled = false; });
      $("pilot-to-sheets").disabled = !sheetsReady;
      pilotBusy = false;
    }
  }
  function drawPilot() {
    const waiting = run?.status === "waiting";
    $("pilot-event").hidden = Boolean(run) && !waiting;
    $("pilot-start-fields").hidden = Boolean(run);
    $("pilot-retry").hidden = !run?.retry;
    $("pilot-check").hidden = !waiting;
    $("pilot-run").hidden = !run;
    $("pilot-send").textContent = run ? "Передать ответ" : "Запустить с текущей схемой";
    $("pilot-note").textContent = run
      ? (pilotStates[run.status] || run.status) + (run.until ? " до " + new Date(run.until).toLocaleTimeString() : "")
      : "Новый прогон использует схему, открытую на полотне.";
    if (!run) return;
    $("pilot-export").hidden = !run.export_pending && !run.export_address;
    $("pilot-to-sheets").hidden = !run.export_pending;
    $("pilot-to-sheets").disabled = !sheetsReady;
    $("sheets-result").textContent = run.export_address ? "Записано: " + run.export_address :
      !sheetsReady ? "Администратор ещё не подключил отдельную тестовую таблицу." :
      run.status === "export_failed" ? "Запись не подтверждена. Повтор использует ту же строку." : "";
    const ticket = $("pilot-ticket"), chat = $("pilot-chat"), history = $("pilot-trace");
    ticket.replaceChildren(el("strong", run.ticket ? `Заявка ${run.ticket.id.slice(0, 14)}` : "Заявка ещё не создана"));
    chat.replaceChildren(); history.replaceChildren();
    function attachment(label) {
      const link = el("a", label);
      link.href = `/automation/canvas/pilot/${run.id}/attachment`;
      return link;
    }
    if (run.ticket) {
      ticket.append(el("span", [run.ticket.organization || "Без организации",
        run.ticket.queue === "support" ? "Поддержка" : "Продажи",
        `Уточнений: ${run.ticket.notes.length}`].join(" · ")));
      if (run.ticket.subject) ticket.append(el("span", run.ticket.subject));
      for (const note of run.ticket.notes) if (note.text) ticket.append(el("span", note.text));
      if (run.ticket.attachment) ticket.append(attachment(run.ticket.attachment));
    }
    for (const message of run.messages) {
      const line = el("p", message.text);
      if (message.file) line.append(" ", attachment("Скачать"));
      chat.append(line);
    }
    for (const alert of run.operator) chat.append(el("p", "Оператору: " + alert));
    for (const step of run.trace) history.append(el("li", step.node + " → " + step.result));
  }
  async function refreshRuns() {
    const records = (await api("pilot")).runs;
    $("pilot-list").replaceChildren(option("Новый прогон", ""));
    for (const r of records) $("pilot-list").append(option(`${r.name} · ${r.id.slice(0, 6)}`, r.id));
    $("pilot-list").value = run?.id || "";
  }
  function uploadVisibility() { $("pilot-upload").hidden = $("pilot-type").value !== "document"; }
  $("pilot-type").addEventListener("change", uploadVisibility);
  function clearEntry() { $("pilot-file").value = ""; $("pilot-text").value = ""; }
  function newEntry() { clearEntry(); $("pilot-type").value = "message"; uploadVisibility(); }
  async function eventData() {
    const type = $("pilot-type").value, text = $("pilot-text").value.trim();
    if (type !== "document") {
      if (!text) throw new Error("Введите текст сообщения или название кнопки.");
      return {type, text};
    }
    const file = $("pilot-file").files[0];
    if (!file || !file.size || file.size > 256 * 1024) throw new Error("Выберите файл до 256 КиБ.");
    const data = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onerror = () => reject(new Error("Не удалось прочитать файл."));
      reader.onload = () => resolve(String(reader.result).split(",", 2)[1]);
      reader.readAsDataURL(file);
    });
    return {type, text, filename:file.name, file_b64:data};
  }
  $("open-pilot").addEventListener("click", () => {
    $("pilot-modal").showModal(); drawPilot();
    pilotAction(async () => {
      if (run?.status === "waiting") {
        run = await api(`pilot/${run.id}`);
        if (run.status === "waiting") await transition("check");
        else drawPilot();
      }
      await refreshRuns();
    });
  });
  $("pilot-template").addEventListener("click", () => {
    if (dirty && !window.confirm("Загрузить шаблон и отбросить несохранённые правки?")) return;
    setCanvas(pilotExample, null);
    run = null; newEntry();
    $("pilot-modal").close();
    notice("Сценарий поддержки загружен. Откройте «Закрытый пилот» для прогона.");
  });
  $("sheets-template").addEventListener("click", () => {
    if (dirty && !window.confirm("Загрузить шаблон и отбросить несохранённые правки?")) return;
    setCanvas(sheetsExample, null);
    run = null; newEntry();
    $("pilot-modal").close();
    notice("Шаблон Google Sheets открыт. В «Закрытом пилоте» пройдите диалог до выгрузки.");
  });
  $("sheets-block").addEventListener("click", () => {
    $("integration-modal").close();
    addBlock("sheets");
  });
  $("pilot-to-sheets").addEventListener("click", () => pilotAction(async () => {
    run = await api(`pilot/${run.id}/sheets`, "POST", {turn:run.turn, confirm:true});
    drawPilot();
  }));
  $("pilot-list").addEventListener("change", () => pilotAction(async () => {
    const selected = $("pilot-list").value;
    run = selected ? await api(`pilot/${selected}`) : null;
    if (run?.status === "waiting") await transition("check");
    newEntry(); drawPilot();
  }));
  async function transition(action, event) {
    run = await api(`pilot/${run.id}`, "POST", {turn:run.turn, action, event});
    if (action === "answer") newEntry();
    drawPilot();
  }
  $("pilot-event").addEventListener("submit", e => {
    e.preventDefault();
    pilotAction(async () => {
      const event = await eventData();
      if (run) await transition("answer", event);
      else {
        run = await api("pilot", "POST", {
          canvas, event, contact:$("pilot-contact").value, fail_once:$("pilot-fail").checked,
        });
        newEntry(); drawPilot(); await refreshRuns();
      }
    });
  });
  $("pilot-retry").addEventListener("click", () => pilotAction(() => transition("retry")));
  $("pilot-check").addEventListener("click", () => pilotAction(() => transition("check")));
  $("pilot-delete").addEventListener("click", () => pilotAction(async () => {
    if (!window.confirm("Удалить этот тестовый прогон вместе с файлом?")) return;
    await api(`pilot/${run.id}`, "DELETE");
    run = null; newEntry(); drawPilot(); await refreshRuns();
  }));
  function drawReceipt(proof, active) {
    const label = (version) => version ? `версия ${version}` : "встроенный порядок";
    const node = $("runtime-proof");
    node.dataset.state = proof?.state || "unreported";
    if (!proof?.seen) {
      node.textContent = "Подтверждения от Food_Porn ещё нет. Публикация на портале не означает, что бот принял схему.";
      return;
    }
    const seen = new Date(proof.seen * 1000).toLocaleString("ru", {dateStyle:"short", timeStyle:"short"});
    const last = `Последнее подтверждение: ${seen} (время устройства).`;
    const current = `На портале: ${label(active)}.`;
    node.textContent = proof.state === "confirmed"
      ? `Бот принял: ${label(proof.version)}. ${last}`
      : proof.state === "different"
        ? `${current} Бот пока подтвердил другой маршрут: ${label(proof.version)}. ${last}`
        : `${current} Подтверждение устарело. Последний известный маршрут: ${label(proof.version)}. ${last}`;
  }
  function syncReleaseControls() {
    if (!management) return;
    const inDialog = $("release-modal").open;
    const blocked = busy || !inDialog || releaseOutdated;
    $("release-history").disabled = blocked;
    $("release-inspect").disabled = blocked;
    $("release-copy").disabled = blocked;
    $("release-rollback").disabled = blocked || Number($("release-history").value) === managementState.active;
    $("release-publish").disabled = blocked || !management.ready || dirty ||
      !managementState.revision || !$("release-preview").textContent;
    if (monitored) $("runtime-refresh").disabled = busy || !inDialog;
  }
  async function refreshReceipt() {
    const result = await api(`managed/${management.key}/runtime`);
    management.ready = result.ready;
    releaseOutdated = result.active !== managementState.active;
    drawReceipt(result.receipt, result.active);
    if (releaseOutdated) {
      $("release-state").textContent = "Рабочая версия изменилась в другой вкладке. Обновите страницу.";
    } else {
      $("release-state").textContent = !result.ready
        ? "Сейчас бот не подтвердил поддержку публикации маршрута."
        : dirty || !managementState.revision ? "Сначала сохраните черновик."
          : "Можно опубликовать сохранённый черновик.";
    }
    return !releaseOutdated;
  }
  function drawReleaseState() {
    if (!management) return;
    releaseOutdated = false;
    const active = managementState.active;
    if (monitored) {
      $("live-routes").textContent = Object.entries(managementState.live_routes || {})
        .map(([meal, path]) => `${meal}: ${path}`).join("\n\n");
    }
    $("live-version").textContent = active ? `версия ${active} опубликована` : (monitored ? "встроенный порядок" : "встроенный ответ");
    if (!monitored && active) $("live-version").textContent = `версия ${active} работает`;
    const history = $("release-history");
    history.replaceChildren(option(monitored ? "Встроенный порядок" : "Встроенный ответ", "0"));
    for (const version of managementState.history) history.append(option(`Версия ${version}`, version));
    history.value = active ? String(active) : "0";
    $("release-rollback").disabled = true;
    $("archive-details").hidden = true;
    $("release-publish").disabled = true;
    $("release-state").textContent = !management.ready ?
      (monitored ? "Ждём, пока Food_Porn подтвердит поддержку этого сценария." : "Рабочий бот ещё не подключён.") :
      !managementState.revision || dirty ? "Сначала сохраните черновик." :
      (monitored ? "Готово к публикации. Рабочий сценарий не изменён." : "Рабочий ответ не изменён.");
  }
  if (management) {
    $("release-settings").addEventListener("click", () => perform(async () => {
      drawReleaseState();
      $("release-modal").showModal();
      $("release-preview").textContent = "";
      syncReleaseControls();
      if (monitored) {
        $("release-changes").textContent = "Сохраните черновик, чтобы увидеть разницу.";
        $("runtime-proof").textContent = "Проверяем последнее подтверждение…";
        if (!(await refreshReceipt())) return;
      }
      if (!managementState.revision || dirty) return;
      const result = await api(`managed/${management.key}/preview`, "POST",
        {canvas:managementState.canvas, revision:managementState.revision});
      $("release-preview").textContent = result.reply;
      if (monitored) {
        $("release-changes").textContent = (result.changes || []).map(
          (change) => `${change.meal}\nБыло: ${change.before}\nСтанет: ${change.after}`
        ).join("\n\n") || "Сценарий не меняется.";
      }
    }));
    const switchVersion = (version) => perform(async () => {
      if (releaseOutdated || (version === null && (dirty || !management.ready))) return;
      if (!window.confirm(version === null ? (storefront ? "Применить порядок кнопок при следующих открытиях главного меню?" : foodSteps ? "Применить сценарий к новым меню в Food_Porn?" :
          "Применить этот ответ к новым заявкам в рабочем Telegram-боте?") :
          (storefront ? "Восстановить порядок кнопок главного меню?" : foodSteps ? "Восстановить маршрут для новых меню? Начатые заказы не изменятся." :
            "Восстановить выбранную рабочую версию для новых заявок?"))) return;
      managementState = await api(`managed/${management.key}/release`, "POST",
        {revision:managementState.revision, confirm:true, version});
      $("release-modal").close(); drawReleaseState();
      notice(version === null ? (monitored ? "Сценарий опубликован. Подтверждение бота видно в окне «Выпуск и откат»." :
        "Подтверждение опубликовано. Оно применяется к новым заявкам.") :
        "Рабочая версия восстановлена. Черновик не изменён.");
    });
    if (monitored) $("runtime-refresh").addEventListener("click", () => perform(refreshReceipt));
    $("release-history").addEventListener("change", () => {
      $("archive-details").hidden = true;
      syncReleaseControls();
    });
    async function inspectVersion(asDraft) {
      const version = Number($("release-history").value);
      if (asDraft && dirty && !window.confirm("Заменить несохранённые правки выбранной версией?")) return;
      const result = await api(`managed/${management.key}/versions/${version}`);
      if (Number($("release-history").value) !== version || !$("release-modal").open) return;
      if (asDraft) {
        $("release-modal").close();
        setCanvas(result.canvas, null);
        markEdited();
        notice("Версия открыта для редактирования. Рабочий сценарий не изменён.");
        return;
      }
      $("archive-title").textContent = version ? `Версия ${version} · без применения` : "Встроенный сценарий";
      $("archive-preview").textContent = result.preview;
      $("archive-details").hidden = false;
    }
    $("release-inspect").addEventListener("click", () => perform(() => inspectVersion(false)));
    $("release-copy").addEventListener("click", () => perform(() => inspectVersion(true)));
    $("release-publish").addEventListener("click", () => switchVersion(null));
    $("release-rollback").addEventListener("click", () => {
      const version = Number($("release-history").value);
      if (Number.isSafeInteger(version) && version >= 0 && version !== managementState.active) switchVersion(version);
    });
  }
  setCanvas(example, null);
  if (foodSteps) {
    const moveToBranch = () => {
      camera.scale = mobile() ? .76 : Math.max(.67, camera.scale);
      const focus = find(find("meal").links[routePort()]);
      camera.x = 26 - focus.x * camera.scale;
      camera.y = 82 - focus.y * camera.scale;
      paintCamera();
    };
    $("meal-route").addEventListener("change", (event) => {
      routeMeal = event.target.value;
      trace = mealTraces?.[routeMeal] || [];
      selection = null; arm = null;
      moveToBranch(); render();
      notice(routeMeal === "breakfast" ? "Настройки завтрака." : "Настройки ужина.");
    });
    $("dish-entry").addEventListener("change", (event) => {
      lane("dishes").value = event.target.value;
      markEdited(); render(); notice("Первый шаг выбора блюд изменён для этой ветки.");
    });
    function reorder(controlId, source, port, left, right, next) {
      $(controlId).addEventListener("change", (event) => {
        const first = event.target.value, second = first === left ? right : left;
        const a = lane(first), b = lane(second);
        if (a.x > b.x) [a.x, b.x] = [b.x, a.x];
        source().links[port()] = a.id;
        a.links.next = b.id;
        b.links.next = lane(next).id;
        markEdited(); render(); notice("Порядок ветки изменён. Сохраните и прогоните обе ветки.");
      });
    }
    ["mood", "appearance"].forEach((step) => {
      $("include-" + step).addEventListener("change", (event) => {
        const steps = menuBranchOrder().filter((key) => key !== step);
        if (event.target.checked) {
          steps.splice(steps.indexOf("dishes"), 0, step);
          canvas.blocks.push({id: routePrefix() + step, kind: "operation", value: step, x: 0, y: 0, links: {}});
        } else {
          canvas.blocks = canvas.blocks.filter((block) => block.id !== routePrefix() + step);
          if (selection === routePrefix() + step) selection = null;
        }
        wireMenuBranch(steps);
      });
    });
    $("menu-intro").addEventListener("change", (event) => {
      const kind = event.target.value, id = routePrefix() + "intro";
      const steps = menuBranchOrder().filter((key) => key !== "intro");
      canvas.blocks = canvas.blocks.filter((block) => block.id !== id);
      if (kind) {
        const value = kind === "menu_file" ? "Скачать пример меню" : "Соберите своё меню. Начнём!";
        canvas.blocks.push({id, kind, value, x: 0, y: 0, links: {}});
        steps.unshift("intro");
      } else if (selection === id) selection = null;
      wireMenuBranch(steps);
    });
    $("intro-text").addEventListener("input", (event) => {
      if (!lane("intro")) return;
      lane("intro").value = event.target.value;
      markEdited();
    });
    $("intro-text").addEventListener("blur", render);
    $("menu-order").addEventListener("change", (event) => {
      const order = menuBranchOrder(), start = order[0] === "intro" ? 1 : 0;
      const first = event.target.value;
      order.splice(start, 2, first, first === "mood" ? "appearance" : "mood");
      wireMenuBranch(order);
    });
    reorder("photo-order", () => lane("dishes"), () => "next", "cover", "spread", "review");
  }
  if (management) drawReleaseState();
  else refreshDrafts().catch((error) => notice(error.message));
})();
