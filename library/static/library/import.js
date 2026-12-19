import { createViewer, parseSTL, renderPreview } from "./viewer.js";
import { syncCollections } from "./tile-fields.js";
import { autosize } from "./autosize.js";

// Скрипт обслуживает окно импорта в каталоге.

const kind = document.getElementById("import-kind");
const fileInput = document.getElementById("import-stl");
const cutterInput = document.getElementById("import-cutter");
const previewInput = document.getElementById("import-preview");
const cutterPreviewInput = document.getElementById("import-cutter-preview");
const details = document.getElementById("import-details");
const report = document.getElementById("import-report");
const cutterReport = document.getElementById("import-cutter-report");
const cutterField = document.getElementById("import-cutter-field");
const status = document.getElementById("import-viewer-status");
const container = document.getElementById("import-viewer");
const viewer = createViewer(container);

let previewReady = false;
let cutterPreviewReady = false;
let generation = 0;

// Превью уходит на сервер обычным файлом формы: поле вне #import-details
// переживает ответы сервера, а большое скрытое текстовое поле Django отклонит.
function fill(input, blob) {
  const transfer = new DataTransfer();
  if (blob) transfer.items.add(new File([blob], "preview.png", { type: "image/png" }));
  input.files = transfer.files;
}

function setPreview(blob) {
  fill(previewInput, blob);
  previewReady = Boolean(blob);
  sync();
}

function setCutterPreview(blob) {
  fill(cutterPreviewInput, blob);
  cutterPreviewReady = Boolean(blob);
  sync();
}

function sync() {
  const isTile = !kind || kind.value === "tile";
  for (const block of details.querySelectorAll("[data-tile-only]")) {
    block.hidden = !isTile;
    block.disabled = !isTile;
  }
  syncCollections(details);
  autosize(fileInput.form);
  // Поле выреза появляется после проверки модуля: вырез без модуля не импортируется.
  if (cutterField) cutterField.hidden = batchMode || !report.children.length;
  const save = details.querySelector("#import-save");
  if (save) {
    // Вырез становится отдельным ресурсом, ему нужно своё превью.
    const cutterChosen = Boolean(cutterInput?.files.length);
    const ready = previewReady && (!cutterChosen || cutterPreviewReady);
    save.disabled = !ready;
    details.querySelector("#import-save-hint").hidden = ready;
  }
}

// Несколько файлов: общие свойства задаются один раз, файлы уходят на сервер
// по одному, каждый со своим превью. Сервер отвечает итогом для строки списка.
let batchMode = false;
let shown = null;
let queue = Promise.resolve();

// Модуль и его вырез показываются на отдельных вкладках окна просмотра.
// У каждого своё превью.
const tabs = document.getElementById("viewer-tabs");
let cutter = null;
let tab = "element";

function refreshViewer() {
  const hasCutter = Boolean(shown && cutter);
  if (!hasCutter) tab = "element";
  if (tabs) {
    tabs.hidden = !hasCutter;
    for (const button of tabs.querySelectorAll("button")) {
      button.classList.toggle("on", button.dataset.model === tab);
    }
  }
  if (!shown) viewer.clear();
  else viewer.show(tab === "cutter" ? cutter : shown);
}

function show(geometry) {
  const previous = shown;
  shown = geometry;
  refreshViewer();
  previous?.dispose();
}

tabs?.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-model]");
  if (!button) return;
  tab = button.dataset.model;
  refreshViewer();
});

cutterInput?.addEventListener("change", async () => {
  const file = cutterInput.files[0];
  cutterReport.replaceChildren();
  setCutterPreview(null);
  let parsed = null;
  let blob = null;
  try {
    if (file) {
      parsed = parseSTL(await file.arrayBuffer());
      blob = await renderPreview(parsed);
    }
  } catch (error) {
    // Причину отказа назовёт сервер при проверке.
  }
  if (cutterInput.files[0] !== file) {
    parsed?.dispose();
    return;
  }
  setCutterPreview(blob);
  const previous = cutter;
  cutter = parsed;
  // Только что выбранный вырез сразу виден на своей вкладке.
  if (cutter && shown) tab = "cutter";
  refreshViewer();
  previous?.dispose();
});

// Вырез необязателен: выбранный файл можно убрать и импортировать модуль без него.
cutterReport?.addEventListener("click", (event) => {
  if (!event.target.closest("[data-remove-cutter]")) return;
  cutterInput.value = "";
  cutterReport.replaceChildren();
  setCutterPreview(null);
  const previous = cutter;
  cutter = null;
  refreshViewer();
  previous?.dispose();
});

// Общая очистка возвращает окно к началу: ни файлов, ни введённых данных.
fileInput.form.addEventListener("click", (event) => {
  if (!event.target.closest("[data-import-reset]")) return;
  generation += 1;
  batchMode = false;
  fileInput.value = "";
  setPreview(null);
  if (cutterInput) {
    cutterInput.value = "";
    setCutterPreview(null);
  }
  const previous = cutter;
  cutter = null;
  show(null);
  previous?.dispose();
  container.closest(".stage").hidden = true;
  status.textContent = "";
  report.replaceChildren();
  cutterReport?.replaceChildren();
  details.replaceChildren();
  sync();
});

function summarize() {
  const rows = details.querySelectorAll("#batch-files li");
  const saved = details.querySelectorAll("#batch-files [data-saved]").length;
  details.querySelector("#batch-summary").textContent = `Сохранено ${saved} из ${rows.length}.`;
}

