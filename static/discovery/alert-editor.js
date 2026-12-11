export function termKey(value) {
  return value.toLowerCase().replaceAll("ß", "ss").replaceAll("ς", "σ")
    .normalize("NFKD").replace(/\p{Mark}/gu, "").match(/[\p{Letter}\p{Number}]+/gu)?.join(" ") ?? "";
}

export function splitTerms(value) {
  return value.split(/[\n|]+/u).map(term => term.trim()).filter(Boolean);
}

export function formatMoney(value) {
  const input = value.trim();
  if (!input) return "";
  if (input.length > 32) return null;
  const match = /^(?:R\$\s*)?(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d{1,2}))?$/u.exec(input);
  if (!match) return null;
  const whole = BigInt(match[1].replaceAll(".", ""));
  const fraction = (match[2] ?? "").padEnd(2, "0");
  if (whole * 100n + BigInt(fraction) > 9223372036854775807n) return null;
  const formatted = whole.toString().replace(/\B(?=(\d{3})+(?!\d))/gu, ".") + "," + fraction;
  if (formatted.length <= 20) return formatted;
  const ungrouped = whole.toString() + "," + fraction;
  if (ungrouped.length <= 20) return ungrouped;
  return fraction === "00" && whole.toString().length <= 20 ? whole.toString() : null;
}

export function ruleWarnings(required, alternative, excluded) {
  const forbidden = new Set(excluded.map(termKey));
  const requiredConflicts = required.filter(term => forbidden.has(termKey(term)));
  const alternativeConflicts = alternative.filter(term => forbidden.has(termKey(term)));
  return [
    requiredConflicts.length ? "Obrigatórios e também excluídos: " + requiredConflicts.join(", ") + ". Isso impede correspondências." : "",
    alternativeConflicts.length ? (
      alternativeConflicts.length === alternative.length
        ? "Todas as alternativas estão excluídas. Isso impede correspondências."
        : "Alternativas também excluídas: " + alternativeConflicts.join(", ") + ". Elas não podem gerar correspondências."
    ) : "",
  ].filter(Boolean);
}

const fieldGuide = {
  required_terms: ["O que precisa aparecer?", "Todos os termos precisam aparecer na publicação."],
  alternative_terms: ["O que também pode aparecer?", "Se você preencher este campo, pelo menos uma alternativa deve aparecer."],
  excluded_terms: ["O que deve ficar de fora?", "Qualquer termo desta lista descarta a publicação."],
};

if (typeof document !== "undefined") {
  enhanceRegion(document);
  document.addEventListener("dealwatch:editor", event => enhanceRegion(event.detail));
}

function enhanceRegion(root) {
  const form = root.querySelector(".alert-editor");
  if (form) enhanceEditor(form);
}

function enhanceEditor(form) {
  const preview = form.querySelector("[data-rule-preview]");
  const output = form.querySelector("[data-rule-output]");
  const warning = form.querySelector("[data-rule-conflict]");
  const money = form.querySelector("[data-money]");
  const unconfirmed = form.elements.namedItem("allow_unconfirmed_price");
  let dirty = false;
  const tags = [...form.querySelectorAll("[data-tags]")].map(source => enhanceTags(source, () => {
    dirty = true;
    tester?.invalidate();
    updateSummary();
  }));
  const tester = enhanceTester(form, prepareRules);
  form.addEventListener("input", event => {
    if (event.target.closest("[data-alert-tester]")) return;
    dirty = true;
    if (event.target.matches("[data-tag-draft], [data-tags], [data-money]")) tester?.invalidate();
  });
  form.addEventListener("change", event => {
    if (!event.target.closest("[data-alert-tester]")) dirty = true;
    if (event.target === unconfirmed) {
      tester?.invalidate();
      updateSummary();
    }
  });
  form.closest("[data-dialog-content]")?.querySelector("[data-model-picker]")?.addEventListener("submit", event => {
    if (dirty && !window.confirm("Substituir o preenchimento atual pela configuração selecionada?")) {
      event.preventDefault();
    }
  });

  function updateSummary() {
    const [required, alternative, excluded] = tags.map(widget => widget.terms());
    const price = formatMoney(money.value);
    const rules = [];
    if (required.length) rules.push("exige todos: " + required.join(", "));
    if (alternative.length) rules.push("aceita ao menos um: " + alternative.join(", "));
    if (excluded.length) rules.push("exclui qualquer um: " + excluded.join(", "));
    if (price) rules.push("limita a R$ " + price + (unconfirmed.checked
      ? " quando o preço puder ser confirmado" : ", com preço total identificado"));
    if (price === "") rules.push("sem preço máximo");
    output.textContent = required.length || alternative.length
      ? "A regra " + rules.join(", ") + "."
      : "Adicione pelo menos um termo obrigatório ou alternativo para definir a regra.";
    const warnings = ruleWarnings(required, alternative, excluded);
    if (price === null) warnings.push("Revise o preço máximo. Exemplo de formato: R$ 1.999,90.");
    warning.textContent = warnings.join(" ");
    warning.hidden = !warnings.length;
    tags[2].suggest(required.length + alternative.length > 0);
  }

  // Validate complete, untruncated values on the server.
  money.removeAttribute("maxlength");
  money.addEventListener("blur", () => {
    const value = formatMoney(money.value);
    if (value !== null) money.value = value;
    updateSummary();
  });
  money.addEventListener("input", updateSummary);
  function prepareRules() {
    const invalid = tags.find(widget => !widget.flush());
    if (invalid) {
      invalid.focus();
      return false;
    }
    const value = formatMoney(money.value);
    if (value !== null) money.value = value;
    return true;
  }
  form.addEventListener("submit", event => {
    if (!prepareRules()) event.preventDefault();
    else tester?.cancel();
  });
  preview.hidden = false;
  updateSummary();
}

