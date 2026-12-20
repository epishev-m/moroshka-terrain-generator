import { createViewer } from "../library/viewer.js";
import { assemble, centre, whenLoaded } from "./preview.js";

const dialog = document.getElementById("step-dialog");
const title = document.getElementById("step-title");
const stage = dialog.querySelector(".viewer");
const kind = dialog.querySelector(".step-kind");
const note = dialog.querySelector(".step-note");
const expand = dialog.querySelector("[data-expand]");

const KINDS = {
  base: ["Модель основы", ""],
  actual: ["Рассчитанная геометрия", "Рассчитанная геометрия · Проверки CAD не подтверждают посадку при печати"],
  preview: ["Предварительный вид", "Предварительный вид · Расчёт не выполнен, геометрия может отличаться от результата"],
  failed: ["Не удалось загрузить модель", ""],
  empty: ["Геометрии нет", ""],
};

let viewer;
let describe;
let drawn;

function showKind(state) {
  stage.dataset.kind = state;
  [kind.textContent, note.textContent] = KINDS[state] ?? ["", ""];
}

export function refreshStep() {
  if (!dialog.open) return;
  const step = describe();
  if (!step) return dialog.close();
  title.textContent = step.title + " · 3D";
  const key = JSON.stringify([step.parts, step.kind]);
  if (key === drawn) return;
  drawn = key;
  viewer.clear();
  if (!step.parts.length) return showKind("empty");
  showKind("");
  whenLoaded(step.parts).then(
    () => {
      if (drawn !== key || !dialog.open) return;
      viewer.show(centre(assemble(step.parts)));
      showKind(step.kind);
    },
    () => {
      if (drawn === key && dialog.open) showKind("failed");
    },
  );
}

export function openStep(read) {
  describe = read;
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
  if (button === expand) setExpanded(!dialog.classList.contains("full"));
  else if ("close" in button.dataset) dialog.close();
});

dialog.addEventListener("close", () => {
  drawn = null;
  viewer.clear();
});
