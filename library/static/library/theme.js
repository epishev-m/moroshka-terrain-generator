// Подключается в <head> без defer: тема и ширина меню должны встать до первой отрисовки.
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

const NAV_KEY = "terrainflow-nav";
if (localStorage.getItem(NAV_KEY) === "collapsed") root.dataset.nav = "collapsed";

document.addEventListener("click", (event) => {
  if (!event.target.closest("#nav-toggle")) return;
  const collapsed = root.dataset.nav !== "collapsed";
  if (collapsed) root.dataset.nav = "collapsed";
  else delete root.dataset.nav;
  localStorage.setItem(NAV_KEY, collapsed ? "collapsed" : "open");
  announceNav();
});

function announceNav() {
  document.getElementById("nav-toggle")?.setAttribute("aria-expanded", String(root.dataset.nav !== "collapsed"));
}
document.addEventListener("DOMContentLoaded", announceNav);
