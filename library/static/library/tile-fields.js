// Показывает коллекции только выбранной технической группы. Отметки скрытых
// коллекций снимаются: сервер не примет коллекцию чужой группы.
export function syncCollections(root) {
  const group = root.querySelector("[name=technical_group_id]");
  for (const label of root.querySelectorAll("[data-group]")) {
    const match = Boolean(group) && label.dataset.group === group.value;
    label.hidden = !match;
    if (!match) label.querySelector("input").checked = false;
  }
}
