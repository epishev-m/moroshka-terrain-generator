// Выпадающие списки фильтров над карточками каталога и заготовок.
const form = document.getElementById("filters");
const drops = [...form.querySelectorAll("details.drop")];

function closeAll(except) {
  for (const drop of drops) if (drop !== except) drop.open = false;
}

function positionList(drop) {
  const list = drop.querySelector(".list");
  list.style.left = "0px";
  const overflow = list.getBoundingClientRect().right - document.documentElement.clientWidth + 12;
  if (overflow > 0) list.style.left = `-${overflow}px`;
}

for (const drop of drops) {
  drop.addEventListener("toggle", () => {
    if (!drop.open) return;
    closeAll(drop);
    positionList(drop);
  });
}
const layout = new ResizeObserver(() => drops.filter(drop => drop.open).forEach(positionList));
layout.observe(form);
for (const drop of drops) layout.observe(drop);
document.addEventListener("click", (event) => {
  if (!event.target.closest("details.drop")) closeAll();
});
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  const active = drops.find(drop => drop.open && drop.contains(document.activeElement));
  closeAll();
  active?.querySelector("summary").focus();
});
