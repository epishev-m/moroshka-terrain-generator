import { createViewer, parseSTL } from "./viewer.js";
import { syncCollections } from "./tile-fields.js";

const form = document.getElementById("resource-form");
if (form) {
  syncCollections(form);
  form.addEventListener("change", () => syncCollections(form));
}

const container = document.getElementById("resource-viewer");
const status = document.getElementById("resource-viewer-status");

// Пока модель не показана, в окне остаётся превью. Оно же остаётся при ошибке.
try {
  const response = await fetch(container.dataset.model);
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const geometry = parseSTL(await response.arrayBuffer());
  const viewer = createViewer(container);
  container.querySelector("img").remove();
  viewer.show(geometry);
  status.textContent = "Модель центрируется только в кадре, файл не меняется. Вращение — левой кнопкой мыши, масштаб — колесом, сдвиг — правой кнопкой.";
} catch (error) {
  status.textContent = "Браузер не смог показать модель в 3D. Показано превью.";
}
