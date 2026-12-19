// Окна справочников. Сервер помечает окно data-open, когда оно должно быть
// открыто сразу: адрес с ?mode=create или отказ при сохранении.
function openMarked() {
  document.querySelector("dialog[data-open]:not([open])")?.showModal();
}

document.addEventListener("DOMContentLoaded", openMarked);
document.addEventListener("htmx:afterSettle", openMarked);
document.addEventListener("click", (event) => {
  const opener = event.target.closest("[data-dialog]");
  if (opener) document.getElementById(opener.dataset.dialog).showModal();
  event.target.closest("[data-close]")?.closest("dialog").close();
});
