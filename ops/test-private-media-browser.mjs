import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";

const { chromium } = await import("../.local/browser-check/node_modules/playwright/index.mjs");
const base = "http://127.0.0.1:" + (process.env.DEALWATCH_PREVIEW_PORT ?? "18103");
const shots = new URL("../.local/browser-check/screenshots/", import.meta.url);
await mkdir(shots, { recursive: true });
const browser = await chromium.launch();

try {
  const session = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  await session.route("**/*", route => new URL(route.request().url()).origin === base ? route.continue() : route.abort());
  const page = await session.newPage();
  page.setDefaultTimeout(10000);
  await page.goto(base + "/login/");
  await page.locator("#id_username").fill("price-demo");
  await page.locator("#id_password").fill(process.env.DEALWATCH_PREVIEW_PASSWORD);
  await page.locator(".auth-main button[type=submit]").click();
  await page.waitForURL(base + "/notificacoes/historico/");
  const card = number => page.locator(".delivery-card").filter({ hasText: "Publicação #" + number });
  const photo = card(1).locator("img");
  await photo.scrollIntoViewIfNeeded();
  await page.waitForFunction(selector => document.querySelector(selector)?.complete, await photo.evaluate(
    image => 'img[src="' + image.getAttribute("src") + '"]',
  ));
  assert.ok(await photo.evaluate(image => image.naturalWidth > 128));
  assert.match(await card(2).locator("img").getAttribute("src"), /history-placeholder/);
  const missing = await session.request.get(base + await card(3).locator("img").getAttribute("src"));
  assert.match(missing.headers()["content-type"], /image\/svg\+xml/);
  await page.screenshot({ path: new URL("media-history-desktop.png", shots).pathname });

  const trigger = card(1).getByRole("link", { name: /Ampliar foto/ });
  await trigger.press("Enter");
  const modal = page.getByRole("dialog");
  await modal.getByRole("heading", { name: "Foto da publicação #1" }).waitFor();
  await page.keyboard.press("Escape");
  assert.ok(await trigger.evaluate(node => node === document.activeElement));

  await page.setViewportSize({ width: 390, height: 850 });
  await trigger.scrollIntoViewIfNeeded();
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
  await page.screenshot({ path: new URL("media-history-mobile.png", shots).pathname });
  await trigger.click();
  await modal.getByRole("heading", { name: "Foto da publicação #1" }).waitFor();
  await modal.locator("img").evaluate(image => image.decode());
  await page.screenshot({ path: new URL("media-enlarged-mobile.png", shots).pathname });
  await page.keyboard.press("Escape");

  const direct = base + await photo.getAttribute("src");
  await card(1).getByRole("link", { name: /Remover publicação/ }).click();
  await modal.getByRole("button", { name: "Remover do histórico" }).click();
  await page.getByRole("status").filter({ hasText: "1 notificação removida" }).waitFor();
  assert.equal((await session.request.get(direct)).status(), 404);
  await page.locator(".history-management summary").click();
  await page.getByRole("button", { name: "Selecionar página atual" }).click();
  await page.getByRole("button", { name: "Remover selecionadas" }).click();
  await modal.getByText("3 notificações elegíveis.").waitFor();
  await modal.getByRole("button", { name: "Remover do histórico" }).click();
  await page.getByRole("status").filter({ hasText: "3 notificações removidas" }).waitFor();
  console.log("Chromium passed private photos, placeholder, modal focus, mobile, and single/bulk removal.");
} finally {
  await browser.close();
}
