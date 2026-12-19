import { createViewer, parseSTL, renderPreview } from "./viewer.js";
import { syncCollections } from "./tile-fields.js";
import { autosize } from "./autosize.js";
import { setupPicker } from "./picker.js";

// Скрипт обслуживает окно импорта в каталоге.

const form = document.getElementById("import-form");
const details = document.getElementById("import-details");
const cutterField = document.getElementById("import-cutter-field");
const status = document.getElementById("import-viewer-status");
const container = document.getElementById("import-viewer");
const viewer = createViewer(container);

// Ссылка на модель задаётся файлом или номером модели из каталога. У изделия и
// модели одна ссылка, у компонента две: деталь и вырез. У каждой своё превью.
function slotOf(name, file, id, preview, report) {
  const fileInput = document.getElementById(file);
  if (!fileInput) return null;
  return {
    name,
    fileInput,
    idInput: document.getElementById(id),
    previewInput: document.getElementById(preview),
    report: document.getElementById(report),
    geometry: null,
    previewReady: false,
    generation: 0,
  };
}
const part = slotOf("model", "import-stl", "import-model-id", "import-preview", "import-report");
const cutter = slotOf(
  "cutter", "import-cutter", "import-cutter-model-id", "import-cutter-preview", "import-cutter-report",
);
const slots = { model: part, cutter };
const ownFields = form.querySelectorAll("#import-own input, #import-own textarea");
// У компонента свойства и кнопки стоят в окне с самого начала: очистка возвращает их, а не пустоту.
const blankDetails = details.innerHTML;

// Превью уходит на сервер обычным файлом формы: поле вне #import-details
// переживает ответы сервера, а большое скрытое текстовое поле Django отклонит.
function setPreview(slot, blob) {
  const transfer = new DataTransfer();
  if (blob) transfer.items.add(new File([blob], "preview.png", { type: "image/png" }));
  slot.previewInput.files = transfer.files;
  slot.previewReady = Boolean(blob);
  sync();
}

function chosen(slot) {
  return Boolean(slot && (slot.idInput?.value || slot.fileInput.files.length));
}

// Модели из каталога превью не нужно, файлу — обязательно.
function ready(slot) {
  return Boolean(slot.idInput?.value) || (slot.fileInput.files.length > 0 && slot.previewReady);
}

function sync() {
  syncCollections(details);
  autosize(form);
  // Набору файлов вырез не задаётся.
  if (cutterField) cutterField.hidden = batchMode;
  // Набор файлов называет компоненты по именам файлов: общие название и описание не отправляются.
  for (const field of ownFields) field.disabled = batchMode;
  const save = details.querySelector("#import-save");
  if (save) {
    // Компонент сохраняется и без основы. Выбранный файл ждёт своего превью.
    const partReady = cutter && !chosen(part) ? true : ready(part);
    const allReady = partReady && (!chosen(cutter) || ready(cutter));
    save.disabled = !allReady;
    details.querySelector("#import-save-hint").hidden = allReady;
  }
}

// Несколько файлов: общие свойства задаются один раз, файлы уходят на сервер
// по одному, каждый со своим превью. Сервер отвечает итогом для строки списка.
let batchMode = false;
let queue = Promise.resolve();
let batchGeneration = 0;

// Деталь и вырез показываются на отдельных вкладках окна просмотра.
const tabs = document.getElementById("viewer-tabs");
let tab = "model";

function refreshViewer() {
  const both = Boolean(part.geometry && cutter?.geometry);
  if (!both) tab = "model";
  if (tabs) {
    tabs.hidden = !both;
    for (const button of tabs.querySelectorAll("button")) {
      button.classList.toggle("on", button.dataset.model === tab);
    }
  }
  // Пока основы нет, в окне просмотра выбранный вырез.
  const geometry = tab === "cutter" || !part.geometry ? cutter?.geometry : part.geometry;
  if (geometry) viewer.show(geometry);
  else viewer.clear();
}

