import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";

const { chromium } = await import("../.local/browser-check/node_modules/playwright/index.mjs");
const base = "http://127.0.0.1:" + (process.env.DEALWATCH_PREVIEW_PORT ?? "18103");
const history = base + "/notificacoes/historico/";
const screenshots = new URL("../.local/browser-check/screenshots/", import.meta.url);
await mkdir(screenshots, { recursive: true });
const browser = await chromium.launch();

try {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  await context.route("**/*", route =>
    new URL(route.request().url()).origin === base ? route.continue() : route.abort());
  const page = await context.newPage();
  page.setDefaultTimeout(9000);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.goto(base + "/login/");
  await page.locator("#id_username").fill("price-demo");
  await page.locator("#id_password").fill(process.env.DEALWATCH_PREVIEW_PASSWORD);
  await page.locator(".auth-main button[type=submit]").click();
  await page.waitForURL(history);
  const cards = page.locator(".delivery-card");
  await cards.filter({ hasText: "Preço ambíguo" }).waitFor();
  const combined = cards.filter({ has: page.getByText("R$ 999,00", { exact: true }) });
  await combined.getByText("R$ 499,00", { exact: true }).waitFor();
  await combined.getByText("Frete: R$ 30,00 à parte").waitFor();
  await combined.getByText(/10× de R\$ 105,00 sem juros/).waitFor();
  await combined.scrollIntoViewIfNeeded();
  await page.screenshot({ path: new URL("contextual-history-desktop.png", screenshots).pathname });

  await page.setViewportSize({ width: 390, height: 850 });
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
  await combined.scrollIntoViewIfNeeded();
  await page.screenshot({ path: new URL("contextual-history-mobile.png", screenshots).pathname });

  await page.getByRole("link", { name: "Criar alerta" }).click();
  const modal = page.getByRole("dialog");
  const preference = modal.getByLabel("Aceitar ofertas sem preço confirmado");
  assert.equal(await preference.isChecked(), false);
  await modal.getByPlaceholder("O que precisa aparecer?").fill("Notebook");
  await modal.getByPlaceholder("O que precisa aparecer?").press("Enter");
  await modal.getByLabel("Preço máximo (R$)").fill("500,00");
  await modal.getByText("Testar alerta", { exact: true }).click();
  const sample = modal.getByLabel("Texto da publicação de exemplo");
  const run = modal.getByRole("button", { name: "Executar teste" });
  await sample.fill("Notebook a partir de R$ 299");
  await run.click();
  await modal.getByRole("heading", { name: "A publicação não corresponde ao alerta." }).waitFor();
  await preference.check();
  await modal.getByText("As informações mudaram.", { exact: false }).waitFor();
  await run.click();
  await modal.getByRole("heading", { name: "A publicação corresponde ao alerta." }).waitFor();
  await modal.getByText("Limite não verificado").scrollIntoViewIfNeeded();
  await page.screenshot({ path: new URL("contextual-tester-mobile.png", screenshots).pathname });

  await sample.fill("Notebook R$ 501 no Pix ou 10x de R$ 55");
  await run.click();
  await modal.getByRole("heading", { name: "A publicação não corresponde ao alerta." }).waitFor();
  await modal.getByText("Preço identificado: R$ 501,00").waitFor();
  assert.deepEqual(errors, []);
  await context.close();
  console.log("Chromium passed scoped history prices, mobile layout, configurable cap and tester invalidation.");
} finally {
  await browser.close();
}
