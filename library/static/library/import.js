import { createViewer, parseSTL, renderPreview } from "./viewer.js";

const kind = document.getElementById("import-kind");
const fileInput = document.getElementById("import-stl");
const previewInput = document.getElementById("import-preview");
const details = document.getElementById("import-details");
const status = document.getElementById("import-viewer-status");
const viewer = createViewer(document.getElementById("import-viewer"));

let previewReady = false;
let generation = 0;

// Превью уходит на сервер обычным файлом формы: поле вне #import-details
// переживает ответы сервера, а большое скрытое текстовое поле Django отклонит.
function setPreview(blob) {
  const transfer = new DataTransfer();
  if (blob) transfer.items.add(new File([blob], "preview.png", { type: "image/png" }));
  previewInput.files = transfer.files;
  previewReady = Boolean(blob);
  sync();
}

function sync() {
  const isTile = kind.value === "tile";
  for (const block of details.querySelectorAll("[data-tile-only]")) {
    block.hidden = !isTile;
    block.disabled = !isTile;
  }
  const group = details.querySelector("[name=technical_group_id]");
  for (const label of details.querySelectorAll("[data-group]")) {
    const match = Boolean(group) && label.dataset.group === group.value;
    label.hidden = !match;
    if (!match) label.querySelector("input").checked = false;
  }
  const save = details.querySelector("#import-save");
  if (save) {
    save.disabled = !previewReady;
    details.querySelector("#import-save-hint").hidden = previewReady;
  }
}

// Этот обработчик должен сработать раньше запроса HTMX на проверку файла,
// чтобы к новому файлу не приложилось превью прежнего. Модуль выполняется
// до DOMContentLoaded, а HTMX вешает свои обработчики после него.
fileInput.addEventListener("change", async () => {
  const current = ++generation;
  setPreview(null);
  viewer.clear();
  status.textContent = "";
  const file = fileInput.files[0];
  if (!file) return;
  try {
    const geometry = parseSTL(await file.arrayBuffer());
    if (current !== generation) return;
    viewer.show(geometry);
    const blob = await renderPreview(geometry);
    if (current === generation) setPreview(blob);
  } catch (error) {
    if (current === generation) {
      status.textContent = "Браузер не смог показать модель, превью не создано. Без превью ресурс не сохраняется.";
    }
  }
});

kind.addEventListener("change", sync);
details.addEventListener("change", sync);
document.body.addEventListener("htmx:afterSwap", sync);