function setGeometry(slot, geometry) {
  const previous = slot.geometry;
  slot.geometry = geometry;
  // Только что выбранный вырез сразу виден на своей вкладке.
  if (slot === cutter && geometry && part.geometry) tab = "cutter";
  refreshViewer();
  if (previous !== geometry) previous?.dispose();
}

tabs?.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-model]");
  if (!button) return;
  tab = button.dataset.model;
  refreshViewer();
});

function showStage() {
  // У изделия и модели окна просмотра нет, пока модель не выбрана. Показать его
  // нужно до модели: в скрытом окне кадр считается по нулевому размеру.
  // У компонента оно видно всегда.
  container.closest(".stage").hidden = !cutter && !chosen(part);
}

function clearSlot(slot) {
  if (!slot) return;
  slot.generation += 1;
  slot.fileInput.value = "";
  if (slot.idInput) slot.idInput.value = "";
  slot.report.replaceChildren();
  setPreview(slot, null);
  setGeometry(slot, null);
}

// Модель из каталога: на сервер уходит её номер, в окне просмотра — её файл.
async function useExisting(slot, id, url) {
  if (!slot?.idInput) return;
  const current = ++slot.generation;
  batchMode = false;
  slot.fileInput.value = "";
  slot.idInput.value = id;
  slot.report.replaceChildren();
  setPreview(slot, null);
  setGeometry(slot, null);
  showStage();
  status.textContent = "";
  window.htmx.trigger(slot.idInput, "pick");
  try {
    const response = await fetch(url);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const geometry = parseSTL(await response.arrayBuffer());
    if (current !== slot.generation) {
      geometry.dispose();
      return;
    }
    setGeometry(slot, geometry);
  } catch (error) {
    if (current === slot.generation) status.textContent = "Браузер не смог показать модель в 3D.";
  }
}

setupPicker((name, id, url) => useExisting(slots[name], id, url));

// «Использовать» в предупреждении о дубликате заменяет загруженный файл существующей моделью.
form.addEventListener("click", (event) => {
  const use = event.target.closest("[data-use-model]");
  if (use) useExisting(slots[use.dataset.slot], use.dataset.useModel, use.dataset.modelUrl);
});

// Этот обработчик должен сработать раньше запроса HTMX на проверку файла,
// чтобы к новому файлу не приложилось превью прежнего. Компонент выполняется
// до DOMContentLoaded, а HTMX вешает свои обработчики после него.
async function fileChosen(slot) {
  const current = ++slot.generation;
  const file = slot.fileInput.files[0];
  if (slot.idInput) slot.idInput.value = "";
  slot.report.replaceChildren();
  setPreview(slot, null);
  setGeometry(slot, null);
  if (!file) return;
  try {
    const geometry = parseSTL(await file.arrayBuffer());
    if (current !== slot.generation) {
      geometry.dispose();
      return;
    }
    setGeometry(slot, geometry);
    const blob = await renderPreview(geometry);
    if (current === slot.generation) setPreview(slot, blob);
  } catch (error) {
    // Причину отказа назовёт сервер при проверке.
    if (current === slot.generation && slot === part) {
      status.textContent = "Браузер не смог показать модель, превью не создано. Без превью модель не сохраняется.";
    }
  }
}

part.fileInput.addEventListener("change", () => {
  const files = [...part.fileInput.files];
  batchGeneration += 1;
  batchMode = files.length > 1;
  status.textContent = "";
  cutter?.report.replaceChildren();
  if (batchMode) {
    part.generation += 1;
    if (part.idInput) part.idInput.value = "";
    part.report.replaceChildren();
    setPreview(part, null);
    setGeometry(part, null);
    showStage();
    prepareBatch(files, batchGeneration);
    return;
  }
  const done = fileChosen(part);
  showStage();
  return done;
});

cutter?.fileInput.addEventListener("change", () => fileChosen(cutter));

