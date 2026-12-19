import { autosize } from "./autosize.js";
import "./card-navigation.js";

function show(dialog) {
  dialog.showModal();
  autosize(dialog);
}

function openMarked() {
  for (const dialog of document.querySelectorAll("dialog[data-open]:not([open])")) {
    show(dialog);
  }
}

// Перехватываем переход до обработчика hx-boost на ссылке.
document.addEventListener("click", (event) => {
  const opener = event.target.closest("[data-dialog]");
  if (opener) {
    event.preventDefault();
    event.stopPropagation();
    show(document.getElementById(opener.dataset.dialog));
    return;
  }
}, true);

document.addEventListener("DOMContentLoaded", openMarked);
document.addEventListener("htmx:afterSettle", openMarked);
document.addEventListener("click", (event) => {
  event.target.closest("[data-close]")?.closest("dialog").close();
});

// Escape возвращает тот же список и адрес, что и кнопка закрытия.
document.addEventListener("cancel", (event) => {
  const close = event.target.querySelector("[data-record-close]");
  if (close) {
    event.preventDefault();
    close.click();
  }
}, true);
