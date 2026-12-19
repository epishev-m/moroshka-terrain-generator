import { createViewer, parseSTL, renderPreview } from "./viewer.js";
import { syncCollections } from "./tile-fields.js";

const dialog = document.getElementById("resource-dialog");
const form = document.getElementById("resource-form");
const closeUrl = document.getElementById("resource-close").href;
const container = document.getElementById("resource-viewer");
const status = container.nextElementSibling;
const tabs = document.getElementById("viewer-tabs");
const fileInput = document.getElementById("resource-stl");
const previewInput = document.getElementById("resource-preview");
const report = document.getElementById("resource-file");
const facts = document.getElementById("resource-file-facts");
const save = document.getElementById("resource-save");
const primaryUrl = container.dataset.model;

// Окно открывается раньше просмотра: в скрытом окне кадр считается по нулевому размеру.
dialog.showModal();

// Подтверждения удаления открываются окнами поверх карточки.
document.querySelector("dialog[data-open]")?.showModal();
document.addEventListener("click", (event) => {
  const opener = event.target.closest("[data-confirm]");
  if (opener) {
    event.preventDefault();
    document.getElementById(opener.dataset.confirm).showModal();
  }
  event.target.closest("[data-close]")?.closest("dialog").close();
});

syncCollections(form);
form.addEventListener("change", () => syncCollections(form));

// Закрытие окна с несохранённой правкой сначала предлагает её сохранить.
const unsaved = document.getElementById("unsaved-dialog");
const saveRow = document.getElementById("resource-save-row");
let dirty = !saveRow.hidden;
form.addEventListener("input", () => {
  dirty = true;
  saveRow.hidden = false;
});

// Описание растёт вместе с текстом: полосы прокрутки в поле нет.
function fit(area) {
  area.style.height = "auto";
  area.style.height = `${area.scrollHeight + area.offsetHeight - area.clientHeight}px`;
}
for (const area of form.querySelectorAll("textarea.autosize")) {
  fit(area);
  area.addEventListener("input", () => fit(area));
}
function askToSave(event) {
  if (!dirty) return;
  event.preventDefault();
  if (!unsaved.open) unsaved.showModal();
}
dialog.addEventListener("cancel", askToSave);
document.getElementById("resource-close").addEventListener("click", askToSave);
document.getElementById("unsaved-save").addEventListener("click", () => {
  // Окно вопроса закрывается раньше отправки: незаполненное поле браузер покажет в карточке.
  unsaved.close();
  const then = document.createElement("input");
  then.type = "hidden";
  then.name = "then";
  then.value = "close";
  form.append(then);
  form.addEventListener("invalid", () => then.remove(), { capture: true, once: true });
  form.requestSubmit();
});
dialog.addEventListener("close", () => {
  location.href = closeUrl;
});

// У выреза, перенесённого из полей модуля, превью нет: карточка рисует его
// при первом открытии и отдаёт серверу.
async function savePreview(geometry) {
  try {
    const data = new FormData();
    data.set("csrfmiddlewaretoken", container.dataset.csrf);
    data.set("preview", await renderPreview(geometry), "preview.png");
    await fetch(container.dataset.previewUrl, { method: "POST", body: data });
  } catch (error) {
    // Без превью карточка работает, попытка повторится при следующем открытии.
  }
}

async function load(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return parseSTL(await response.arrayBuffer());
}

// Модуль и его вырез показываются на вкладках одного окна. Вырез загружается
// при первом открытии своей вкладки.
const models = new Map();
let viewer = null;
let current = null;
// Файл, выбранный на замену: до сохранения он показан вместо текущей модели ресурса.
let replacement = null;

async function show(url) {
  current = url;
  for (const button of tabs?.querySelectorAll("button") ?? []) {
    button.classList.toggle("on", button.dataset.model === url);
  }
  try {
    if (!models.has(url)) models.set(url, load(url));
    const geometry = url === primaryUrl && replacement ? replacement : await models.get(url);
    if (current !== url) return null;
    viewer ??= createViewer(container);
    container.querySelector("img")?.remove();
    viewer.show(geometry);
    status.hidden = true;
    return geometry;
  } catch (error) {
    models.delete(url);
    if (current !== url) return null;
    viewer?.clear();
    status.textContent = container.querySelector("img")
      ? "Браузер не смог показать модель в 3D. Показано превью."
      : "Браузер не смог показать модель в 3D.";
    status.hidden = false;
    return null;
  }
}

tabs?.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-model]");
  if (button) show(button.dataset.model);
});

// Замена файла устроена как выбор файла при импорте: браузер показывает модель и
// рисует превью, сервер проверяет файл. Сам файл уходит на сервер при сохранении.
const currentReport = report.innerHTML;
const currentFacts = facts.innerHTML;

function showCurrentFile() {
  report.innerHTML = currentReport;
  facts.innerHTML = currentFacts;
}
let generation = 0;

function fill(input, blob) {
  const transfer = new DataTransfer();
  if (blob) transfer.items.add(new File([blob], "preview.png", { type: "image/png" }));
  input.files = transfer.files;
}

function dropReplacement() {
  generation += 1;
  fill(previewInput, null);
  save.disabled = false;
  replacement?.dispose();
  replacement = null;
  show(current);
}

function keepCurrentFile() {
  fileInput.value = "";
  dropReplacement();
}

// Этот обработчик срабатывает раньше запроса HTMX на проверку: модуль выполняется
// до DOMContentLoaded, а HTMX вешает свои обработчики после него.
fileInput.addEventListener("change", async () => {
  const file = fileInput.files[0];
  dropReplacement();
  if (!file) {
    showCurrentFile();
    return;
  }
  const started = generation;
  // Без превью файл не заменить: кнопка ждёт его.
  save.disabled = true;
  try {
    const parsed = parseSTL(await file.arrayBuffer());
    if (started !== generation) {
      parsed.dispose();
      return;
    }
    replacement = parsed;
    await show(primaryUrl);
    const blob = await renderPreview(parsed);
    if (started !== generation) return;
    fill(previewInput, blob);
    save.disabled = false;
  } catch (error) {
    if (started !== generation) return;
    status.textContent = "Браузер не смог показать новый файл, превью не создано. Без превью файл не заменить.";
    status.hidden = false;
  }
});

form.addEventListener("htmx:beforeRequest", (event) => {
  if (!fileInput.files.length) event.preventDefault();
});
// Отклонённый файл не должен уйти на сервер при сохранении свойств.
report.addEventListener("htmx:afterSwap", () => {
  if (report.querySelector("[data-rejected]")) keepCurrentFile();
});
facts.addEventListener("click", (event) => {
  if (!event.target.closest("[data-keep-file]")) return;
  keepCurrentFile();
  showCurrentFile();
});

const geometry = await show(primaryUrl);
if (geometry && container.dataset.previewUrl) savePreview(geometry);
