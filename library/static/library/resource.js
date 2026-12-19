import { createViewer, parseSTL, renderPreview } from "./viewer.js";
import { syncCollections } from "./tile-fields.js";

const form = document.getElementById("resource-form");
if (form) {
  syncCollections(form);
  form.addEventListener("change", () => syncCollections(form));
}

// У выреза, перенесённого из полей модуля, превью нет: карточка рисует его
// при первом открытии и отдаёт серверу.
async function savePreview(container, geometry) {
  try {
    const data = new FormData();
    data.set("csrfmiddlewaretoken", container.dataset.csrf);
    data.set("preview", await renderPreview(geometry), "preview.png");
    await fetch(container.dataset.previewUrl, { method: "POST", body: data });
  } catch (error) {
    // Без превью карточка работает, попытка повторится при следующем открытии.
  }
}

async function open(container) {
  const status = container.nextElementSibling;
  const preview = container.querySelector("img");
  try {
    const response = await fetch(container.dataset.model);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const geometry = parseSTL(await response.arrayBuffer());
    const viewer = createViewer(container);
    preview?.remove();
    viewer.show(geometry);
    if (container.dataset.previewUrl) savePreview(container, geometry);
  } catch (error) {
    status.textContent = preview
      ? "Браузер не смог показать модель в 3D. Показано превью."
      : "Браузер не смог показать модель в 3D.";
    status.hidden = false;
  }
}

for (const container of document.querySelectorAll(".viewer[data-model]")) open(container);
