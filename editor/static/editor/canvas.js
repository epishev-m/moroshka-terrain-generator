// Поведение холста перенесено из mockups/editor.html.

import { setupPicker } from "../library/picker.js";
import { draw, placement } from "./preview.js";

const board = document.getElementById("board");
const world = document.getElementById("world");
const wires = document.getElementById("wires");
const nodesLayer = document.getElementById("nodes");
const menu = document.getElementById("flow-menu");
const toastBox = document.getElementById("flow-toast");
const saveState = document.getElementById("save-state");

const PORT_Y = 23;
const SAVE_DELAY = 400;
const RETRY_DELAY = 3000;

const TYPES = {
  start: {
    title: "Старт",
    input: false,
    output: true,
    params: () => ({ name: "Старт" }),
    label: (node) => node.params.name,
    actions: (node) => [["Переименовать", () => renameStart(node)]],
  },
  result: {
    title: "Результат",
    input: true,
    output: false,
    params: () => ({}),
  },
  model: {
    title: "Модель",
    input: true,
    output: true,
    params: () => ({ model_id: null, position: [0, 0, 0], rotation: [0, 0, 0] }),
    parts: (node) => modelParts(node),
    body: (node) => modelBody(node),
    created: (node) => element(node).querySelector("[data-pick-open]").click(),
  },
};

const graph = JSON.parse(document.getElementById("flow-graph").textContent);
graph.nodes ??= [];
graph.view ??= null;
const catalog = JSON.parse(document.getElementById("flow-catalog").textContent);

let view = graph.view ?? { x: 0, y: 0, scale: 1 };
let drag = null;
let toastTimer;

const esc = (text) => String(text ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll('"', "&quot;");
const newId = () => crypto.randomUUID().replaceAll("-", "");
const find = (id) => graph.nodes.find((node) => node.id === id);
const element = (node) => [...nodesLayer.children].find((el) => el.dataset.id === node.id);
const owner = (el) => find(el.closest(".node")?.dataset.id);
const label = (node) => TYPES[node.type].label?.(node) ?? TYPES[node.type].title;

function toast(message) {
  clearTimeout(toastTimer);
  toastBox.textContent = message;
  toastBox.hidden = false;
  toastTimer = setTimeout(() => (toastBox.hidden = true), 3300);
}

let saveTimer;
let sending = false;
let dirty = false;

function showSaveState(text, failed = false) {
  saveState.textContent = text;
  saveState.classList.toggle("failed", failed);
}

function post() {
  return fetch(board.dataset.saveUrl, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRFToken": board.dataset.csrf },
    body: JSON.stringify(graph),
    keepalive: true,
  });
}

async function send() {
  clearTimeout(saveTimer);
  if (sending || !dirty) return;
  sending = true;
  dirty = false;
  let retry = false;
  try {
    const response = await post();
    if (response.ok) {
      if (!dirty) showSaveState("✓ Сохранено");
    } else {
      const reason = (await response.json().catch(() => null))?.error;
      showSaveState("Не сохранено" + (reason ? " · " + reason : ""), true);
    }
  } catch {
    retry = true;
    showSaveState("Не сохранено · Нет связи с сервером", true);
  }
  sending = false;
  if (retry) {
    dirty = true;
    saveTimer = setTimeout(send, RETRY_DELAY);
  } else if (dirty) send();
}

function save() {
  graph.view = view;
  dirty = true;
  showSaveState("Сохранение…");
  clearTimeout(saveTimer);
  saveTimer = setTimeout(send, SAVE_DELAY);
}

addEventListener("pagehide", () => {
  if (dirty) post();
});

function downstream(node) {
  const ids = new Set([node.id]);
  for (const id of ids) for (const child of graph.nodes) if (child.input === id) ids.add(child.id);
  return ids;
}

function chainParts(node) {
  const parts = [];
  for (let step = node; step; step = find(step.input)) parts.unshift(...(TYPES[step.type].parts?.(step) ?? []));
  return parts;
}

function thumb(node) {
  if (!chainParts(node).length) return "";
  return '<div class="art"><canvas width="496" height="250" role="img" aria-label="Предварительный вид"></canvas></div>';
}

function drawThumbs() {
  for (const canvas of nodesLayer.querySelectorAll(".art canvas")) draw(canvas, chainParts(owner(canvas)));
}

function vector(node, key, title) {
  const inputs = ["X", "Y", "Z"].map(
    (axis, i) =>
      `<label>${axis}<input type="number" step="any" data-set="${key}.${i}" value="${node.params[key][i]}"></label>`,
  );
  return `<div class="vector" role="group" aria-label="${title}"><span>${title}</span><div>${inputs.join("")}</div></div>`;
}

const placementFields = (node) => vector(node, "position", "Положение, мм") + vector(node, "rotation", "Поворот, °");

function modelParts(node) {
  const model = catalog.models[node.params.model_id];
  return model ? [{ url: model.url, matrix: placement(node.params.position, node.params.rotation) }] : [];
}

