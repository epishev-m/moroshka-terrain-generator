// Окно выбора модели из каталога. Его открывает любая кнопка с data-pick-open,
// значение атрибута называет ссылку, для которой выбирают модель: model или cutter.
// Список моделей присылает сервер по событию refresh на форме поиска.
export function setupPicker(onPick) {
  const dialog = document.getElementById("picker-dialog");
  if (!dialog) return;
  const form = document.getElementById("picker-form");
  let slot = "model";

  document.addEventListener("click", (event) => {
    const opener = event.target.closest("[data-pick-open]");
    if (opener) {
      slot = opener.dataset.pickOpen;
      dialog.showModal();
      window.htmx.trigger(form, "refresh");
      return;
    }
    const picked = event.target.closest("#picker-results [data-pick-model]");
    if (picked) {
      dialog.close();
      onPick(slot, picked.dataset.pickModel, picked.dataset.modelUrl, picked.dataset.modelName);
    } else if (event.target.closest("#picker-dialog [data-close]")) {
      dialog.close();
    }
  });
  // Enter в поиске не должен уводить со страницы: список обновляет HTMX.
  form.addEventListener("submit", (event) => event.preventDefault());
}
