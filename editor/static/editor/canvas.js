// Поведение холста перенесено из mockups/editor.html.

import { setupPicker } from "../library/picker.js";
import { draw, placement, snapshot } from "./preview.js";
import { openStep, refreshStep } from "./step-view.js";

const board = document.getElementById("board");
const world = document.getElementById("world");
const wires = document.getElementById("wires");
const nodesLayer = document.getElementById("nodes");
const menu = document.getElementById("flow-menu");
const toastBox = document.getElementById("flow-toast");
const saveState = document.getElementById("save-state");

const PORT_Y = 42;
const SAVE_DELAY = 400;
const RETRY_DELAY = 3000;
const HISTORY_LIMIT = 60;
const COPY_GAP = 55;
const MIN_WIDTH = 150;
const MAX_WIDTH = 640;
const MIN_HEIGHT = 120;

const PLACEMENT_BLOCKS = [
  { key: "pos", title: "Положение", row: true, body: (node) => vector(node, "position") },
  { key: "rot", title: "Поворот", row: true, body: (node) => vector(node, "rotation") },
];

// Вид данных на портах, как в editor/services.py: связь подбирается по данным, а не по типу ноды.
const MODEL_DATA = "model";
const COMPONENT_DATA = "component";
// Начало цепочки: пустая рабочая копия, а не модель.
const START_DATA = "start";
const CHAIN = [START_DATA, MODEL_DATA, COMPONENT_DATA];

const resultNode = {
  input: CHAIN,
  output: MODEL_DATA,
  params: () => ({}),
  folds: true,
  body: (node) => thumb(node) + resultBody(node),
  copied: (params) => {
    delete params.saved_model;
    delete params.saved_product;
  },
};

