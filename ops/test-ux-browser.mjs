import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import { setTimeout } from "node:timers/promises";

const { chromium } = await import("../.local/browser-check/node_modules/playwright/index.mjs");
const base = "http://127.0.0.1:18091";
const password = process.env.DISCOVERY_BROWSER_PASSWORD;
const browser = await chromium.launch();
const historyPath = "/notificacoes/historico/";
const alertsPath = "/alertas/";
const telegramPath = "/notificacoes/telegram/";
const screenshots = new URL("../.local/browser-check/screenshots/", import.meta.url);
await mkdir(screenshots, { recursive: true });

async function open(path, page) {
  const response = await page.goto(base + path);
  assert.equal(response.status(), 200, path);
}

async function signIn(page) {
  await open("/login/", page);
  await page.locator("#id_username").fill("discovery-demo");
  await page.locator("#id_password").fill(password);
  await page.getByRole("button", { name: "Entrar" }).click();
  await page.waitForURL(base + historyPath);
}

async function fits(page, label) {
  const problem = await page.evaluate(() => {
    const box = document.querySelector("dialog[open]") || document.documentElement;
    return {
      width: box.clientWidth,
      scrollWidth: box.scrollWidth,
      pageWidth: document.documentElement.clientWidth,
      pageScroll: document.documentElement.scrollWidth,
    };
  });
  assert.ok(problem.scrollWidth <= problem.width + 1 && problem.pageScroll <= problem.pageWidth + 1,
    label + " overflow: " + JSON.stringify(problem));
}

function waitForText(page, selector, phrase) {
  return page.waitForFunction(([selector, phrase]) => document.querySelector(selector)?.innerText.includes(phrase), [selector, phrase]);
}

async function openEditor(page, name = "Criar alerta") {
  await page.getByRole("link", { name, exact: true }).first().click();
  const dialog = page.locator("dialog[open]");
  await dialog.locator("#id_name").waitFor();
  return dialog;
}

