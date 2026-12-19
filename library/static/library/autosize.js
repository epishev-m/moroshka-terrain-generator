// Поле описания растёт вместе с текстом: полосы прокрутки в нём нет.
function fit(area) {
  // У скрытого поля высоты текста нет: подгонка сожмёт его в ноль.
  if (!area.offsetParent) return;
  area.style.height = "auto";
  area.style.height = `${area.scrollHeight + area.offsetHeight - area.clientHeight}px`;
}

// Вызывается повторно после каждого ответа сервера: поля приходят с ним заново.
export function autosize(root) {
  for (const area of root.querySelectorAll("textarea.autosize")) {
    fit(area);
    if (area.dataset.autosize) continue;
    area.dataset.autosize = "on";
    area.addEventListener("input", () => fit(area));
  }
}
