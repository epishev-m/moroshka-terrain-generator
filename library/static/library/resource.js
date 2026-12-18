import { createViewer, parseSTL } from "./viewer.js";
import { syncCollections } from "./tile-fields.js";

const form = document.getElementById("resource-form");
if (form) {
  syncCollections(form);
  form.addEventListener("change", () => syncCollections(form));
}

const container = document.getElementById("resource-viewer");
const status = document.getElementById("resource-viewer-status");

const tabs = document.getElementById("viewer-tabs");
const HINT = "Модель центрируется только в кадре, файл не меняется. Вращение — левой кнопкой мыши, масштаб — колесом, сдвиг — правой кнопкой.";

async function load(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return parseSTL(await response.arrayBuffer());
}

// Пока модель не показана, в окне остаётся превью. Оно же остаётся при ошибке.
try {
  const models = { element: await load(container.dataset.model) };
  const viewer = createViewer(container);
  container.querySelector("img").remove();
  viewer.show(models.element);
  status.textContent = HINT;

  // Вкладки есть только у элемента с вырезом. Вырез загружается при первом открытии.
  tabs?.addEventListener("click", async (event) => {
    const button = event.target.closest("button[data-model]");
    if (!button) return;
    const name = button.dataset.model;
    try {
      models[name] ??= await load(container.dataset[name]);
    } catch (error) {
      status.textContent = "Браузер не смог показать вырез в 3D.";
      return;
    }
    for (const other of tabs.querySelectorAll("button")) other.classList.toggle("on", other === button);
    viewer.show(models[name]);
    status.textContent = HINT;
  });
} catch (error) {
  status.textContent = "Браузер не смог показать модель в 3D. Показано превью.";
}
