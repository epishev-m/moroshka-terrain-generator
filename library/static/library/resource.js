import { createViewer, parseSTL, renderPreview } from "./viewer.js";
import { autosize } from "./autosize.js";
import { setupPicker } from "./picker.js";
import { replaceFile } from "./card-navigation.js";

const dialog = document.getElementById("resource-dialog");
const form = document.getElementById("resource-form");
const closeUrl = document.getElementById("resource-close").href;
const container = document.getElementById("resource-viewer");
const status = container.nextElementSibling;
const tabs = document.getElementById("viewer-tabs");

const primaryUrl = container.dataset.model;

// Окно открывается раньше просмотра: в скрытом окне кадр считается по нулевому размеру.
dialog.showModal();

// Подтверждение удаления открывается окном поверх карточки.
document.querySelector("dialog[data-open]")?.showModal();
document.addEventListener("click", (event) => {
  const opener = event.target.closest("[data-confirm]");
  if (opener) {
    event.preventDefault();
    document.getElementById(opener.dataset.confirm).showModal();
  }
  event.target.closest("[data-close]")?.closest("dialog").close();
});


autosize(form);
const list = form.querySelector("#product-collections");
if (list) {
  const picker = document.getElementById("collection-picker");
  const filters = picker.querySelector("form");
  const search = filters.querySelector("input[type=search]");
  const results = picker.querySelector(".picker-list");
  const choices = results.querySelectorAll("[data-pick-collection]");
  const inputs = new Map(Array.from(list.querySelectorAll("input"), input => [input.value, input]));

  function filterCollections() {
    const query = search.value.trim().toLowerCase();
    for (const choice of choices) {
      choice.hidden = inputs.get(choice.dataset.pickCollection).checked ||
        !choice.querySelector("b").textContent.toLowerCase().includes(query);
    }
    const empty = results.querySelector("p");
    empty.hidden = !!results.querySelector(".picked:not([hidden])");
    if (!choices.length) empty.textContent = "Коллекций пока нет.";
    else if (!list.querySelector("input:not(:checked)")) empty.textContent = "Изделие уже добавлено во все коллекции.";
    else empty.textContent = "По вашему запросу коллекций не найдено.";
    results.scrollTop = 0;
  }

  function refreshCollections() {
    for (const input of inputs.values()) input.parentElement.hidden = !input.checked;
    list.hidden = !list.querySelector("input:checked");
    filters.reset();
    filterCollections();
  }

  filters.addEventListener("submit", event => event.preventDefault());
  filters.addEventListener("input", filterCollections);
  results.addEventListener("click", event => {
    const choice = event.target.closest("[data-pick-collection]");
    if (!choice) return;
    const input = inputs.get(choice.dataset.pickCollection);
    picker.close();
    input.checked = true;
    list.open = true;
    refreshCollections();
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  const unlink = document.getElementById("unlink-collection-dialog");
  let selectedCollection;
  list.addEventListener("click", event => {
    const remove = event.target.closest("[data-remove-collection]");
    if (!remove) return;
    selectedCollection = remove.closest(".file").querySelector("input");
    unlink.querySelector("[data-collection-name]").textContent = remove.dataset.removeCollection;
  });
  unlink.querySelector("[data-confirm-removal]").addEventListener("click", () => {
    unlink.close();
    const input = selectedCollection;
    input.checked = false;
    refreshCollections();
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  refreshCollections();
}
dialog.addEventListener("cancel", event => {
  event.preventDefault();
  document.getElementById("resource-close").click();
});
dialog.addEventListener("close", () => {
  location.href = closeUrl;
});

// У модели, перенесённой из прежних полей выреза, превью нет: карточка рисует его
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

// Деталь компонента и его вырез показываются на вкладках одного окна. Вырез загружается
// при первом открытии своей вкладки.
const models = new Map();
let viewer = null;
let current = null;
// Файл, выбранный в карточке модели на замену: до сохранения он показан вместо текущего.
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

function fill(input, blob) {
  const transfer = new DataTransfer();
  if (blob) transfer.items.add(new File([blob], "preview.png", { type: "image/png" }));
  input.files = transfer.files;
}

// Замена файла в карточке модели устроена как выбор файла при импорте: браузер
// показывает модель и рисует превью, сервер проверяет файл. Сам файл уходит на сервер при сохранении.
function setupReplacement() {
  const fileInput = document.getElementById("resource-stl");
  if (!fileInput) return;
  const previewInput = document.getElementById("resource-preview");
  const report = document.getElementById("resource-file");
  const facts = document.getElementById("resource-file-facts");
  const currentReport = report.innerHTML;
  const currentFacts = facts.innerHTML;
  let generation = 0;

  function showCurrentFile() {
    report.innerHTML = currentReport;
    facts.innerHTML = currentFacts;
  }

  function dropReplacement() {
    generation += 1;
    fill(previewInput, null);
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
    showCurrentFile();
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
      enableReplacement();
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
  function enableReplacement() {
    const button = facts.querySelector("[data-replace-file]");
    if (button) button.disabled = !previewInput.files.length;
  }
  report.addEventListener("htmx:afterSwap", () => {
    enableReplacement();
    if (report.querySelector("[data-rejected]")) keepCurrentFile();
  });
  facts.addEventListener("click", (event) => {
    if (event.target.closest("[data-replace-file]")) {
      replaceFile(form);
      return;
    }
    if (!event.target.closest("[data-keep-file]")) return;
    keepCurrentFile();
    showCurrentFile();
  });
}
setupReplacement();

// Смена модели в карточке изделия или компонента. Модель из каталога назначается сразу.
// Новый файл сначала проверяет сервер: итог, предупреждения и дубликаты видны в окне
// до сохранения. Обе дороги отправляют одну форму.
function setupLinks() {
  const linkForm = document.getElementById("link-form");
  if (!linkForm) return;
  const linkDialog = document.getElementById("link-dialog");
  const slotInput = document.getElementById("link-slot");
  const idInput = document.getElementById("link-model-id");
  const fileInput = document.getElementById("link-stl");
  const previewInput = document.getElementById("link-preview");
  const report = document.getElementById("link-report");
  const linkSave = document.getElementById("link-save");
  let previewReady = false;
  let generation = 0;

  function syncSave() {
    const accepted = report.children.length > 0 && !report.querySelector("[data-rejected]");
    linkSave.disabled = !(previewReady && accepted);
  }

  function assignExisting(slot, id) {
    slotInput.value = slot;
    fileInput.value = "";
    fill(previewInput, null);
    idInput.value = id;
    linkForm.requestSubmit();
  }

  setupPicker(assignExisting);

  document.addEventListener("click", (event) => {
    const upload = event.target.closest("[data-upload-slot]");
    if (upload) {
      slotInput.value = upload.dataset.uploadSlot;
      idInput.value = "";
      fileInput.click();
    }
    const use = event.target.closest("#link-report [data-use-model]");
    if (use) assignExisting(slotInput.value, use.dataset.useModel);
  });

  fileInput.addEventListener("change", async () => {
    const started = ++generation;
    const file = fileInput.files[0];
    previewReady = false;
    fill(previewInput, null);
    report.replaceChildren();
    syncSave();
    if (!file) return;
    if (!linkDialog.open) linkDialog.showModal();
    try {
      const parsed = parseSTL(await file.arrayBuffer());
      const blob = await renderPreview(parsed);
      parsed.dispose();
      if (started !== generation) return;
      fill(previewInput, blob);
      previewReady = true;
      syncSave();
    } catch (error) {
      // Причину отказа назовёт сервер при проверке.
    }
  });
  report.addEventListener("htmx:afterSwap", syncSave);
  // Закрытое окно не должно оставить файл, который уйдёт при выборе модели из каталога.
  linkDialog.addEventListener("close", () => {
    generation += 1;
    fileInput.value = "";
    report.replaceChildren();
  });
}
setupLinks();

const geometry = primaryUrl ? await show(primaryUrl) : null;
if (geometry && container.dataset.previewUrl) savePreview(geometry);