// Вырез необязателен: выбранный вырез можно убрать и создать компонент без него.
cutter?.report.addEventListener("click", (event) => {
  if (event.target.closest("[data-remove-cutter]")) clearSlot(cutter);
});

// Очистка основы оставляет выбранный вырез и название с описанием компонента.
part.report.addEventListener("click", (event) => {
  if (!event.target.closest("[data-remove-model]")) return;
  clearSlot(part);
  showStage();
  status.textContent = "";
  details.innerHTML = blankDetails;
  sync();
});

// Общая очистка возвращает окно к началу: ни моделей, ни введённых данных.
form.addEventListener("click", (event) => {
  if (!event.target.closest("[data-import-reset]")) return;
  batchGeneration += 1;
  batchMode = false;
  clearSlot(cutter);
  clearSlot(part);
  showStage();
  status.textContent = "";
  details.innerHTML = blankDetails;
  for (const field of ownFields) field.value = "";
  sync();
});

function summarize() {
  const rows = details.querySelectorAll("#batch-files li");
  const saved = details.querySelectorAll("#batch-files [data-saved]").length;
  details.querySelector("#batch-summary").textContent = `Сохранено ${saved} из ${rows.length}.`;
}

async function importFile(row, allowDuplicate) {
  const current = batchGeneration;
  const data = new FormData();
  for (const [name, value] of row.common) data.append(name, value);
  data.set("stl", row.file);
  if (allowDuplicate) data.set("allow_duplicate", "1");
  row.status.textContent = "Готовим превью…";
  try {
    const geometry = parseSTL(await row.file.arrayBuffer());
    data.set("preview", await renderPreview(geometry), "preview.png");
    if (current === batchGeneration) setGeometry(part, geometry);
    else geometry.dispose();
  } catch (error) {
    // Файл всё равно уходит на сервер: причину отказа назовёт он.
    if (current === batchGeneration) setGeometry(part, null);
  }
  row.status.textContent = "Сохраняем…";
  try {
    const response = await fetch(part.fileInput.dataset.itemUrl, { method: "POST", body: data });
    if (!response.ok) throw new Error(response.statusText);
    row.status.innerHTML = await response.text();
  } catch (error) {
    row.status.textContent = "Не сохранён. Сервер не принял файл, выберите его заново.";
  }
  if (current === batchGeneration) summarize();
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
    const response = await fetch(part.fileInput.dataset.batchUrl);
    if (!response.ok) throw new Error(response.statusText);
    fields = await response.text();
  } catch (error) {
    if (current === batchGeneration) status.textContent = "Не удалось загрузить форму. Выберите файлы заново.";
    return;
  }
  if (current !== batchGeneration) return;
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
    if (!form.reportValidity()) return;
    // Вырез и модель из каталога относятся к одному ресурсу, набору файлов их не раздаём.
    const own = ["stl", "preview", "cutter", "cutter_preview", "model_id", "cutter_model_id"];
    const common = [...new FormData(form)].filter(([name]) => !own.includes(name));
    for (const row of rows) row.common = common;
    start.hidden = true;
    const locked = [part.fileInput, details.querySelector("#batch-fields")];
    for (const control of locked) control.disabled = true;
    await Promise.all(rows.map((row) => enqueue(row, false)));
    if (current !== batchGeneration) return;
    part.fileInput.disabled = false;
  });

  list.addEventListener("click", (event) => {
    const button = event.target.closest("[data-allow-duplicate]");
    if (!button) return;
    enqueue(rows.find((row) => row.item.contains(button)), true);
  });
}

// В режиме нескольких файлов HTMX не должен отправлять форму: ни на проверку, ни на сохранение.
form.addEventListener("htmx:beforeRequest", (event) => {
  if (batchMode) event.preventDefault();
});

// У компонента кнопка «Сохранить» есть с самого начала.
sync();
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
  if (location.hash === "#import") dialog.showModal();
}
