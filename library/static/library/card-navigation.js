// В открытой карточке одна форма правки. HTMX может заменить её вместе со списком.
let pending = null;
let timer;
let saving;

async function drain() {
  while (pending) {
    const form = pending;
    pending = null;
    const status = form.querySelector("[data-save-status]");
    const data = new FormData(form);
    // Замена файла подтверждается отдельно после проверки и подготовки превью.
    data.delete("stl");
    data.delete("preview");
    try {
      const response = await fetch(form.getAttribute("action") || location.href, {
        method: "POST", body: data, headers: { "X-Autosave": "1" },
      });
      if (response.status === 422) throw new Error(await response.text());
      if (response.status !== 204) throw new Error();
      status.textContent = "Сохранено";
      if (data.get("action") === "update_group") {
        document.getElementById("record-title").textContent = data.get("name").trim();
      }
    } catch (error) {
      if (pending) continue;
      status.textContent = "Не сохранено. " + (error.message || "Проверьте соединение и повторите изменение.");
      status.classList.add("failed");
      pending = form;
      return false;
    }
  }
  return true;
}

function flush() {
  clearTimeout(timer);
  saving ??= drain().finally(() => { saving = null; });
  return saving;
}

document.addEventListener("input", event => {
  const form = event.target.closest("form[data-autosave]");
  if (!form || event.target.type === "file") return;
  pending = form;
  const status = form.querySelector("[data-save-status]");
  status.classList.remove("failed");
  status.textContent = "Сохраняем…";
  clearTimeout(timer);
  if (event.target.matches("textarea, input[type=text]")) timer = setTimeout(flush, 300);
  else flush();
});

document.addEventListener("click", async event => {
  const link = event.target.closest("a[href]");
  if (!link || link.hasAttribute("data-dialog") || event.button !== 0 ||
      event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
  const related = link.hasAttribute("data-related-card");
  if (!related && !pending && !saving) return;
  event.preventDefault();
  event.stopPropagation();
  const destination = new URL(link.href);
  if (related) destination.searchParams.set("back", location.pathname + location.search);
  if (await flush()) location.assign(destination);
  else {
    const dialog = document.getElementById("leave-dialog");
    if (dialog.open) return;
    dialog.returnValue = "";
    dialog.addEventListener("close", () => {
      if (dialog.returnValue !== "leave") return;
      pending = null;
      location.assign(destination);
    }, { once: true });
    dialog.showModal();
  }
}, true);

document.addEventListener("submit", async event => {
  const form = event.target;
  const button = event.submitter;
  if (form.matches("[data-autosave]")) {
    event.preventDefault();
    event.stopPropagation();
    await flush();
    return;
  }
  if (form.method !== "post" || (!pending && !saving)) return;
  event.preventDefault();
  event.stopPropagation();
  if (await flush()) form.requestSubmit(button || undefined);
}, true);

window.addEventListener("beforeunload", event => {
  if (pending || saving) event.preventDefault();
});

export async function replaceFile(form) {
  if (form.reportValidity() && await flush()) form.submit();
}