const TYPES = {
  start: {
    title: "Старт",
    input: null,
    output: START_DATA,
    params: () => ({ name: "Старт" }),
    label: (node) => node.params.name,
    actions: (node) => [["Переименовать", () => renameStart(node)]],
    copied: (params) => (params.name += " 2"),
  },
  result: { ...resultNode, title: "Создать модель" },
  product_result: { ...resultNode, title: "Создать изделие" },
  model: {
    title: "Модель",
    input: CHAIN,
    output: MODEL_DATA,
    params: () => ({ model_id: null, position: [0, 0, 0], rotation: [0, 0, 0] }),
    links: { model_id: [MODEL_DATA] },
    folds: true,
    parts: (node) => modelParts(node),
    body: (node) => modelBody(node),
    blocks: PLACEMENT_BLOCKS,
    created: (node) => element(node).querySelector("[data-pick-open]")?.click(),
  },
  component: {
    title: "Компонент",
    input: CHAIN,
    output: COMPONENT_DATA,
    params: () => ({ component_id: null, cut: "component", cut_model_id: null, position: [0, 0, 0], rotation: [0, 0, 0] }),
    links: { component_id: [COMPONENT_DATA], base_model_id: [MODEL_DATA], cut_model_id: [MODEL_DATA] },
    folds: true,
    parts: (node) => componentParts(node),
    ghost: (node) => componentGhost(node),
    body: (node) => componentBody(node),
    blocks: PLACEMENT_BLOCKS,
    created: (node) => element(node).querySelector("[data-component-open]")?.click(),
  },
  chamfer: {
    title: "Фаска снизу",
    input: [MODEL_DATA, COMPONENT_DATA],
    output: MODEL_DATA,
    params: () => ({ size: 0.5 }),
    folds: true,
    // Своей геометрии в превью нет, но пустой список включает параметры в подпись шага.
    parts: () => [],
    modify: (node, parts) =>
      parts.map((part) => ({ ...part, chamfers: [...(part.chamfers ?? []), { id: node.id, size: node.params.size, matrix: ORIGIN }] })),
    body: (node) =>
      thumb(node) +
      `<label class="field"><span>Размер, мм</span><input type="text" inputmode="decimal" data-set="size" data-positive value="${node.params.size}"></label>`,
  },
  mount_holes: {
    title: "Крепёжные отверстия",
    input: [MODEL_DATA, COMPONENT_DATA],
    output: MODEL_DATA,
    params: () => ({ per_side: 2, model_id: null }),
    links: { model_id: [MODEL_DATA] },
    linkTitles: { model_id: "Вырез" },
    folds: true,
    parts: () => [],
    ghost: (node) => socketGhost(node),
    body: (node) =>
      thumb(node) +
      `<label class="field"><span>Кол-во</span><input type="text" inputmode="numeric" data-set="per_side" data-positive data-integer value="${node.params.per_side}"></label>` +
      modelField(node, "Вырез"),
    created: (node) => element(node).querySelector("[data-pick-open]")?.click(),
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
      htmx.trigger(statesBox, "refresh");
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
  for (const id of ids) {
    for (const child of graph.nodes) {
      if (child.input === id || Object.values(child.links ?? {}).some((link) => link.node === id)) ids.add(child.id);
    }
  }
  return ids;
}

// Невычтенный вырез показывает только сама нода и только поверх предыдущего шага.
function chainParts(node, last = true) {
  const source = find(node.input);
  const prior = source ? chainParts(source, false) : [];
  const own = TYPES[node.type].parts?.(node) ?? [];
  const ghost = last && prior.length ? (TYPES[node.type].ghost?.(node) ?? []) : [];
  const parts = [...prior, ...own];
  return [...(TYPES[node.type].modify?.(node, parts) ?? parts), ...ghost];
}

// Состояния расчёта приходят с сервера и в граф не входят.
const statesBox = document.getElementById("flow-states");
const STATE_TEXTS = { running: "Расчёт…", actual: "Рассчитано", stale: "Требуется пересчёт", blocked: "Заблокировано ошибкой входа" };
const ORIGIN = placement([0, 0, 0], [0, 0, 0]);
let states = {};
let calculated = {};

// Всё, от чего зависит геометрия ноды: по отличию от снимка нода устаревает сразу, до ответа сервера.
function signature(node) {
  const steps = [];
  for (let step = node; step; step = find(step.input)) {
    const links = Object.keys(step.links ?? {}).map((key) => {
      const found = origin(step, key);
      return [key, found.node ? signature(found.node) : found.model];
    });
    steps.push([TYPES[step.type].parts ? [step.type, step.params] : step.type, links]);
  }
  return JSON.stringify(steps);
}

function readStates() {
  states = JSON.parse(document.getElementById("flow-states-data").textContent);
  // Ответ на несохранённый граф описывает прежние параметры: снимок остаётся прежним.
  if (!dirty && !sending) calculated = Object.fromEntries(graph.nodes.map((node) => [node.id, signature(node)]));
  showStates();
  syncCatalog();
}

function status(node) {
  const state = states[node.id] ?? { state: "preview" };
  const settled = ["actual", "error", "blocked"].includes(state.state);
  return settled && calculated[node.id] !== signature(node) ? { state: "stale" } : state;
}

function resultParts(node) {
  const state = status(node);
  if (state.state !== "actual") return chainParts(node);
  return state.url ? [{ url: state.url, matrix: ORIGIN }] : [];
}

function thumbnailParts(node) {
  return node.type === "component" ? componentParts(node) : resultParts(node);
}

function thumbnailKind(node) {
  if (node.type === "component") return "base";
  return status(node).state === "actual" ? "actual" : "preview";
}

function thumb(node) {
  const kind = thumbnailKind(node);
  const title = kind === "base" ? "Модель основы" : kind === "actual" ? "Рассчитанная геометрия" : "Предварительный вид";
  return `<div class="art" data-kind="${kind}"><canvas width="496" height="250" role="img" aria-label="${title}"></canvas><button type="button" data-act="view" title="Открыть просмотр" aria-label="Открыть просмотр">⛶</button></div>`;
}

function stepSide(node, last) {
  if (!node) return { parts: [], exact: false };
  const exact = status(node).state === "actual";
  return { parts: exact ? resultParts(node) : chainParts(node, last), exact };
}

// Окно читает шаг заново при каждом обновлении состояний: расчёт может закончиться, пока оно открыто.
function viewStep({ id }) {
  openStep(() => {
    const node = find(id);
    return node && { title: label(node), parts: thumbnailParts(node), kind: thumbnailKind(node) };
  });
}

function drawThumbs(scope = nodesLayer) {
  for (const canvas of scope.querySelectorAll(".art canvas")) {
    // Буфер повторяет размер на экране, иначе при смене ширины ноды картинка растягивается.
    const width = Math.round(canvas.clientWidth * 2);
    const height = Math.round(canvas.clientHeight * 2);
    if (width && height && (canvas.width !== width || canvas.height !== height)) Object.assign(canvas, { width, height });
    draw(canvas, thumbnailParts(owner(canvas)));
  }
}

function displayedStatus(node) {
  const current = status(node);
  if (current.state === "running") return current;
  if (["result", "product_result"].includes(node.type) && !node.params.model_name?.trim()) {
    return { state: "error", error: node.type === "product_result" ? "Укажите название изделия." : "Укажите название модели." };
  }
  const error = publicationError(node);
  if (error) return { state: "error", error };
  if (node.type === "product_result" && current.state === "actual") {
    const input = find(node.input);
    if (input?.type === "result" && publicationError(input)) {
      return { state: "error", error: "Не удалось сохранить модель." };
    }
  }
  return current;
}

function headClass(node) {
  return TYPES[node.type].folds ? `head state-${displayedStatus(node).state}` : "head";
}

function footer(node) {
  const state = displayedStatus(node);
  const text =
    state.state === "error"
      ? state.error
      : state.state === "preview"
        ? chainParts(node).length
          ? "Требуется пересчёт"
          : "Ожидает настройки"
        : STATE_TEXTS[state.state] + (state.empty ? " · геометрии нет" : "");
  const link = state.state === "error" && state.link ? ` <a href="${esc(state.link)}" target="_blank">Открыть компонент</a>` : "";
  return `<footer class="${esc(state.state)}">● ${esc(text)}${link}</footer>`;
}

// Карточки не перерисовываются целиком: опрос не должен сбивать ввод и перетаскивание.
function showStates() {
  for (const node of graph.nodes) {
    const el = element(node);
    const head = el?.querySelector(".head");
    if (!head) continue;
    head.className = headClass(node);
    const old = el.querySelector("footer");
    if (!old) continue;
    old.outerHTML = footer(node);
    const pad = el.querySelector(".pad");
    const art = pad.querySelector(".art");
    if (art && art.dataset.kind !== thumbnailKind(node)) art.outerHTML = thumb(node);

  }
  lines();
  drawThumbs();
  refreshStep();
}

statesBox.addEventListener("htmx:afterSwap", readStates);

// Расчёт идёт по сохранённому графу, поэтому запуск ждёт автосохранения.
const runButton = document.getElementById("run");

async function saved(refusal = "Граф не сохранён, запуск невозможен") {
  clearTimeout(saveTimer);
  while ((dirty || sending) && !saveState.classList.contains("failed")) {
    await send();
    if (sending) await new Promise((resolve) => setTimeout(resolve, 50));
  }
  if (!dirty && !saveState.classList.contains("failed")) return true;
  toast(refusal);
  return false;
}

runButton.addEventListener("htmx:confirm", async (event) => {
  event.preventDefault();
  if (await saved()) event.detail.issueRequest(true);
});

document.body.addEventListener("run-refused", () => toast("Расчёт уже идёт. Дождитесь его окончания"));

async function runStart(node) {
  if (!(await saved())) return;
  htmx.ajax("POST", runButton.getAttribute("hx-post"), {
    target: "#flow-states",
    values: { start: node.id },
    headers: { "X-CSRFToken": board.dataset.csrf },
  });
}

const published = new Map();
const publishing = new Set();
const publicationErrors = new Map();

function publicationError(node) {
  const failure = publicationErrors.get(node.id);
  return failure && failure.key === publishKey(node) ? failure.message : null;
}

function publishKey(node) {
  const state = status(node);
  const name = node.params.model_name;
  const input = node.type === "product_result" ? find(node.input) : null;
  const modelSource = input?.type === "result" && input.params.model_name?.trim() ? input.id : null;
  return state.state === "actual" && !state.empty && name?.trim()
    ? JSON.stringify([state.url, name, node.params.model_description ?? "", modelSource])
    : null;
}

function syncCatalog() {
  if (dirty || sending) return;
  for (const node of graph.nodes) {
    if (!["result", "product_result"].includes(node.type)) continue;
    const input = node.type === "product_result" ? find(node.input) : null;
    const inputKey = input?.type === "result" ? publishKey(input) : null;
    if (inputKey && published.get(input.id) !== inputKey) continue;
    const key = publishKey(node);
    if (key && key !== published.get(node.id) && !publishing.has(node.id)) publish(node, key);
  }
}

function resultBody(node) {
  const { model_name, model_description } = node.params;
  const text = (key, title, value, limit) =>
    `<label class="field"><span>${title}</span><input type="text" data-text="${key}" value="${esc(value)}"${limit ? ` maxlength="${limit}"` : ""}></label>`;
  return `${text("model_name", "Название", model_name, 200)}${text("model_description", "Описание", model_description)}`;
}

// Ссылка на сохранённую модель не шаг истории: отмена и повтор её не снимают.
function keepSaved(nodeId, modelId) {
  const mark = (snapshot) =>
    JSON.stringify(JSON.parse(snapshot).map((node) => (node.id === nodeId ? { ...node, params: { ...node.params, saved_model: modelId } } : node)));
  for (const stack of [undo, redo]) stack.splice(0, stack.length, ...stack.map(mark));
  settled = JSON.stringify(graph.nodes);
}

async function publish(node, key) {
  publishing.add(node.id);
  try {
    const data = new FormData();
    data.set("result_url", status(node).url);
    if (node.type === "result") {
      data.set("preview", await snapshot(resultParts(node)), "preview.png");
    }
    if (dirty || sending || find(node.id) !== node || publishKey(node) !== key) return;
    const response = await fetch(board.dataset.resultUrl.replace("NODE", node.id), {
      method: "POST",
      headers: { "X-CSRFToken": board.dataset.csrf },
      body: data,
    });
    const answer = await response.json();
    if (!response.ok) throw new Error(answer.error);
    const current = find(node.id);
    if (!current) return;
    published.set(node.id, key);
    publicationErrors.delete(node.id);
    if (node.type === "result") {
      current.params.saved_model = answer.model.id;
      keepSaved(current.id, answer.model.id);
    }
    showStates();
  } catch (error) {
    const current = find(node.id);
    if (current && publishKey(current) === key) {
      publicationErrors.set(node.id, { key, message: error.message || "Не удалось сохранить результат в каталог" });
      showStates();
    }
    setTimeout(syncCatalog, RETRY_DELAY);
    return;
  } finally {
    publishing.delete(node.id);
  }
  syncCatalog();
}

function vector(node, key) {
  const inputs = ["X", "Y", "Z"].map(
    (axis, i) =>
      `<label><i>${axis}</i><input type="text" inputmode="decimal" data-set="${key}.${i}" value="${(node.params[key]?.[i] ?? 0)}"></label>`,
  );
  return `<div class="xyz">${inputs.join("")}</div>`;
}

function modelParts(node) {
  if (linkedSource(node, "model_id")) return linkedParts(node, "model_id");
  const model = catalog.models[node.params.model_id];
  return model ? [{ url: model.url, matrix: placement(node.params.position, node.params.rotation) }] : [];
}

// Связь параметра: { node } — выход ноды, { node, param } — выход параметра этой ноды.
// Выход параметра отдаёт значение параметра: модель каталога или то, что пришло на его вход.
function linkedSource(node, key) {
  return find(node.links?.[key]?.node) ?? null;
}

// Откуда параметр в итоге берёт модель: { node } — рабочая копия ноды, { model } — модель каталога или null.
function origin(node, key) {
  const link = node.links?.[key];
  const source = link && find(link.node);
  if (source && key === "component_id") return origin(source, "component_id");
  if (source) return link.param ? origin(source, link.param) : { node: source };
  if (key === "cut_model_id" && node.params.cut !== "model") return { model: null };
  return { model: node.params[key] };
}

function linkedParts(node, key, extra = {}) {
  const found = origin(node, key);
  const model = catalog.models[found.model];
  const parts = found.node ? stepSide(found.node, false).parts : model ? [{ url: model.url, matrix: ORIGIN }] : [];
  const move = placement(node.params.position, node.params.rotation);
  const moved = (matrix) => move.clone().multiply(matrix);
  return parts.map((part) => ({
    ...part,
    ...extra,
    matrix: moved(part.matrix),
    chamfers: part.chamfers?.map((chamfer) => ({ ...chamfer, matrix: moved(chamfer.matrix) })),
  }));
}

function link(source, target, key, param) {
  if (downstream(target).has(source.id)) return toast("Циклическая связь");
  target.links = { ...target.links, [key]: param ? { node: source.id, param } : { node: source.id } };
  target.params[key] = null;
  if (key === "cut_model_id") target.params.cut = "model";
  changed();
}

function unlink(node, key) {
  delete node.links[key];
  if (!Object.keys(node.links).length) delete node.links;
  if (key === "cut_model_id") node.params.cut = "component";
}

function paramPort(node, key) {
  const noun = key === "component_id" ? "компонент" : "модель";
  const title = linkedSource(node, key) ? "Отключить связь" : `Получить ${noun} с выхода другой ноды`;
  const into = `<button type="button" class="port param${linkedSource(node, key) ? " linked" : ""}" data-param="${key}" data-data="${TYPES[node.type].links[key].join(" ")}" title="${title}" aria-label="${title}"></button>`;
  const given = graph.nodes.some((other) => Object.values(other.links ?? {}).some((link) => link.node === node.id && link.param === key));
  const out = `<button type="button" class="port out param-out${given ? " linked" : ""}" data-param-out="${key}" data-data="${TYPES[node.type].links[key][0]}" title="Отдать ${noun} параметра" aria-label="Отдать ${noun} параметра"></button>`;
  return into + out;
}

function linkedPick(node, key) {
  const source = linkedSource(node, key);
  const field = key === "component_id" ? "Компонент" : "Модель";
  const name = node.links[key].param ? `${label(source)} · ${field}` : label(source);
  return `<div class="pick linked" title="${field} приходит по связи">← ${esc(name)}</div>`;
}

function modelBody(node) {
  return thumb(node) + modelField(node, "Модель");
}

function modelField(node, title) {
  const model = catalog.models[node.params.model_id];
  const lost = node.params.model_id !== null && !model;
  const note = lost ? `<p class="muted">Модель удалена из каталога. Выберите заново.</p>` : "";
  const clear = model ? `<button type="button" class="pick-clear" data-clear-param="model_id" aria-label="Сбросить модель" title="Сбросить">×</button>` : "";
  const pick = linkedSource(node, "model_id")
    ? linkedPick(node, "model_id")
    : `<div class="pick"><button type="button" data-pick-open="${esc(node.id)}" title="Выбрать модель">${esc(model?.name ?? "Выбрать")}</button>${clear}</div>`;
  return `${note}<div class="field">${paramPort(node, "model_id")}<span>${title}</span>${pick}</div>`;
}

// Копии выреза расставляет превью по габариту рабочей копии: нода передаёт только число гнёзд на стороне.
function socketGhost(node) {
  const found = origin(node, "model_id");
  const model = catalog.models[found.model];
  const parts = found.node ? stepSide(found.node, false).parts : model ? [{ url: model.url, matrix: ORIGIN }] : [];
  return parts.map(({ url, matrix }) => ({ url, matrix, ghost: true, sockets: node.params.per_side }));
}

function manualParts(node, role) {
  return linkedParts(node, role + "_model_id", { ghost: role === "cut" });
}

function componentId(node) {
  return origin(node, "component_id").model ?? null;
}

function componentParts(node) {
  const base = catalog.models[catalog.components[componentId(node)]?.base];
  return base ? [{ url: base.url, matrix: placement(node.params.position, node.params.rotation) }] : manualParts(node, "base");
}

function componentGhost(node) {
  const cutter = catalog.models[catalog.components[componentId(node)]?.cutter];
  return cutter ? [{ url: cutter.url, matrix: placement(node.params.position, node.params.rotation), ghost: true }] : manualParts(node, "cut");
}

function componentBody(node) {
  const component_id = componentId(node);
  const component = catalog.components[component_id];
  const selector = `<div class="field">${paramPort(node, "component_id")}<span>Компонент</span>${linkedSource(node, "component_id") ? linkedPick(node, "component_id") : `<div class="pick"><button data-component-open="${esc(node.id)}">${esc(catalog.components[component_id]?.name ?? "Выбрать")}</button>${component_id !== null ? '<button class="pick-clear" data-clear-param="component_id" aria-label="Сбросить компонент">×</button>' : ""}</div>`}</div>`;
  const missing = ["base", "cut"].filter(role => !component?.[role === "cut" ? "cutter" : "base"]);
  return thumb(node) + selector + missing.map(role => {
      const key = role + "_model_id";
      const model = catalog.models[node.params[key]];
      const pick = linkedSource(node, key) ? linkedPick(node, key) : `<div class="pick"><button data-pick-open="${esc(node.id)}:${role}">${esc(model?.name ?? "Выбрать")}</button>${model ? `<button class="pick-clear" data-clear-param="${key}" aria-label="Сбросить модель">×</button>` : ""}</div>`;
      return `<div class="field">${paramPort(node, key)}<span>${role === "base" ? "Основа" : "Вырез"}</span>${pick}</div>`;
  }).join("");
}

// Выбор компонента и модели выреза проверяет сервер: в граф попадает только принятый выбор.
async function chooseInstance(nodeId, change) {
  const query = new URLSearchParams({ component_id: change.component_id, cut: "component" });
  let response;
  try {
    response = await fetch(`${board.dataset.instanceUrl}?${query}`);
  } catch {
    return toast("Нет связи с сервером");
  }
  const answer = await response.json().catch(() => null);
  if (!response.ok || !answer) return toast(answer?.error ?? "Выбор не принят");
  const node = find(nodeId);
  if (!node) return;
  Object.assign(catalog.models, answer.models);
  Object.assign(catalog.components, answer.components);
  Object.assign(node.params, change);
  changed();
}

const blocks = (node) => TYPES[node.type].blocks ?? [];

function content(node) {
  const shown = blocks(node).filter((block) => !node.hidden?.includes(block.key));
  return (
    (TYPES[node.type].body?.(node) ?? "") +
    shown
      .map(
        (block) =>
          block.row
            ? `<div class="field" data-block="${esc(block.key)}"><span>${esc(block.title)}</span>${block.body(node)}</div>`
            : `<details data-block="${esc(block.key)}"${node.open?.includes(block.key) ? " open" : ""}><summary>${esc(block.title)}</summary>${block.body(node)}</details>`,
      )
      .join("")
  );
}

function card(node) {
  const type = TYPES[node.type];
  const inPort = type.input
    ? `<button type="button" class="port in${find(node.input) ? " linked" : ""}" data-data="${type.input.join(" ")}" title="${node.input ? "Отключить" : "Вход"}"></button>`
    : "";
  const fed = graph.nodes.some(
    (other) => other.input === node.id || Object.values(other.links ?? {}).some((link) => link.node === node.id && !link.param),
  );
  const outPort = type.output ? `<button type="button" class="port out${fed ? " linked" : ""}" data-data="${type.output}" title="Потянуть связь"></button>` : "";
  const io =
    inPort || outPort
      ? `<div class="io">${inPort}${outPort}</div>`
      : "";
  const fold = type.folds
    ? `<button type="button" data-act="fold" title="${node.collapsed ? "Развернуть" : "Свернуть"}" aria-label="${node.collapsed ? "Развернуть" : "Свернуть"}">${node.collapsed ? "▸" : "▾"}</button>`
    : "";
  const run =
    node.type === "start"
      ? '<button type="button" data-act="run" title="Запустить ветки старта" aria-label="Запустить ветки старта">▶</button>'
      : "";
  const pad = type.folds && !node.collapsed ? `<div class="pad">${content(node)}</div>${footer(node)}` : "";
  const size = (node.width ? `;width:${node.width}px;max-width:none` : "") + (node.height && !node.collapsed ? `;height:${node.height}px` : "");
  const grip = type.folds && !node.collapsed ? '<div class="grip" title="Изменить размер"></div>' : "";
  return `<article class="node ${node.type}" data-id="${esc(node.id)}" style="left:${node.x}px;top:${node.y}px${size}">
<div class="${headClass(node)}">${fold}<span>${esc(label(node))}</span>${run}<button type="button" data-act="more" title="Меню ноды" aria-label="Меню ноды">···</button></div>${io}${pad}${grip}</article>`;
}

function paint() {
  nodesLayer.innerHTML = graph.nodes.map(card).join("");
  transform();
  lines();
  drawThumbs();
}

const undoButton = document.getElementById("undo");
const redoButton = document.getElementById("redo");
const undo = [];
const redo = [];
let settled = JSON.stringify(graph.nodes);

function showHistory() {
  undoButton.disabled = !undo.length;
  redoButton.disabled = !redo.length;
}

function record() {
  const now = JSON.stringify(graph.nodes);
  if (now === settled) return;
  undo.push(settled);
  if (undo.length > HISTORY_LIMIT) undo.shift();
  redo.length = 0;
  settled = now;
  showHistory();
}

function historyStep(from, to) {
  if (!from.length || drag) return;
  to.push(settled);
  settled = from.pop();
  graph.nodes = JSON.parse(settled);
  menu.hidden = true;
  showHistory();
  paint();
  save();
}

undoButton.addEventListener("click", () => historyStep(undo, redo));
redoButton.addEventListener("click", () => historyStep(redo, undo));

function changed() {
  record();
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

// Значения полей обрезаются многоточием, поэтому min-content ноды — это подписи, кнопки и поля координат.
function leastWidth(el) {
  const width = el.style.width;
  el.style.width = "min-content";
  const least = el.offsetWidth;
  el.style.width = width;
  return Math.max(MIN_WIDTH, least);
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
    const from = element(source).querySelector(".port.out:not(.param-out)");
    const to = element(node).querySelector(".in");
    markup += wire(center(from), center(to), `data-dest="${esc(node.id)}"`, "<title>Нажмите, чтобы отключить</title>");
  }
  for (const node of graph.nodes) {
    for (const key of Object.keys(node.links ?? {})) {
      const source = linkedSource(node, key);
      if (!source) continue;
      const el = element(node);
      // У свёрнутой ноды поля нет: связь подходит к левому краю шапки.
      const to = el.querySelector(`.port.param[data-param="${key}"]`) ?? el.querySelector(".head");
      const end = to.classList.contains("head") ? [node.x, node.y + PORT_Y] : center(to);
      const param = node.links[key].param;
      const sourceEl = element(source);
      const port = param ? sourceEl.querySelector(`[data-param-out="${param}"]`) : sourceEl.querySelector(".port.out:not(.param-out)");
      // У свёрнутой ноды выхода параметра нет: связь выходит из правого края шапки.
      const start = port ? center(port) : [source.x + sourceEl.offsetWidth, source.y + PORT_Y];
      markup += wire(start, end, `class="param" data-param-dest="${esc(node.id)}:${key}"`, "<title>Нажмите, чтобы отключить</title>");
    }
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

// Выход отдаёт один вид данных, вход перечисляет принимаемые через пробел. Принимает порт или строку данных.
function fits(output, input) {
  const given = output.dataset?.data ?? output;
  const accepted = (input.dataset?.data ?? input).split(" ");
  return given.split(" ").some(type => accepted.includes(type));
}

// Выход параметра отдаёт модель каталога, а не рабочую копию, поэтому в цепочку не встаёт.
function joins(outPort, inPort) {
  return fits(outPort, inPort) && (!outPort.dataset.paramOut || Boolean(inPort.dataset.param));
}

function createMenu(event, portEl) {
  const at = local(point(event));
  const fromOutput = portEl?.classList.contains("out");
  const insert = (kind, parameter) => {
    const node = {
      id: newId(),
      type: kind,
      x: at[0] - (portEl && !fromOutput ? 260 : 0),
      y: at[1] - PORT_Y,
      input: null,
      params: TYPES[kind].params(),
    };
    const other = portEl && owner(portEl);
    const key = portEl?.dataset.param;
    graph.nodes.push(node);
    if (parameter) {
      link(other, node, parameter, portEl.dataset.paramOut);
      reveal(node);
      return;
    }
    if (key) {
      link(node, other, key);
      reveal(node);
      return TYPES[kind].created?.(node);
    }
    if (portEl) {
      if (fromOutput) node.input = other.id;
      else other.input = node.id;
    }
    changed();
    reveal(node);
    TYPES[kind].created?.(node);
  };
  const options = [];
  const labels = { component_id: "Компонент", model_id: "Модель", base_model_id: "Основа", cut_model_id: "Вырез" };
  for (const [kind, type] of Object.entries(TYPES)) {
    if (!portEl || (!portEl.dataset.paramOut && (fromOutput
      ? type.input && fits(portEl, type.input.join(" "))
      : type.output && fits(type.output, portEl)))) {
      options.push([type.title, () => insert(kind)]);
    }
    if (!portEl?.dataset.paramOut) continue;
    for (const [key, data] of Object.entries(type.links ?? {})) {
      if (!fits(portEl, data.join(" "))) continue;
      const name = type.linkTitles?.[key] ?? labels[key];
      const title = name === type.title ? type.title : `${type.title} · ${name}`;
      options.push([title, () => insert(kind, key)]);
    }
  }
  popup(event, options);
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
  for (const other of graph.nodes) for (const [key, link] of Object.entries(other.links ?? {})) if (link.node === node.id) unlink(other, key);
  graph.nodes = graph.nodes.filter((other) => other !== node);
  changed();
}

function renameStart(node) {
  const name = prompt("Имя старта", node.params.name)?.trim();
  if (!name) return;
  node.params.name = name;
  changed();
}

function duplicate(node) {
  const ids = node.type === "start" ? downstream(node) : new Set([node.id]);
  const sources = graph.nodes.filter((other) => ids.has(other.id));
  const fresh = new Map(sources.map((source) => [source.id, newId()]));
  const bottom = Math.max(...sources.map((source) => source.y + element(source).offsetHeight));
  const offset = bottom - Math.min(...sources.map((source) => source.y)) + COPY_GAP;
  for (const source of sources) {
    const copy = structuredClone(source);
    copy.id = fresh.get(source.id);
    copy.y += offset;
    copy.input = fresh.get(source.input) ?? null;
    for (const link of Object.values(copy.links ?? {})) link.node = fresh.get(link.node) ?? link.node;
    TYPES[copy.type].copied?.(copy.params);
    graph.nodes.push(copy);
  }
  changed();
  fit();
}

function toggleBlock(node, key) {
  const hidden = node.hidden ?? [];
  node.hidden = hidden.includes(key) ? hidden.filter((other) => other !== key) : [...hidden, key];
  changed();
}

function fold(node) {
  node.collapsed = !node.collapsed;
  changed();
}

function nodeMenu(node, event) {
  popup(event, [
    ...(TYPES[node.type].actions?.(node) ?? []),
    [node.type === "start" ? "Дублировать цепочку" : "Дублировать", () => duplicate(node)],
    ...blocks(node).map((block) => [
      (node.hidden?.includes(block.key) ? "○ " : "✓ ") + block.title,
      () => toggleBlock(node, block.key),
    ]),
    ["Удалить", () => remove(node)],
  ]);
}

// Событие toggle не всплывает, поэтому слушается на фазе перехвата.
nodesLayer.addEventListener(
  "toggle",
  (event) => {
    const node = event.target.isConnected && owner(event.target);
    if (!node) return;
    const before = node.open ?? [];
    const open = [
      ...before.filter((key) => node.hidden?.includes(key)),
      ...[...element(node).querySelectorAll("details[open]")].map((el) => el.dataset.block),
    ];
    if ([...open].sort().join() === [...before].sort().join()) return;
    node.open = open;
    // Раскрытие блока сохраняется, но шагом истории не считается.
    settled = JSON.stringify(graph.nodes);
    lines();
    save();
  },
  true,
);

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
      if (other.classList.contains("out") !== out && (out ? joins(portEl, other) : joins(other, portEl))) other.classList.add("match");
    }
    return;
  }
  if (target.closest("button, input, select, label, path")) return;
  const node = owner(target);
  if (target.closest(".grip")) {
    event.preventDefault();
    const el = element(node);
    drag = { resize: node, from: point(event), origin: [el.offsetWidth, el.offsetHeight], least: leastWidth(el) };
    return;
  }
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
  if (drag.resize) {
    const width = Math.round(Math.min(MAX_WIDTH, Math.max(drag.least, drag.origin[0] + (at[0] - drag.from[0]) / view.scale)));
    const height = Math.round(Math.max(MIN_HEIGHT, drag.origin[1] + (at[1] - drag.from[1]) / view.scale));
    Object.assign(drag.resize, { width, height });
    drag.moved = true;
    Object.assign(element(drag.resize).style, { width: width + "px", maxWidth: "none", height: height + "px" });
    lines();
    drawThumbs(element(drag.resize));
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
  const { portEl, out, moved, node: movedNode, resize } = drag;
  drag = null;
  if (resize) {
    if (moved) {
      record();
      save();
      drawThumbs();
    }
    return;
  }
  if (!portEl) {
    if (moved && movedNode) record();
    if (moved) save();
    return;
  }
  board.classList.remove("connecting");
  for (const el of board.querySelectorAll(".match")) el.classList.remove("match");
  lines();
  const target = document.elementFromPoint(event.clientX, event.clientY)?.closest(".port");
  if (target === portEl) {
    const node = owner(portEl);
    const key = portEl.dataset.param;
    if (key && node.links?.[key]) {
      unlink(node, key);
      return changed();
    }
    if (!out && !key && node.input) disconnect(node);
    else createMenu({ clientX: event.clientX + (out ? 64 : -64), clientY: event.clientY }, portEl);
    return;
  }
  if (!target) return createMenu(event, portEl);
  if (out === target.classList.contains("out")) return toast("Соедините выход со входом");
  const [outPort, inPort] = out ? [portEl, target] : [target, portEl];
  if (outPort.dataset.paramOut && !inPort.dataset.param) return toast("Выход параметра соединяется только с полем «Модель»");
  if (!fits(outPort, inPort)) return toast("Выход отдаёт не те данные, что принимает вход");
  if (inPort.dataset.param) return link(owner(outPort), owner(inPort), inPort.dataset.param, outPort.dataset.paramOut);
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
  const linkPath = event.target.closest("path[data-param-dest]");
  if (linkPath) {
    const [nodeId, key] = linkPath.dataset.paramDest.split(":");
    unlink(find(nodeId), key);
    return changed();
  }

  const art = event.target.closest(".node .art");
  if (art) return viewStep(owner(art));
  const button = event.target.closest("button");
  if (!button) return;
  if (button.dataset.zoom) return zoom(+button.dataset.zoom);
  if (button.id === "fit") return fit();
  if (button.dataset.act === "fold") return fold(owner(button));
  if (button.dataset.act === "run") return runStart(owner(button));
  if (button.dataset.act === "more") nodeMenu(owner(button), event);
});

