import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import { setTimeout } from "node:timers/promises";

const { chromium } = await import("../.local/browser-check/node_modules/playwright/index.mjs");
const base = "http://127.0.0.1:18096";
const password = process.env.DISCOVERY_BROWSER_PASSWORD;
const screenshots = new URL("../.local/browser-check/screenshots/", import.meta.url);
const testerState = "[data-test-status]";
const outputSelector = "[data-test-output]";

const browser = await chromium.launch();
await mkdir(screenshots, { recursive: true });

async function signIn(page) {
  await page.goto(base + "/login/");
  await page.locator("#id_username").fill("discovery-reader");
  await page.locator("#id_password").fill(password);
  await page.locator(".auth-main button[type='submit']").click();
  await page.waitForURL(base + "/notificacoes/historico/");
}

async function localOnly(context) {
  await context.route("**/*", route => {
    return new URL(route.request().url()).origin === base ? route.continue() : route.abort();
  });
}

async function waitForState(page, phrase) {
  await page.waitForFunction(([selector, phrase]) => document.querySelector(selector)?.textContent.includes(phrase), [testerState, phrase]);
}

try {
  const context = await browser.newContext({ viewport: { width: 390, height: 850 } });
  await localOnly(context);
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  page.setDefaultTimeout(8000);
  await signIn(page);

  await page.goto(base + "/alertas/");
  await page.getByRole("link", { name: "Criar alerta", exact: true }).click();
  const dialog = page.locator("dialog[open]");
  const tester = dialog.locator("[data-alert-tester]");
  const summary = tester.locator("summary");
  const sample = tester.locator("textarea");
  const run = tester.getByRole("button", { name: "Executar teste" });
  await summary.focus();
  await page.keyboard.press("Enter");
  await sample.waitFor();
  await summary.press("Enter");
  assert.equal(await sample.isVisible(), false);
  await summary.press("Enter");
  await run.focus();
  await page.keyboard.press("Enter");
  await waitForState(page, "Cole o texto");
  assert.equal(await page.evaluate(() => document.activeElement.id), "alert-test-sample");

  await dialog.locator("#id_required_terms_tag").fill("Ciclo frio");
  await dialog.locator("#id_alternative_terms_tag").fill("inverter");
  await dialog.locator("#id_alternative_terms_tag").press("Enter");
  await dialog.locator("#id_max_price").fill("R$ 1.900,00");
  await sample.fill("SPLIT INVERTER para CICLO FRÍO por R$ 1.900,00.");
  await run.focus();
  await page.keyboard.press("Enter");
  await waitForState(page, "A publicação corresponde");
  assert.equal(await run.evaluate(el => el === document.activeElement), true);
  assert.equal(await dialog.locator("#id_name").inputValue(), "");
  assert.ok((await tester.locator(outputSelector).innerText()).includes("R$ 1.900,00"));

  for (const width of [320, 390, 1440]) {
    await page.setViewportSize({ width, height: 850 });
    const fits = await dialog.evaluate(el => (
      el.scrollWidth <= el.clientWidth + 1 && document.documentElement.scrollWidth <= innerWidth + 1
    ));
    assert.ok(fits, "Expanded tester must fit at " + width + "px");
    if (width !== 320) {
      if (width === 390) await page.setViewportSize({ width, height: 1080 });
      await tester.screenshot({ path: new URL("discovery-alert-test-" + width + ".png", screenshots).pathname });
    }
  }
  await dialog.locator("#id_max_price").fill("1800");
  await waitForState(page, "As informações mudaram");
  assert.equal(await tester.locator(outputSelector).innerText(), "");
  await run.click();
  await waitForState(page, "A publicação não corresponde");
  await tester.getByRole("button", { name: "Limpar texto" }).click();
  assert.equal(await sample.inputValue(), "");
  assert.equal(await sample.evaluate(el => el === document.activeElement), true);

  await page.route("**/alertas/testar/", route => {
    if (route.request().postData().includes("offline")) return route.abort("failed");
    if (!route.request().postData().includes("slow")) return route.continue();
    return (async () => {
      const response = await route.fetch();
      await setTimeout(750);
      await route.fulfill({ response }).catch(() => {});
    })();
  });
  await sample.fill("offline");
  await run.click();
  await waitForState(page, "Não foi possível executar o teste");
  await sample.fill("slow ciclo frio inverter por R$ 1.500,00");
  const older = page.waitForRequest(request => request.url().endsWith("/alertas/testar/") && request.postData()?.includes("slow"));
  await run.click();
  await older;
  assert.equal(await run.getAttribute("aria-disabled"), "true");
  await sample.fill("outro exemplo por R$ 1.500,00");
  await run.click();
  await waitForState(page, "A publicação não corresponde");
  await setTimeout(850);
  assert.match(await tester.locator(outputSelector).innerText(), /não corresponde/);

  await dialog.locator("#id_name").fill("Alerta criado depois do teste");
  const save = page.waitForRequest(request => request.url().endsWith("/alertas/novo/") && request.method() === "POST");
  await dialog.getByRole("button", { name: "Salvar alerta" }).click();
  assert.ok(!(await save).postData().includes("outro exemplo"));
  await page.getByRole("heading", { name: "Alerta criado depois do teste" }).waitFor();

  const card = page.locator(".alert-cards > li").filter({ hasText: "Alerta criado depois do teste" });
  await card.getByRole("link", { name: "Editar" }).click();
  await summary.click();
  await dialog.locator("#id_max_price").fill("1500");
  await sample.fill("ciclo frio inverter por R$ 1.500,01");
  await run.click();
  await waitForState(page, "A publicação não corresponde");
  await dialog.locator("#id_max_price").fill("1600");
  await run.click();
  await waitForState(page, "A publicação corresponde");
  await dialog.getByRole("button", { name: "Salvar alerta" }).click();
  await page.getByText("Alerta atualizado.", { exact: true }).waitFor();
  await card.getByText(/Até R\$ 1.600,00/).waitFor();
  assert.deepEqual(errors, []);
  await context.close();

  const fallback = await browser.newContext({ javaScriptEnabled: false });
  await localOnly(fallback);
  const plain = await fallback.newPage();
  await signIn(plain);
  await plain.goto(base + "/alertas/novo/");
  assert.equal(await plain.locator("[data-alert-tester]").isVisible(), false);
  await plain.locator("#id_name").fill("Alerta sem JavaScript");
  await plain.locator("#id_required_terms").fill("ciclo frio");
  await plain.getByRole("button", { name: "Salvar alerta" }).click();
  await plain.getByRole("heading", { name: "Alerta sem JavaScript" }).waitFor();
  await fallback.close();
  console.log("Chromium: tester keyboard flow, invalidations, stale-response cancellation, network error, create/edit and no-JS fallback passed.");
} finally {
  await browser.close();
}
