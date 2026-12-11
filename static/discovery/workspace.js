const fragmentHeader = "X-DealWatch-Fragment";

function readFragment(markup, selector) {
  const section = new DOMParser().parseFromString(markup, "text/html").querySelector(selector);
  if (!section) throw new Error("Missing response fragment.");
  return section;
}

function plainClick(event) {
  return event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey;
}

function formURL(form) {
  const url = new URL(form.action);
  for (const [key, value] of new FormData(form)) {
    if (value !== "") url.searchParams.set(key, value);
  }
  return url;
}

function enhanceDialog(dialog) {
  const body = dialog.querySelector("[data-dialog-body]");
  const status = dialog.querySelector("[data-dialog-status]");
  let opener;
  let getting;
  let saving = false;
  const viewport = window.visualViewport;

  function syncViewport() {
    if (!viewport || dialog.dataset.kind !== "editor" || !dialog.open) return;
    dialog.style.setProperty("--editor-vv-top", viewport.offsetTop + "px");
    dialog.style.setProperty("--editor-vv-height", viewport.height + "px");
  }

  viewport?.addEventListener("resize", syncViewport);
  viewport?.addEventListener("scroll", syncViewport);

  function display(fragment, invalid = false) {
    body.replaceChildren(fragment);
    document.dispatchEvent(new CustomEvent("dealwatch:editor", { detail: body }));
    dialog.scrollTop = 0;
    const focus = (invalid && body.querySelector("[aria-invalid='true']:not([hidden]), .errorlist"))
      || body.querySelector("[data-dialog-initial]") || body.querySelector("#interaction-title");
    if (focus && !focus.matches("input, select, textarea, button, a, [tabindex]")) focus.tabIndex = -1;
    focus?.focus();
  }

  async function load(url, kind) {
    getting?.abort();
    const request = new AbortController();
    getting = request;
    status.textContent = "Carregando…";
    if (dialog.open) body.inert = true;
    if (!dialog.open) {
      const loading = document.createElement("h2");
      loading.id = "interaction-title";
      loading.tabIndex = -1;
      loading.textContent = { editor: "Alerta", image: "Foto da publicação" }[kind] ?? "Confirmação";
      body.replaceChildren(loading);
      dialog.dataset.kind = kind;
      dialog.setAttribute("aria-label", loading.textContent);
      dialog.showModal();
      syncViewport();
      loading.focus();
    }
    try {
      const response = await fetch(url, {
        headers: { [fragmentHeader]: "dialog" }, signal: request.signal,
      });
      if (response.redirected && !request.signal.aborted) {
        location.assign(response.url);
        return;
      }
      if (!response.ok) throw new Error("Dialog unavailable.");
      const fragment = readFragment(await response.text(), "[data-dialog-content]");
      if (!request.signal.aborted && dialog.open) {
        status.textContent = "";
        body.inert = false;
        display(fragment);
      }
    } catch (error) {
      if (request.signal.aborted) return;
      body.inert = false;
      if (body.querySelector("[data-dialog-content]")) {
        status.textContent = "Não foi possível carregar a configuração. Seu preenchimento foi preservado.";
      } else {
        status.textContent = "Não foi possível abrir a janela.";
        const retry = document.createElement("a");
        retry.className = "button button--outline";
        retry.href = url;
        retry.textContent = "Abrir página";
        const cancel = document.createElement("button");
        cancel.type = "button";
        cancel.className = "button button--ghost";
        cancel.dataset.closeDialog = "";
        cancel.textContent = "Cancelar";
        body.replaceChildren(body.firstChild, cancel, retry);
        cancel.focus();
      }
    }
  }

  document.addEventListener("click", event => {
    const link = event.target.closest("[data-open-dialog]");
    if (!link || !plainClick(event)) return;
    const url = new URL(link.href);
    if (url.origin !== location.origin) return;
    event.preventDefault();
    opener = link;
    load(url, link.dataset.openDialog);
  });

  document.addEventListener("submit", event => {
    const form = event.target;
    if (!form.matches("[data-history-selection]") || event.defaultPrevented) return;
    event.preventDefault();
    const url = new URL(form.action);
    url.search = new URLSearchParams(new FormData(form));
    opener = event.submitter;
    load(url, "confirmation");
  });

  dialog.addEventListener("click", event => {
    if (!event.target.closest("[data-close-dialog]")) return;
    event.preventDefault();
    if (!saving) dialog.close();
  });

  dialog.addEventListener("cancel", event => {
    if (saving) event.preventDefault();
  });
  dialog.addEventListener("close", () => {
    getting?.abort();
    body.replaceChildren();
    body.inert = false;
    status.textContent = "";
    opener?.focus();
  });

  dialog.addEventListener("submit", async event => {
    if (event.defaultPrevented) return;
    const form = event.target;
    if (form.matches("[data-model-picker]")) {
      event.preventDefault();
      load(formURL(form), "editor");
      return;
    }
    if (!form.matches("[data-dialog-form]")) return;
    event.preventDefault();
    if (saving) return;
    getting?.abort();
    const data = new FormData(form);
    const submit = event.submitter;
    saving = true;
    if (submit) submit.disabled = true;
    status.textContent = "Enviando…";
    try {
      const response = await fetch(form.action, {
        method: "POST", body: data, headers: { [fragmentHeader]: "dialog" },
      });
      const destination = response.headers.get("X-DealWatch-Location");
      if (response.status === 204 && destination && new URL(destination, location.href).origin === location.origin) {
        location.assign(destination);
        return;
      }
      if (response.redirected) {
        location.assign(response.url);
        return;
      }
      if (response.status !== 422) throw new Error("Action failed.");
      display(readFragment(await response.text(), "[data-dialog-content]"), true);
      status.textContent = "Revise os campos indicados.";
    } catch {
      status.textContent = "Não foi possível confirmar a operação. Confira o estado antes de tentar novamente.";
    } finally {
      saving = false;
      if (submit?.isConnected) submit.disabled = false;
    }
  });
}