try {
  const context = await browser.newContext();
  await context.route("**/*", route => new URL(route.request().url()).origin === base ? route.continue() : route.abort());
  const page = await context.newPage();
  page.setDefaultTimeout(8000);
  const pageErrors = [];
  page.on("pageerror", error => pageErrors.push(error.message));
  await signIn(page);

  for (const width of [320, 360, 390, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 850 });
    await open(historyPath + "?q=not-found-example", page);
    await fits(page, "filtered empty " + width);
    await open(historyPath, page);
    await fits(page, "history " + width);
    if (width <= 390) {
      await page.getByText("Mais filtros", { exact: true }).click();
      await fits(page, "expanded filters " + width);
      await page.getByText("Mais filtros", { exact: true }).click();
    }
    if ([390, 1440].includes(width)) {
      await page.screenshot({ path: new URL("history-" + width + ".png", screenshots).pathname });
    }
    await open(alertsPath, page);
    await fits(page, "alerts " + width);
    await page.locator("[data-open-dialog='confirm']").first().click();
    await page.locator("dialog[open] [data-dialog-initial]").waitFor();
    await fits(page, "confirmation " + width);
    await page.keyboard.press("Escape");
    await page.locator("dialog[open]").waitFor({ state: "hidden" });
    await openEditor(page);
    await fits(page, "editor " + width);
    await page.keyboard.press("Escape");
    await page.locator("dialog[open]").waitFor({ state: "hidden" });
    await open(telegramPath, page);
    await fits(page, "Telegram " + width);
  }

  await page.setViewportSize({ width: 390, height: 850 });
  await open(alertsPath, page);
  const deleteLink = page.locator("[data-open-dialog='confirm']").first();
  await deleteLink.click();
  await page.waitForFunction(() => document.activeElement?.matches("[data-dialog-initial]"));
  assert.ok(await page.locator("dialog:modal").count());
  await page.keyboard.press("Tab");
  assert.equal(await page.evaluate(() => document.activeElement.textContent.trim()), "Confirmar exclusão");
  await page.keyboard.press("Shift+Tab");
  await page.keyboard.press("Escape");
  await page.waitForFunction(() => document.activeElement === document.querySelector("[data-open-dialog='confirm']"));

  const dialog = await openEditor(page);
  const nameField = dialog.locator("#id_name");
  await nameField.fill("alteração que deve permanecer");
  const picker = dialog.locator("[data-model-picker]");
  await dialog.locator(".editor-model summary").click();
  const modelValue = await picker.locator("option").nth(1).getAttribute("value");
  await picker.locator("select").selectOption(modelValue);
  page.once("dialog", prompt => prompt.dismiss());
  await picker.getByRole("button", { name: "Carregar configuração" }).click();
  assert.equal(await nameField.inputValue(), "alteração que deve permanecer");
  page.once("dialog", prompt => prompt.accept());
  const modelResponse = page.waitForResponse(response => response.url().includes("?modelo="));
  await picker.getByRole("button", { name: "Carregar configuração" }).click();
  await modelResponse;
  await page.waitForFunction(() => document.querySelector("dialog #id_name")?.value === "");
  assert.ok(await dialog.locator(".tag-list li").count());
  await picker.locator("select").selectOption("");
  const blank = page.waitForResponse(response => response.url() === base + "/alertas/novo/");
  await picker.getByRole("button", { name: "Carregar configuração" }).click();
  await blank;
  await page.waitForFunction(() => !document.querySelector("dialog .tag-list li"));

  const required = dialog.locator("#id_required_terms_tag");
  await required.evaluate(input => {
    const data = new DataTransfer();
    data.setData("text/plain", "Ciclo frio\n220 V|CICLO FRÍO");
    input.dispatchEvent(new ClipboardEvent("paste", { clipboardData: data, bubbles: true, cancelable: true }));
  });
  assert.equal(await dialog.locator(".tag-list li").count(), 2);
  await required.press("Backspace");
  assert.equal(await dialog.locator(".tag-list li").count(), 1);
  await dialog.getByRole("button", { name: "+ usado", exact: true }).click();
  await required.fill("USADO");
  await required.press("Enter");
  await waitForText(page, "dialog [data-rule-conflict]", "impede correspondências");
  await dialog.getByRole("button", { name: "Remover USADO", exact: true }).click();
  await required.fill("split inverter");
  const money = dialog.locator("#id_max_price");
  await money.fill("R$ 1.900,05");
  await nameField.fill("Alerta de navegador");
  assert.equal(await money.inputValue(), "1.900,05");
  await money.fill("");
  await nameField.focus();
  assert.equal(await money.inputValue(), "");
  await money.fill("0");
  await nameField.focus();
  assert.equal(await money.inputValue(), "0,00");
  await money.fill("12.50");
  assert.ok(!(await dialog.innerText()).includes("por linha ou por |"));
  await dialog.getByRole("button", { name: "Salvar alerta" }).click();
  await waitForText(page, "dialog [data-dialog-status]", "Revise os campos");
  assert.equal(await page.evaluate(() => document.activeElement.id), "id_max_price");
  assert.equal(await dialog.locator("#id_required_terms").inputValue(), "Ciclo frio\nsplit inverter");
  await money.fill("1900,05");
  await dialog.getByRole("button", { name: "Salvar alerta" }).click();
  await waitForText(page, ".app-messages", "Alerta criado.");
  assert.ok(await page.getByRole("heading", { name: "Alerta de navegador" }).count());
  const alertCard = page.locator(".alert-cards > li").filter({ hasText: "Alerta de navegador" });
  await alertCard.getByRole("link", { name: "Editar" }).click();
  await dialog.locator("#id_name").fill("Alerta de navegador revisado");
  await dialog.getByRole("button", { name: "Salvar alerta" }).click();
  await waitForText(page, ".app-messages", "Alerta atualizado.");
  await alertCard.getByRole("button", { name: "Pausar" }).click();
  await waitForText(page, ".app-messages", "Alerta pausado.");
  await alertCard.getByRole("button", { name: "Ativar" }).click();
  await waitForText(page, ".app-messages", "Alerta ativado.");
  await alertCard.getByRole("link", { name: "Excluir" }).click();
  await dialog.getByRole("button", { name: "Confirmar exclusão" }).click();
  await waitForText(page, ".app-messages", "Alerta excluído.");
  assert.equal(await alertCard.count(), 0);

  await open(historyPath, page);
  const query = page.locator("#id_q");
  // Keep the older response in flight long enough that the replacement request finishes first.
  await page.route("**/notificacoes/historico/?q=**", async route => {
    if (route.request().url().includes("slow-request")) await setTimeout(900);
    await route.continue().catch(() => {});
  });
  const first = page.waitForRequest(request => request.url().includes("slow-request"));
  await query.fill("slow-request");
  await first;
  await query.fill("#200");
  await waitForText(page, "[data-history-results]", "#200");
  await page.waitForURL(/q=%23200/);
  await setTimeout(1000);
  assert.equal(await query.inputValue(), "#200");
  assert.equal(await query.evaluate(el => document.activeElement === el), true);
  assert.ok((await page.locator("[data-history-results]").innerText()).includes("#200"));
  await page.getByText("Mais filtros", { exact: true }).click();
  await page.locator("#id_status").selectOption("failed");
  await page.waitForURL(/status=failed/);
  await waitForText(page, "[data-history-results]", "Nenhuma notificação");
  await page.goBack();
  await waitForText(page, "[data-history-results]", "#200");
  await page.goForward();
  await waitForText(page, "[data-history-results]", "Nenhuma notificação");
  await page.getByRole("link", { name: "Limpar filtros" }).first().click();
  await page.waitForURL(base + historyPath);
  await page.getByRole("link", { name: "Próxima" }).click();
  await page.waitForURL(/page=2/);
  assert.equal(await query.inputValue(), "");
  await page.route("**/notificacoes/historico/?q=offline", route => route.abort("failed"));
  await query.fill("offline");
  await waitForText(page, "[data-history-status]", "Não foi possível atualizar");
  assert.ok(await page.getByRole("button", { name: "Tentar novamente" }).isVisible());

  await open(telegramPath, page);
  await page.getByRole("link", { name: "Desvincular Telegram" }).click();
  await page.waitForFunction(() => document.activeElement?.matches("[data-dialog-initial]"));
  await page.locator("dialog").getByRole("button", { name: "Desvincular", exact: true }).click();
  await waitForText(page, ".app-messages", "Telegram desvinculado.");
  assert.deepEqual(pageErrors, []);
  await context.close();

  const noScript = await browser.newContext({ javaScriptEnabled: false, viewport: { width: 320, height: 780 } });
  await noScript.route("**/*", route => new URL(route.request().url()).origin === base ? route.continue() : route.abort());
  const plain = await noScript.newPage();
  await signIn(plain);
  await plain.locator("#id_q").fill("#200");
  await plain.getByRole("button", { name: "Aplicar filtros" }).click();
  await plain.waitForURL(/q=%23200/);
  await open(alertsPath, plain);
  await plain.getByRole("link", { name: "Criar alerta" }).click();
  await plain.waitForURL(base + "/alertas/novo/");
  assert.ok(await plain.locator("#id_required_terms").isVisible());
  await open(alertsPath, plain);
  await plain.locator("[data-open-dialog='confirm']").first().click();
  assert.ok(await plain.getByRole("button", { name: "Confirmar exclusão" }).isVisible());
  await noScript.close();
  console.log("Chromium: all six widths, modal focus, templates, paste, BRL, validation, concurrent filters, fallback and unlink passed.");
} finally {
  await browser.close();
}