function enhanceTester(form, prepareRules) {
  const panel = form.querySelector("[data-alert-tester]");
  if (!panel) return null;

  const sample = panel.querySelector("textarea");
  const run = panel.querySelector("[data-test-run]");
  const status = panel.querySelector("[data-test-status]");
  const output = panel.querySelector("[data-test-output]");
  let pending;

  function cancel() {
    pending?.abort();
    pending = undefined;
    run.removeAttribute("aria-disabled");
    output.removeAttribute("aria-busy");
  }

  function invalidate() {
    if (!pending && !output.childElementCount) return;
    cancel();
    output.replaceChildren();
    status.textContent = "As informações mudaram. Execute o teste novamente.";
  }

  form.elements.namedItem("match_mode").addEventListener("change", invalidate);
  sample.addEventListener("input", () => {
    sample.removeAttribute("aria-invalid");
    invalidate();
  });
  panel.querySelector("[data-test-clear]").addEventListener("click", () => {
    cancel();
    sample.value = "";
    sample.removeAttribute("aria-invalid");
    output.replaceChildren();
    status.textContent = "Texto removido.";
    sample.focus();
  });
  panel.addEventListener("toggle", () => {
    if (!panel.open && pending) {
      cancel();
      status.textContent = "";
    }
  });

  run.addEventListener("click", async () => {
    if (pending) return;
    if (!sample.value.trim()) {
      status.textContent = "Cole o texto de uma publicação para testar.";
      sample.setAttribute("aria-invalid", "true");
      sample.focus();
      return;
    }
    if (!prepareRules()) {
      status.textContent = "Revise o termo indicado antes de testar.";
      return;
    }

    const fields = new URLSearchParams();
    for (const name of ["csrfmiddlewaretoken", "required_terms", "alternative_terms", "excluded_terms", "max_price", "match_mode"]) {
      fields.set(name, form.elements.namedItem(name).value);
    }
    fields.set("allow_unconfirmed_price", String(form.elements.namedItem("allow_unconfirmed_price").checked));
    fields.set("sample", sample.value);
    const request = new AbortController();
    pending = request;
    const deadline = setTimeout(() => request.abort(), 10000);
    run.setAttribute("aria-disabled", "true");
    output.replaceChildren();
    output.setAttribute("aria-busy", "true");
    status.textContent = "Avaliando regras…";
    try {
      const response = await fetch(panel.dataset.url, { method: "POST", body: fields, signal: request.signal });
      if (response.redirected || response.status === 403) {
        if (pending === request) status.textContent = "Sua sessão pode ter expirado. Abra outra aba para entrar novamente e repita o teste.";
        return;
      }
      const documentFragment = new DOMParser().parseFromString(await response.text(), "text/html");
      const result = documentFragment.querySelector("[data-alert-test-result]");
      if (![200, 413, 415, 422].includes(response.status) || !result) throw new Error("Test result unavailable.");
      if (pending !== request || !form.isConnected) return;
      output.replaceChildren(result);
      status.textContent = result.querySelector("h3")?.textContent.trim() ?? "Confira o resultado abaixo.";
    } catch {
      if (pending === request) {
        status.textContent = "Não foi possível executar o teste. Verifique a conexão e tente novamente.";
      }
    } finally {
      clearTimeout(deadline);
      if (pending === request) cancel();
    }
  });

  panel.hidden = false;
  return { cancel, invalidate };
}

