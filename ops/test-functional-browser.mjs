import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";

const { chromium } = await import("../.local/browser-check/node_modules/playwright/index.mjs");
const base = "http://127.0.0.1:" + (process.env.DEALWATCH_PREVIEW_PORT ?? "18103");
const shots = new URL("../.local/browser-check/screenshots/", import.meta.url);
const password = process.env.DEALWATCH_PREVIEW_PASSWORD;
const history = base + "/notificacoes/historico/";
await mkdir(shots, { recursive: true });
const browser = await chromium.launch();

async function signIn(context) {
  await context.route("**/*", route =>
    new URL(route.request().url()).origin === base ? route.continue() : route.abort());
  const page = await context.newPage();
  await page.goto(base + "/login/");
  await page.locator("#id_username").fill("functional-demo");
  await page.locator("#id_password").fill(password);
  await page.locator(".auth-main button[type=submit]").click();
  await page.waitForURL(history);
  return page;
}

async function screenshot(page, name) {
  await page.screenshot({ path: new URL(name + ".png", shots).pathname });
}

try {
  const context = await browser.newContext({ viewport: { width: 1440, height: 960 } });
  const page = await signIn(context);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  const modal = page.getByRole("dialog");
  const checkbox = page.getByRole("checkbox", { name: /Selecionar publicação/ });
  const summary = page.locator(".history-management summary");
  assert.equal(await checkbox.count(), 0);
  await summary.press("Enter");
  await page.getByRole("button", { name: "Selecionar página atual" }).click();
  assert.equal(await page.locator('input[name="delivery"]:checked').count(), 20);
  const bulk = page.getByRole("button", { name: "Remover selecionadas" });
  await bulk.press("Enter");
  await modal.getByText("13 notificações elegíveis.").waitFor();
  await modal.getByText("7 registros ficaram de fora.").waitFor();
  assert.equal(await modal.getByRole("link", { name: "Cancelar" }).evaluate(node => node === document.activeElement), true);
  await screenshot(page, "functional-history-confirm-desktop");
  await page.keyboard.press("Escape");
  assert.equal(await bulk.evaluate(node => node === document.activeElement), true);
  const individual = page.getByRole("link", { name: /Remover publicação #100 de/ });
  await individual.click();
  await modal.getByText("1 notificação elegível.").waitFor();
  await modal.getByRole("button", { name: "Remover do histórico" }).click();
  await page.getByRole("status").filter({ hasText: "1 notificação removida" }).waitFor();
  assert.equal(await page.getByText("Publicação #100", { exact: false }).count(), 0);

  await page.setViewportSize({ width: 390, height: 850 });
  await page.locator("#id_q").fill("Notebook");
  await page.waitForURL(url => url.searchParams.get("q") === "Notebook");
  await page.getByRole("link", { name: "Próxima" }).click();
  await page.waitForURL(url => url.searchParams.get("page") === "2");
  await summary.click();
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
  await screenshot(page, "functional-history-mobile");
  await page.getByRole("link", { name: "Remover resultados dos filtros" }).click();
  await modal.getByText("20 notificações elegíveis.").waitFor();
  await modal.getByRole("button", { name: "Remover do histórico" }).click();
  await page.getByRole("status").filter({ hasText: "20 notificações removidas" }).waitFor();

  await page.getByRole("link", { name: "Criar alerta" }).click();
  await modal.getByText("Opções avançadas").click();
  const matching = modal.getByLabel("Modo de matching");
  assert.equal(await matching.inputValue(), "flexible");
  await modal.getByPlaceholder("O que precisa aparecer?").fill("Wi-Fi");
  await modal.getByPlaceholder("O que precisa aparecer?").press("Enter");
  await modal.getByText("Testar alerta", { exact: true }).click();
  await modal.getByLabel("Texto da publicação de exemplo").fill("Roteador WiFi");
  await modal.getByRole("button", { name: "Executar teste" }).click();
  const witness = modal.getByText("Equivalência reconhecida: Wi-Fi ↔ wifi");
  await witness.waitFor();
  await screenshot(page, "functional-match-mobile");
  await witness.scrollIntoViewIfNeeded();
  await screenshot(page, "functional-match-result-mobile");
  await matching.selectOption("precise");
  await modal.getByText("As informações mudaram.", { exact: false }).waitFor();
  await modal.getByRole("button", { name: "Executar teste" }).click();
  await modal.getByRole("heading", { name: "A publicação não corresponde ao alerta." }).waitFor();
  assert.deepEqual(errors, []);
  await context.close();

  const fallback = await browser.newContext({ javaScriptEnabled: false, viewport: { width: 390, height: 850 } });
  const plain = await signIn(fallback);
  await plain.locator(".history-management summary").press("Enter");
  await plain.getByRole("checkbox", { name: /Selecionar publicação #133 de/ }).check();
  await plain.getByRole("button", { name: "Remover selecionadas" }).click();
  await plain.waitForURL(url => url.pathname.endsWith("/historico/remover/"));
  await plain.getByRole("button", { name: "Remover do histórico" }).click();
  await plain.waitForURL(history);
  await plain.getByRole("status").filter({ hasText: "1 notificação removida" }).waitFor();
  await plain.getByRole("link", { name: "Criar alerta" }).click();
  await plain.getByText("Opções avançadas").press("Enter");
  assert.equal(await plain.getByLabel("Modo de matching").inputValue(), "flexible");
  await fallback.close();
  console.log("Chromium passed history selection, keyboard dialog, filters, pagination, matching and no-JS fallback.");
} finally {
  await browser.close();
}
