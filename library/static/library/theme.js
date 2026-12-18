// Подключается в <head> без defer: тема должна встать до первой отрисовки.
const KEY = "terrainflow-theme";
const root = document.documentElement;

root.dataset.theme =
  localStorage.getItem(KEY) ||
  (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");

document.addEventListener("click", (event) => {
  if (!event.target.closest("#theme-toggle")) return;
  root.dataset.theme = root.dataset.theme === "dark" ? "light" : "dark";
  localStorage.setItem(KEY, root.dataset.theme);
});