board.addEventListener("input", (event) => {
  const key = event.target.dataset.set;
  const text = event.target.value.trim().replace(",", ".");
  const value = Number(text);
  if (!key || !/^[-+]?(\d+\.?\d*|\.\d+)$/.test(text) || !Number.isFinite(value)) return;
  if (event.target.dataset.positive !== undefined && value <= 0) return;
  if (event.target.dataset.integer !== undefined && !Number.isInteger(value)) return;
  const [name, index] = key.split(".");
  const params = owner(event.target).params;
  if (index === undefined) params[name] = value;
  else (params[name] ??= [0, 0, 0])[index] = value;
  showStates();
  save();
});

board.addEventListener("input", (event) => {
  const key = event.target.dataset.text;
  if (!key) return;
  const node = owner(event.target);
  node.params[key] = event.target.value;
  if (key === "model_name") {
    const card = element(node);
    card.querySelector(".head").className = headClass(node);
    card.querySelector("footer").outerHTML = footer(node);
  }
  save();
});

board.addEventListener("change", (event) => {
  if (event.target.dataset.text) record();
});

// Пустое или недописанное число в граф не попадает: поле возвращается к сохранённому значению.
board.addEventListener("change", (event) => {
  const key = event.target.dataset.set;
  if (!key) return;
  const [name, index] = key.split(".");
  const params = owner(event.target).params;
  event.target.value = index === undefined ? params[name] : (params[name]?.[index] ?? 0);
  record();
});