function enhanceHistory(form) {
  const results = document.querySelector("[data-history-results]");
  const status = document.querySelector("[data-history-status]");
  const retry = document.querySelector("[data-history-retry]");
  const clear = form.querySelector("[data-history-clear]");
  const searchInput = form.elements.namedItem("q");
  function syncClear() {
    const hasFilters = [...new FormData(form).values()].some(value => value !== "");
    if (!hasFilters && document.activeElement === clear) searchInput.focus();
    clear.hidden = !hasFilters;
  }
  const options = form.querySelector(".history-options");
  const compact = matchMedia("(max-width: 37rem)");
  function fitOptions() {
    options.open = !compact.matches || [...options.querySelectorAll("select")].some(field => field.value);
  }
  fitOptions();
  compact.addEventListener("change", fitOptions);
  let timer;
  let pending;
  let next;

  function cancel() {
    clearTimeout(timer);
    pending?.abort();
    retry.hidden = true;
  }

  async function search(url, navigate) {
    cancel();
    next = [url, navigate];
    const request = new AbortController();
    pending = request;
    results.setAttribute("aria-busy", "true");
    status.textContent = "Atualizando histórico…";
    try {
      const response = await fetch(url, {
        headers: { [fragmentHeader]: "history" }, signal: request.signal,
      });
      if (request.signal.aborted) return;
      if (response.redirected) {
        location.assign(response.url);
        return;
      }
      if (!response.ok) throw new Error("History unavailable.");
      const fragment = readFragment(await response.text(), "[data-history-fragment]");
      if (request.signal.aborted) return;
      const paging = results.querySelector("[data-history-pages]")?.contains(document.activeElement);
      results.replaceChildren(fragment);
      bindPageSelection(fragment);
      if (navigate && url.href !== location.href) history.pushState(null, "", url);
      syncClear();
      status.textContent = "";
      if (paging) {
        const title = document.getElementById("history-title");
        title.tabIndex = -1;
        title.focus({ preventScroll: true });
        title.scrollIntoView({ block: "nearest" });
      }
    } catch (error) {
      if (request.signal.aborted) return;
      retry.hidden = false;
      status.textContent = "Não foi possível atualizar. Os resultados anteriores continuam visíveis.";
    } finally {
      if (pending === request) results.removeAttribute("aria-busy");
    }
  }

  function restore(url) {
    for (const field of form.elements) {
      if (field.name) field.value = url.searchParams.get(field.name) ?? "";
    }
    if ([...options.querySelectorAll("select")].some(field => field.value)) options.open = true;
    syncClear();
  }

  form.querySelector("[data-history-submit]").hidden = true;
  form.classList.add("history-filters--enhanced");
  form.addEventListener("submit", event => {
    event.preventDefault();
    search(formURL(form), true);
  });
  function schedule(event) {
    if (event.target.name !== "q" || event.isComposing) return;
    cancel();
    syncClear();
    timer = setTimeout(() => search(formURL(form), true), 400);
  }
  form.addEventListener("input", schedule);
  form.addEventListener("compositionend", schedule);
  form.addEventListener("change", event => {
    if (!event.target.matches("select")) return;
    syncClear();
    search(formURL(form), true);
  });

  document.addEventListener("click", event => {
    const link = event.target.closest("[data-history-clear], [data-history-pages] a");
    if (!link || !plainClick(event)) return;
    event.preventDefault();
    const url = new URL(link.href);
    restore(url);
    search(url, true);
  });
  window.addEventListener("popstate", () => {
    const url = new URL(location.href);
    restore(url);
    search(url, false);
  });
  retry.addEventListener("click", () => search(...next));
}

