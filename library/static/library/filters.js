// Выпадающие списки фильтров над карточками каталога и заготовок.
const form = document.getElementById("filters");
const drops = [...form.querySelectorAll("details.drop")];

function closeAll(except) {
  for (const drop of drops) if (drop !== except) drop.open = false;
}

for (const drop of drops) {
  drop.addEventListener("toggle", () => {
    if (drop.open) closeAll(drop);
  });
}
document.addEventListener("click", (event) => {
  if (!event.target.closest("details.drop")) closeAll();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") closeAll();
});
