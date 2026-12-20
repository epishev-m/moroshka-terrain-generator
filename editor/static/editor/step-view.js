// Окно просмотра шага. Поведение перенесено из mockups/editor.html, без размещения и выбора грани.

import * as THREE from "three";
import { createViewer } from "../library/viewer.js";
import { assemble, centre, whenLoaded } from "./preview.js";

const dialog = document.getElementById("step-dialog");
const title = document.getElementById("step-title");
const stage = dialog.querySelector(".viewer");
const kind = dialog.querySelector(".step-kind");
const note = dialog.querySelector(".step-note");
const expand = dialog.querySelector("[data-expand]");
const modes = [...dialog.querySelectorAll("[data-mode]")];

const KINDS = {
  actual: ["Рассчитанная геометрия", "Рассчитанная геометрия · Проверки CAD не подтверждают посадку при печати"],
  preview: ["Предварительный вид", "Предварительный вид · Расчёт не выполнен, геометрия может отличаться от результата"],
  failed: ["Не удалось загрузить модель", ""],
  empty: ["Геометрии нет", ""],
};

let viewer;
let describe;
let step;
let mode;
let drawn;
let layers;

function showMode() {
  if (!step[mode].parts.length) mode = "after";
  for (const button of modes) {
    button.setAttribute("aria-pressed", String(button.dataset.mode === mode));
    button.disabled = !step[button.dataset.mode].parts.length;
  }
  const state = !step.after.parts.length ? "empty" : !layers ? stage.dataset.kind : step[mode].exact ? "actual" : "preview";
  if (layers) {
    layers.before.visible = mode === "before";
    layers.after.visible = mode === "after";
    viewer.render();
  }
  if (!KINDS[state]) return;
  stage.dataset.kind = state;
  [kind.textContent, note.textContent] = KINDS[state];
}

// Обе стороны стоят в одном кадре: при переключении «До» и «После» камера и модель не смещаются.
function build() {
  layers = { before: assemble(step.before.parts), after: assemble(step.after.parts) };
  viewer.show(centre(new THREE.Group().add(layers.before, layers.after)));
  showMode();
}

export function refreshStep() {
  if (!dialog.open) return;
  step = describe();
  if (!step) return dialog.close();
  title.textContent = step.title + " · 3D";
  const key = JSON.stringify([step.before.parts, step.after.parts]);
  if (key === drawn) return showMode();
  drawn = key;
  layers = null;
  viewer.clear();
  stage.dataset.kind = "";
  kind.textContent = note.textContent = "";
  showMode();
  whenLoaded([...step.before.parts, ...step.after.parts]).then(
    () => {
      if (drawn === key && dialog.open) build();
    },
    () => {
      if (drawn !== key) return;
      stage.dataset.kind = "failed";
      showMode();
    },
  );
}

export function openStep(read) {
  describe = read;
  mode = "after";
  drawn = null;
  setExpanded(false);
  dialog.showModal();
  viewer ??= createViewer(stage);
  refreshStep();
}

function setExpanded(on) {
  dialog.classList.toggle("full", on);
  expand.title = on ? "Свернуть" : "Развернуть";
  expand.setAttribute("aria-label", expand.title);
}

dialog.addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  if (button.dataset.mode) {
    mode = button.dataset.mode;
    showMode();
  } else if (button === expand) setExpanded(!dialog.classList.contains("full"));
  else if ("close" in button.dataset) dialog.close();
});

dialog.addEventListener("close", () => {
  layers = null;
  viewer.clear();
});