const dialog = document.querySelector("[data-workspace-dialog]");
if (dialog?.showModal) enhanceDialog(dialog);
const filters = document.querySelector("[data-history-form]");
if (filters) enhanceHistory(filters);

const account = document.querySelector("[data-account-menu]");
if (account) {
  const trigger = account.querySelector("summary");
  account.addEventListener("keydown", event => {
    if (event.key !== "Escape" || !account.open) return;
    event.preventDefault();
    account.open = false;
    trigger.focus();
  });
  document.addEventListener("click", event => {
    if (!account.open || account.contains(event.target)) return;
    if (account.contains(document.activeElement)) trigger.focus();
    account.open = false;
  });
}

for (const dismiss of document.querySelectorAll("[data-message-dismiss]")) {
  dismiss.hidden = false;
  dismiss.addEventListener("click", () => {
    const message = dismiss.closest(".app-message");
    const next = message.nextElementSibling?.querySelector("[data-message-dismiss]");
    const heading = document.querySelector("#main h1");
    if (document.activeElement === dismiss) {
      if (next) next.focus();
      else if (heading) {
        heading.tabIndex = -1;
        heading.focus({ preventScroll: true });
      }
    }
    message.remove();
  });
}

function bindPageSelection(root) {
  const selectPage = root.querySelector("[data-select-page]");
  if (!selectPage) return;
  selectPage.hidden = false;
  selectPage.addEventListener("click", () => {
    const checks = [...selectPage.form.querySelectorAll('input[name="delivery"]')];
    const select = checks.some(input => !input.checked);
    for (const input of checks) input.checked = select;
    selectPage.textContent = select ? "Desmarcar página atual" : "Selecionar página atual";
  });
  selectPage.form.addEventListener("change", () => {
    const unchecked = selectPage.form.querySelector('input[name="delivery"]:not(:checked)');
    selectPage.textContent = unchecked ? "Selecionar página atual" : "Desmarcar página atual";
  });
}

bindPageSelection(document);

document.addEventListener("error", event => {
  const image = event.target;
  if (!(image instanceof HTMLImageElement) || !image.matches("[data-private-photo]")) return;
  image.removeAttribute("data-private-photo");
  image.src = image.dataset.placeholder;
  image.alt = "";
}, true);