setupPicker((slot, modelId, url, name) => {
  const [nodeId, role] = slot.split(":");
  const node = find(nodeId);
  if (!node) return;
  if (role) {
    catalog.models[modelId] = {name, url};
    node.params[role + "_model_id"] = Number(modelId);
    if (role === "cut") node.params.cut = "model";
    return changed();
  }
  catalog.models[modelId] = { name, url };
  node.params.model_id = Number(modelId);
  changed();
});

board.addEventListener("dblclick", (event) => {
  if (!event.target.closest(".node .head") || event.target.closest("button")) return;
  const node = owner(event.target);
  if (!node.width && !node.height) return;
  delete node.width;
  delete node.height;
  changed();
});

board.addEventListener("click", (event) => {
  const button = event.target.closest("[data-clear-param]");
  if (!button) return;
  const node = owner(button);
  const el = button.closest(".node");
  const previous = getComputedStyle(el);
  const minWidth = previous.width;
  const minHeight = previous.height;
  const key = button.dataset.clearParam;
  node.params[key] = null;
  if (key === "cut_model_id") node.params.cut = "component";

  el.outerHTML = card({ ...node, width: null, height: null });
  const updated = element(node);
  Object.assign(updated.style, { minWidth, minHeight });
  const size = getComputedStyle(updated);
  node.width = parseFloat(size.width);
  node.height = parseFloat(size.height);
  changed();
});