function enhanceTags(source, onChange) {
  const field = source.closest(".field");
  const label = field.querySelector("label");
  const box = document.createElement("div");
  const list = document.createElement("ul");
  const entry = document.createElement("div");
  const input = document.createElement("input");
  const add = document.createElement("button");
  const help = document.createElement("details");
  const helpLabel = document.createElement("summary");
  const hint = document.createElement("p");
  const suggestions = document.createElement("div");
  const feedback = document.createElement("p");
  const fallbackHelp = document.getElementById(source.id + "_helptext");
  if (fallbackHelp) fallbackHelp.hidden = true;
  const errorIds = (source.getAttribute("aria-describedby") ?? "").split(/\s+/u)
    .filter(id => id && id !== fallbackHelp?.id);
  const terms = new Map();
  splitTerms(source.value).forEach(term => {
    const key = termKey(term);
    if (key && !terms.has(key)) terms.set(key, term);
  });

  box.className = "tag-editor";
  list.className = "tag-list";
  entry.className = "tag-entry";
  input.id = source.id + "_tag";
  input.type = "text";
  input.dataset.tagDraft = "";
  input.autocomplete = "off";
  input.placeholder = fieldGuide[source.name][0];
  add.className = "button button--outline button--small";
  add.type = "button";
  add.textContent = "Adicionar";
  hint.id = source.id + "_keyboard_hint";
  hint.className = "field-help tag-feedback";
  hint.textContent = fieldGuide[source.name][1] + " Pressione Enter ou use Adicionar.";
  helpLabel.textContent = "Como funciona?";
  helpLabel.setAttribute("aria-label", "Como funciona: " + label.textContent.trim());
  help.className = "tag-help field-help";
  help.append(helpLabel, hint);
  suggestions.className = "tag-suggestions";
  suggestions.hidden = true;
  feedback.id = source.id + "_feedback";
  feedback.className = "field-help tag-feedback";
  feedback.setAttribute("role", "status");
  input.setAttribute("aria-describedby", [...errorIds, feedback.id].join(" "));
  if (source.getAttribute("aria-invalid")) input.setAttribute("aria-invalid", "true");

  function render() {
    list.replaceChildren();
    list.hidden = !terms.size;
    for (const [key, term] of terms) {
      const item = document.createElement("li");
      const remove = document.createElement("button");
      remove.type = "button";
      remove.textContent = "×";
      remove.setAttribute("aria-label", "Remover " + term);
      remove.addEventListener("click", () => {
        deleteTerm(key);
        input.focus();
      });
      item.append(term, remove);
      list.append(item);
    }
  }

  function sync() {
    source.value = [...terms.values()].join("\n");
    render();
    onChange();
  }

  function deleteTerm(key) {
    const term = terms.get(key);
    terms.delete(key);
    sync();
    feedback.textContent = "Termo removido: " + term + ".";
  }

  function append(value) {
    if (!value.trim()) return true;
    const next = new Map(terms);
    let duplicate = false;
    let ignored = false;
    for (const term of splitTerms(value)) {
      const key = termKey(term);
      if (!key) ignored = true;
      else if (next.has(key)) duplicate = true;
      else next.set(key, term);
    }
    if (next.size === terms.size) {
      feedback.textContent = duplicate ? "Esse termo já foi adicionado." : "Informe um termo com letras ou números.";
      return false;
    }
    if ([...next.values()].join("\n").length > source.maxLength) {
      feedback.textContent = "Os termos excedem o limite deste campo. Remova ou encurte alguns termos.";
      return false;
    }
    for (const [key, term] of next) terms.set(key, term);
    input.value = "";
    sync();
    feedback.textContent = duplicate || ignored
      ? "Termos adicionados. Duplicados ou inválidos foram ignorados."
      : terms.size + (terms.size === 1 ? " termo adicionado." : " termos no campo.");
    return true;
  }

  label.htmlFor = input.id;
  source.hidden = true;
  entry.append(input, add);
  box.append(list, entry, help, suggestions, feedback);
  source.after(box);
  render();

  input.addEventListener("keydown", event => {
    if (event.isComposing || event.repeat) return;
    if (event.key === "Enter") {
      event.preventDefault();
      append(input.value);
    } else if (event.key === "Backspace" && !input.value && terms.size) {
      event.preventDefault();
      deleteTerm([...terms.keys()].at(-1));
    }
  });
  input.addEventListener("paste", event => {
    const text = event.clipboardData?.getData("text") ?? "";
    if (!/[\n|]/u.test(text)) return;
    event.preventDefault();
    const current = input.value;
    const start = input.selectionStart;
    const end = input.selectionEnd;
    append([current.slice(0, start), text, current.slice(end)].join("\n"));
  });
  add.addEventListener("click", () => {
    append(input.value);
    input.focus();
  });

  function suggest(enabled) {
    const examples = enabled && !terms.size && !input.value ? ["usado", "recondicionado"] : [];
    suggestions.hidden = !examples.length;
    suggestions.replaceChildren();
    for (const example of examples) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "button button--outline button--small";
      button.textContent = "+ " + example;
      button.addEventListener("click", () => {
        append(example);
        input.focus();
      });
      suggestions.append(button);
    }
  }

  if (source.name === "excluded_terms") input.addEventListener("input", onChange);
  return { terms: () => [...terms.values()], flush: () => append(input.value), focus: () => input.focus(), suggest };
}