async function importFile(row, allowDuplicate) {
  const current = generation;
  const data = new FormData();
  for (const [name, value] of row.common) data.append(name, value);
  data.set("stl", row.file);
  if (allowDuplicate) data.set("allow_duplicate", "1");
  row.status.textContent = "Готовим превью…";
  try {
    const geometry = parseSTL(await row.file.arrayBuffer());
    if (current === generation) show(geometry);
    data.set("preview", await renderPreview(geometry), "preview.png");
    if (current !== generation) geometry.dispose();
  } catch (error) {
    // Файл всё равно уходит на сервер: причину отказа назовёт он.
    if (current === generation) show(null);
  }
  row.status.textContent = "Сохраняем…";
  try {
    const response = await fetch(fileInput.dataset.itemUrl, { method: "POST", body: data });
    if (!response.ok) throw new Error(response.statusText);
    row.status.innerHTML = await response.text();
  } catch (error) {
    row.status.textContent = "Не сохранён. Сервер не принял файл, выберите его заново.";
  }
  if (current === generation) summarize();
}

function enqueue(row, allowDuplicate) {
  row.status.textContent = "В очереди…";
  queue = queue.then(() => importFile(row, allowDuplicate));
  return queue;
}

async function prepareBatch(files, current) {
  details.innerHTML = "";
  let fields;
  try {
    const response = await fetch(fileInput.dataset.batchUrl);
    if (!response.ok) throw new Error(response.statusText);
    fields = await response.text();
  } catch (error) {
    if (current === generation) status.textContent = "Не удалось загрузить форму. Выберите файлы заново.";
    return;
  }
  if (current !== generation) return;
  details.innerHTML = fields;
  const list = details.querySelector("#batch-files");
  const rows = files.map((file) => {
    const item = document.createElement("li");
    const name = document.createElement("b");
    name.textContent = file.name;
    const state = document.createElement("span");
    state.textContent = "Ожидает";
    item.append(name, state);
    list.append(item);
    return { file, status: state, item };
  });
  const start = details.querySelector("#batch-start");
  start.textContent = `Импортировать файлы: ${files.length}`;
  sync();

  start.addEventListener("click", async () => {
    const form = fileInput.form;
    if (!form.reportValidity()) return;
    // Вырез относится к одному модулю, набору файлов его не раздаём.
    const common = [...new FormData(form)].filter(([name]) => !["stl", "preview", "cutter", "cutter_preview"].includes(name));
    for (const row of rows) row.common = common;
    start.hidden = true;
    const locked = [fileInput, details.querySelector("#batch-fields")];
    for (const control of locked) control.disabled = true;
    await Promise.all(rows.map((row) => enqueue(row, false)));
    if (current !== generation) return;
    fileInput.disabled = false;
  });

  list.addEventListener("click", (event) => {
    const button = event.target.closest("[data-allow-duplicate]");
    if (!button) return;
    enqueue(rows.find((row) => row.item.contains(button)), true);
  });
}

// В режиме нескольких файлов HTMX не должен отправлять форму: ни на проверку, ни на сохранение.
fileInput.form.addEventListener("htmx:beforeRequest", (event) => {
  if (batchMode) event.preventDefault();
  // Вырез выбран раньше модели: проверять пока нечего, он уйдёт вместе с ней.
  if (event.target === cutterInput && !fileInput.files.length) event.preventDefault();
});

// Этот обработчик должен сработать раньше запроса HTMX на проверку файла,
// чтобы к новому файлу не приложилось превью прежнего. Модуль выполняется
// до DOMContentLoaded, а HTMX вешает свои обработчики после него.
fileInput.addEventListener("change", async () => {
  const current = ++generation;
  const files = [...fileInput.files];
  batchMode = files.length > 1;
  setPreview(null);
  // В окне импорта окна просмотра нет, пока файл не выбран. Показать его
  // нужно до модели: в скрытом окне кадр считается по нулевому размеру.
  container.closest(".stage").hidden = files.length === 0;
  show(null);
  status.textContent = "";
  report?.replaceChildren();
  cutterReport?.replaceChildren();
  sync();
  if (batchMode) {
    prepareBatch(files, current);
    return;
  }
  const file = files[0];
  if (!file) return;
  try {
    const geometry = parseSTL(await file.arrayBuffer());
    if (current !== generation) return;
    show(geometry);
    const blob = await renderPreview(geometry);
    if (current === generation) setPreview(blob);
  } catch (error) {
    if (current === generation) {
      status.textContent = "Браузер не смог показать модель, превью не создано. Без превью ресурс не сохраняется.";
    }
  }
});

details.addEventListener("change", sync);
document.body.addEventListener("htmx:afterSwap", sync);

// Закрытие не сбрасывает форму: случайный Esc не должен стоить выбранного файла.
const dialog = document.getElementById("import-dialog");
if (dialog) {
  // Открывают окно кнопка над списком и кнопка пустого раздела, которую присылает HTMX.
  document.addEventListener("click", (event) => {
    if (event.target.closest("[data-import-open]")) dialog.showModal();
  });
  document.getElementById("import-close").addEventListener("click", () => dialog.close());
  // С якорем приходит ссылка «Импортируйте вырез» из карточки модуля.
  if (location.hash === "#import") dialog.showModal();
}