const componentDialog = document.getElementById("component-dialog");
const componentForm = document.getElementById("component-form");
let componentSlot;

document.addEventListener("click", (event) => {
  const opener = event.target.closest("[data-component-open]");
  if (opener) {
    componentSlot = opener.dataset.componentOpen;
    componentDialog.showModal();
    window.htmx.trigger(componentForm, "refresh");
    return;
  }
  const picked = event.target.closest("#component-results [data-pick-component]");
  if (picked) {
    componentDialog.close();
    if (find(componentSlot)) chooseInstance(componentSlot, { component_id: Number(picked.dataset.pickComponent) });
  } else if (event.target.closest("#component-dialog [data-close]")) {
    componentDialog.close();
  }
});
componentForm.addEventListener("submit", (event) => event.preventDefault());

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") menu.hidden = true;
  if (!(event.ctrlKey || event.metaKey) || event.target.matches?.("input, select, textarea")) return;
  if (document.querySelector("dialog[open]")) return;
  if (event.code !== "KeyZ" && event.code !== "KeyY") return;
  event.preventDefault();
  if (event.code === "KeyY" || event.shiftKey) historyStep(redo, undo);
  else historyStep(undo, redo);
});

addEventListener("resize", () => lines());

states = JSON.parse(document.getElementById("flow-states-data").textContent);
calculated = Object.fromEntries(graph.nodes.map((node) => [node.id, signature(node)]));
paint();
if (!graph.view) fit();
syncCatalog();