function modelBody(node) {
  const model = catalog.models[node.params.model_id];
  const lost = node.params.model_id !== null && !model;
  const note = model ? "" : `<p class="muted">${lost ? "Модель удалена из каталога. Выберите заново." : "Выберите модель из каталога."}</p>`;
  return `${thumb(node)}<div class="pad">${note}<div class="field"><span>Модель</span>
<button type="button" data-pick-open="${esc(node.id)}">${esc(model?.name ?? "Выбрать")} ▾</button></div>${placementFields(node)}</div>`;
}

function card(node) {
  const type = TYPES[node.type];
  const inPort = type.input
    ? `<button type="button" class="port in" title="${node.input ? "Отключить" : "Вход"}"></button>`
    : "";
  const outPort = type.output ? '<button type="button" class="port out" title="Потянуть связь"></button>' : "";
  return `<article class="node ${node.type}" data-id="${esc(node.id)}" style="left:${node.x}px;top:${node.y}px">
${inPort}${outPort}<div class="head"><span>${esc(label(node))}</span><button type="button" data-act="more" title="Меню ноды" aria-label="Меню ноды">···</button></div>${type.body?.(node) ?? ""}</article>`;
}

function paint() {
  nodesLayer.innerHTML = graph.nodes.map(card).join("");
  transform();
  lines();
  drawThumbs();
}

function changed() {
  paint();
  save();
}

function transform() {
  world.style.transform = `translate(${view.x}px,${view.y}px) scale(${view.scale})`;
  board.style.backgroundPosition = `${view.x}px ${view.y}px`;
  document.getElementById("zoom-percent").textContent = Math.round(view.scale * 100) + "%";
}

function fit() {
  if (!graph.nodes.length) return;
  const boxes = graph.nodes.map((node) => {
    const el = element(node);
    return [node.x, node.y, node.x + el.offsetWidth, node.y + el.offsetHeight];
  });
  const x = Math.min(...boxes.map((b) => b[0]));
  const y = Math.min(...boxes.map((b) => b[1]));
  const w = Math.max(...boxes.map((b) => b[2])) - x;
  const h = Math.max(...boxes.map((b) => b[3])) - y;
  const scale = Math.max(0.15, Math.min(1, (board.clientWidth - 60) / w, (board.clientHeight - 120) / h));
  view = { x: (board.clientWidth - w * scale) / 2 - x * scale, y: (board.clientHeight - h * scale) / 2 - y * scale, scale };
  transform();
  save();
}

function point(event) {
  const rect = board.getBoundingClientRect();
  return [event.clientX - rect.left, event.clientY - rect.top];
}

const local = ([x, y]) => [(x - view.x) / view.scale, (y - view.y) / view.scale];

function zoom(factor, at = [board.clientWidth / 2, board.clientHeight / 2]) {
  const anchor = local(at);
  const scale = Math.max(0.12, Math.min(2, view.scale * factor));
  view = { x: at[0] - anchor[0] * scale, y: at[1] - anchor[1] * scale, scale };
  transform();
  save();
}

function center(el) {
  const rect = el.getBoundingClientRect();
  return local(point({ clientX: rect.left + rect.width / 2, clientY: rect.top + rect.height / 2 }));
}

function wire([x, y], [u, v], attrs, hint = "") {
  const dx = Math.max(60, Math.abs(u - x) * 0.48);
  return `<path ${attrs} d="M${x} ${y} C${x + dx} ${y} ${u - dx} ${v} ${u} ${v}">${hint}</path>`;
}

function lines(draft = "") {
  let markup = "";
  for (const node of graph.nodes) {
    const source = node.input && find(node.input);
    if (!source) continue;
    const from = element(source).querySelector(".out");
    const to = element(node).querySelector(".in");
    markup += wire(center(from), center(to), `data-dest="${esc(node.id)}"`, "<title>Нажмите, чтобы отключить</title>");
  }
  wires.innerHTML = markup + draft;
}

function popup(event, options) {
  menu.replaceChildren(
    ...options.map(([text, action]) => {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = text;
      button.onclick = () => {
        menu.hidden = true;
        action();
      };
      return button;
    }),
  );
  menu.hidden = false;
  menu.style.left = Math.max(0, Math.min(event.clientX, innerWidth - menu.offsetWidth - 5)) + "px";
  menu.style.top = Math.max(0, Math.min(event.clientY, innerHeight - menu.offsetHeight - 5)) + "px";
}

function reveal(node) {
  const b = board.getBoundingClientRect();
  const r = element(node).getBoundingClientRect();
  view.x += Math.max(b.left + 20 - r.left, Math.min(0, b.right - 20 - r.right));
  view.y += Math.max(b.top + 20 - r.top, Math.min(0, b.bottom - 30 - r.bottom));
  transform();
  save();
}

function createMenu(event, portEl) {
  const at = local(point(event));
  const fromOutput = portEl?.classList.contains("out");
  const kinds = Object.keys(TYPES).filter((kind) => !portEl || (fromOutput ? TYPES[kind].input : TYPES[kind].output));
  const insert = (kind) => {
    const node = {
      id: newId(),
      type: kind,
      x: at[0] - (portEl && !fromOutput ? 260 : 0),
      y: at[1] - PORT_Y,
      input: null,
      params: TYPES[kind].params(),
    };
    graph.nodes.push(node);
    if (portEl) {
      const other = owner(portEl);
      if (fromOutput) node.input = other.id;
      else other.input = node.id;
    }
    changed();
    reveal(node);
    TYPES[kind].created?.(node);
  };
  popup(event, kinds.map((kind) => [TYPES[kind].title, () => insert(kind)]));
}

function connect(source, target) {
  if (downstream(target).has(source.id)) return toast("Циклическая связь");
  target.input = source.id;
  changed();
}

function disconnect(node) {
  node.input = null;
  changed();
}

function remove(node) {
  for (const other of graph.nodes) if (other.input === node.id) other.input = null;
  graph.nodes = graph.nodes.filter((other) => other !== node);
  changed();
}

function renameStart(node) {
  const name = prompt("Имя старта", node.params.name)?.trim();
  if (!name) return;
  node.params.name = name;
  changed();
}

function nodeMenu(node, event) {
  popup(event, [...(TYPES[node.type].actions?.(node) ?? []), ["Удалить", () => remove(node)]]);
}

board.addEventListener("pointerdown", (event) => {
  if (event.button !== 0) return;
  const target = event.target;
  const portEl = target.closest(".port");
  if (portEl) {
    event.preventDefault();
    const out = portEl.classList.contains("out");
    drag = { portEl, out };
    board.classList.add("connecting");
    for (const other of board.querySelectorAll(".port")) {
      if (other.classList.contains("out") !== out) other.classList.add("match");
    }
    return;
  }
  if (target.closest("button, input, select, label, path")) return;
  const node = owner(target);
  if (node && !target.closest(".head")) return;
  drag = { node, from: point(event), origin: node ? [node.x, node.y] : [view.x, view.y] };
});

document.addEventListener("pointerdown", (event) => {
  if (!menu.contains(event.target)) menu.hidden = true;
});

document.addEventListener("pointermove", (event) => {
  if (!drag) return;
  const at = point(event);
  if (drag.portEl) {
    const a = center(drag.portEl);
    const b = local(at);
    lines(drag.out ? wire(a, b, 'class="draft"') : wire(b, a, 'class="draft"'));
    return;
  }
  const k = drag.node ? view.scale : 1;
  const x = drag.origin[0] + (at[0] - drag.from[0]) / k;
  const y = drag.origin[1] + (at[1] - drag.from[1]) / k;
  drag.moved = true;
  if (drag.node) {
    Object.assign(drag.node, { x, y });
    Object.assign(element(drag.node).style, { left: x + "px", top: y + "px" });
    lines();
  } else {
    view = { ...view, x, y };
    transform();
  }
});

document.addEventListener("pointerup", (event) => {
  if (!drag) return;
  const { portEl, out, moved } = drag;
  drag = null;
  if (!portEl) {
    if (moved) save();
    return;
  }
  board.classList.remove("connecting");
  for (const el of board.querySelectorAll(".match")) el.classList.remove("match");
  lines();
  const target = document.elementFromPoint(event.clientX, event.clientY)?.closest(".port");
  if (target === portEl) {
    const node = owner(portEl);
    if (!out && node.input) disconnect(node);
    else createMenu({ clientX: event.clientX + (out ? 64 : -64), clientY: event.clientY }, portEl);
    return;
  }
  if (!target) return createMenu(event, portEl);
  if (out === target.classList.contains("out")) return toast("Соедините выход со входом");
  connect(owner(out ? portEl : target), owner(out ? target : portEl));
});

board.addEventListener("contextmenu", (event) => {
  event.preventDefault();
  if (!event.target.closest(".node, button")) createMenu(event);
});

board.addEventListener(
  "wheel",
  (event) => {
    event.preventDefault();
    zoom(event.deltaY > 0 ? 0.9 : 1.11, point(event));
  },
  { passive: false },
);

board.addEventListener("click", (event) => {
  const path = event.target.closest("path[data-dest]");
  if (path) return disconnect(find(path.dataset.dest));
  const button = event.target.closest("button");
  if (!button) return;
  if (button.dataset.zoom) return zoom(+button.dataset.zoom);
  if (button.id === "fit") return fit();
  if (button.dataset.act === "more") nodeMenu(owner(button), event);
});

board.addEventListener("input", (event) => {
  const key = event.target.dataset.set;
  const value = event.target.valueAsNumber;
  if (!key || !Number.isFinite(value)) return;
  const [name, index] = key.split(".");
  owner(event.target).params[name][index] = value;
  drawThumbs();
  save();
});

// Пустое или недописанное число в граф не попадает: поле возвращается к сохранённому значению.
board.addEventListener("change", (event) => {
  const key = event.target.dataset.set;
  if (!key) return;
  const [name, index] = key.split(".");
  event.target.value = owner(event.target).params[name][index];
});

setupPicker((nodeId, modelId, url, name) => {
  const node = find(nodeId);
  if (!node) return;
  catalog.models[modelId] = { name, url };
  node.params.model_id = Number(modelId);
  changed();
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") menu.hidden = true;
});

addEventListener("resize", () => lines());

paint();
if (!graph.view) fit();
