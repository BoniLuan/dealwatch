import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";

const { chromium } = await import("../.local/browser-check/node_modules/playwright/index.mjs");
const base = "http://127.0.0.1:" + (process.env.DISCOVERY_REVIEW_PORT || "18095");
const password = process.env.DISCOVERY_BROWSER_PASSWORD;
const shots = new URL("../.local/browser-check/screenshots/", import.meta.url);
const historyPath = "/notificacoes/historico/";
await mkdir(shots, { recursive: true });
const browser = await chromium.launch();

async function open(page, path) {
  const response = await page.goto(base + path);
  assert.equal(response.status(), 200, path);
}

async function signIn(page) {
  await open(page, "/login/");
  await page.locator("#id_username").fill("discovery-reader");
  await page.locator("#id_password").fill(password);
  await page.locator(".auth-main button[type=submit]").click();
  await page.waitForURL(base + historyPath);
}

async function localSession(options) {
  const context = await browser.newContext(options);
  await context.route("**/*", route => new URL(route.request().url()).origin === base ? route.continue() : route.abort());
  return context;
}

async function screenshot(page, name, fullPage = false) {
  await page.screenshot({ path: new URL(name + ".png", shots).pathname, fullPage });
}

async function assertPageFits(page, label) {
  const result = await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1);
  assert.ok(result, "Horizontal overflow: " + label);
}

async function assertEditorFits(dialog, label) {
  const dimensions = await dialog.evaluate(element => {
    const rect = element.getBoundingClientRect();
    return { top: rect.top, bottom: rect.bottom, left: rect.left, right: rect.right, width: rect.width,
      vh: innerHeight, vw: innerWidth, scroll: element.scrollHeight, height: element.clientHeight,
      contentWidth: element.clientWidth, scrollWidth: element.scrollWidth };
  });
  const { top, bottom, left, right, width, vh, vw, scroll, height, contentWidth, scrollWidth } = dimensions;
  assert.ok(top >= 8 && left >= 8 && bottom <= vh - 8 && right <= vw - 8, label + " margins " + JSON.stringify(dimensions));
  assert.ok(Math.abs((top + bottom) / 2 - vh / 2) < 2, label + " not centered vertically");
  assert.ok(Math.abs((left + right) / 2 - vw / 2) < 2, label + " not centered horizontally");
  if (vw >= 1024) assert.ok(width >= 760 && width <= 860, label + " desktop width");
  assert.ok(scroll > height && scrollWidth <= contentWidth + 1, label + " internal scrolling");
}

async function assertStickyActions(dialog) {
  const positions = await dialog.evaluate(element => {
    const bounds = element.getBoundingClientRect();
    const title = element.querySelector(".dialog-heading").getBoundingClientRect();
    const actions = element.querySelector(".alert-editor .form-actions").getBoundingClientRect();
    return { title: title.top >= bounds.top && title.bottom <= bounds.bottom,
      buttons: actions.top >= bounds.top && actions.bottom <= bounds.bottom + 1 };
  });
  assert.ok(positions.title && positions.buttons, "Heading and save actions stay in the viewport");
}

try {
  const session = await localSession({ reducedMotion: "reduce" });
  const page = await session.newPage();
  page.setDefaultTimeout(8000);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.addInitScript(() => localStorage.setItem("theme", "dark"));

  const widths = [320, 360, 390, 768, 1024, 1440];
  for (const width of widths) {
    await page.setViewportSize({ width, height: 850 });
    await open(page, "/");
    await assertPageFits(page, "landing " + width);
    assert.equal(await page.locator('a[href="#como-funciona"]').count(), 0);
    assert.ok(await page.locator("#como-funciona").isVisible());
    const surfaces = await page.evaluate(() => [".demo", ".site-footer"].map(sel => getComputedStyle(document.querySelector(sel)).backgroundColor));
    assert.deepEqual(surfaces, ["rgb(251, 239, 228)", "rgb(247, 238, 228)"]);
    assert.deepEqual(await page.locator(".demo img").evaluateAll(images => images.map(img => img.complete && img.naturalWidth > 0)),
      [true, true, true]);
    assert.ok(await page.getByText(/dados ilustrativos/).isVisible());
    if ([390, 1440].includes(width)) await screenshot(page, "final-landing-" + width, true);
    await open(page, "/login/");
    await assertPageFits(page, "login " + width);
  }

  for (const [width, height] of [[1920, 1080], [2560, 1440], [3840, 2160]]) {
    await page.setViewportSize({ width, height });
    await open(page, "/");
    await assertPageFits(page, "landing " + width);
    assert.ok((await page.locator(".hero").boundingBox()).width <= 1280);
    await open(page, "/login/");
    await assertPageFits(page, "login " + width);
    const area = await page.locator(".login-main").boundingBox();
    const layout = await page.locator(".auth-layout").boundingBox();
    const card = await page.locator(".auth-main").boundingBox();
    assert.ok(Math.abs(layout.y + layout.height / 2 - area.y - area.height / 2) < 2);
    assert.ok(Math.abs(layout.x + layout.width / 2 - width / 2) < 2);
    assert.ok(layout.width <= 928 && card.width <= 464);
    if (width === 1920) await screenshot(page, "release-login-1920");
  }
  await page.setViewportSize({ width: 320, height: 380 });
  await open(page, "/login/");
  await assertPageFits(page, "short login");
  const login = page.locator(".auth-main");
  assert.ok((await login.boundingBox()).y > 0);
  await login.getByRole("button", { name: "Entrar", exact: true }).scrollIntoViewIfNeeded();
  assert.ok(await login.getByRole("button", { name: "Entrar", exact: true }).isVisible());
  await page.setViewportSize({ width: 390, height: 850 });

  await signIn(page);
  for (const width of widths) {
    await page.setViewportSize({ width, height: 850 });
    await open(page, historyPath);
    await assertPageFits(page, "history " + width);
    const cover = page.locator(".history-thumbnail img").first();
    await cover.scrollIntoViewIfNeeded();
    await page.waitForFunction(() => document.querySelector(".history-thumbnail img")?.naturalWidth > 0);
    assert.equal(await cover.getAttribute("alt"), "");
    if ([390, 1440].includes(width)) await screenshot(page, "final-history-" + width);
    await open(page, "/alertas/");
    await assertPageFits(page, "alerts " + width);
    const create = page.getByRole("link", { name: "Criar alerta", exact: true });
    await create.click();
    const dialog = page.locator("dialog[open][data-kind=editor]");
    await dialog.locator("#id_name").waitFor();
    await assertEditorFits(dialog, "editor " + width);
    await assertStickyActions(dialog);
    await dialog.locator("[data-alert-tester] summary").click();
    await dialog.locator("#alert-test-sample").fill("Exemplo sintético");
    await assertStickyActions(dialog);
    if ([390, 1440].includes(width)) await screenshot(page, "final-editor-" + width);
    await page.keyboard.press("Escape");
    await dialog.waitFor({ state: "hidden" });
    assert.equal(await create.evaluate(element => element === document.activeElement), true);
  }

  for (const width of [390, 1024]) {
    await page.setViewportSize({ width, height: 350 });
    await open(page, "/alertas/");
    await page.getByRole("link", { name: "Editar", exact: true }).first().click();
    const dialog = page.locator("dialog[open][data-kind=editor]");
    await dialog.locator("#id_name").waitFor();
    await assertEditorFits(dialog, "short edit " + width);
    await dialog.locator("[data-alert-tester] summary").click();
    await dialog.locator("#alert-test-sample").focus();
    await assertStickyActions(dialog);
    await page.keyboard.press("Escape");
    await dialog.waitFor({ state: "hidden" });
  }

  await page.setViewportSize({ width: 390, height: 850 });
  await open(page, historyPath);
  const clear = page.getByRole("link", { name: "Limpar filtros" });
  assert.equal(await clear.count(), 0);
  await page.locator("#id_q").fill("sem-correspondência");
  await page.waitForURL(url => url.searchParams.has("q"));
  await page.getByText("Nenhuma notificação encontrada.").waitFor();
  assert.equal(await clear.count(), 1);
  assert.equal(await clear.evaluate(element => element.parentElement.matches(".history-search-controls")), true);
  await screenshot(page, "final-history-clear-390");
  await clear.click();
  await page.waitForURL(base + historyPath);
  assert.equal(await page.locator("#id_q").evaluate(element => element === document.activeElement), true);
  await page.goBack();
  await clear.waitFor();
  assert.equal(await page.locator("#id_q").inputValue(), "sem-correspondência");

  await open(page, "/alertas/");
  const card = page.locator(".alert-cards > li").filter({ has: page.getByRole("heading", { name: "Notebook com SSD e 16 GB" }) });
  await card.getByRole("button", { name: "Pausar" }).click();
  let toast = page.locator("[data-message-action=paused]");
  await toast.getByRole("status").filter({ hasText: "Alerta pausado." }).waitFor();
  assert.equal(await toast.evaluate(element => getComputedStyle(element).animationName), "none");
  await screenshot(page, "final-toast-390");
  await toast.getByRole("button", { name: "Dispensar mensagem" }).click();
  assert.ok(await toast.count() === 0);
  await card.getByRole("button", { name: "Ativar" }).click();
  toast = page.locator("[data-message-action=reactivated]");
  await toast.getByRole("status").filter({ hasText: "Alerta ativado." }).waitFor();

  const trigger = page.locator("[data-account-menu] summary");
  const logout = page.locator("[data-account-menu]").getByRole("button", { name: "Sair da conta", exact: true });
  await trigger.focus();
  await page.keyboard.press("Enter");
  await logout.waitFor();
  assert.equal(await page.getByRole("link", { name: "Painel administrativo" }).count(), 0);
  await screenshot(page, "final-account-menu-390");
  await page.keyboard.press("Tab");
  assert.equal(await logout.evaluate(element => element === document.activeElement), true);
  await page.keyboard.press("Escape");
  assert.equal(await logout.isVisible(), false);
  assert.equal(await trigger.evaluate(element => element === document.activeElement), true);
  await trigger.click();
  await page.getByRole("heading", { name: "Meus alertas", exact: true }).click();
  assert.equal(await logout.isVisible(), false);
  await trigger.click();
  const signedOut = page.waitForRequest(request => request.url().endsWith("/logout/") && request.method() === "POST");
  await logout.click();
  assert.ok((await signedOut).postData().includes("csrfmiddlewaretoken"));
  await page.waitForURL(base + "/");
  assert.deepEqual(errors, []);
  await session.close();

  const noJS = await localSession({ javaScriptEnabled: false, viewport: { width: 320, height: 650 } });
  const plain = await noJS.newPage();
  await signIn(plain);
  await plain.locator("#id_q").fill("nada-aqui");
  await plain.getByRole("button", { name: "Aplicar filtros" }).click();
  await plain.getByRole("link", { name: "Limpar filtros" }).click();
  await plain.waitForURL(base + historyPath);
  await open(plain, "/alertas/");
  await plain.getByRole("link", { name: "Criar alerta", exact: true }).click();
  await plain.waitForURL(base + "/alertas/novo/");
  assert.ok(await plain.locator("#id_name").isVisible());
  await plain.locator("[data-account-menu] summary").click();
  assert.equal(await plain.getByRole("link", { name: "Painel administrativo" }).count(), 0);
  await plain.locator("[data-account-menu]").getByRole("button", { name: "Sair da conta" }).click();
  await plain.waitForURL(base + "/");
  await noJS.close();
  console.log("Chromium validated the light landing, compact filters, thumbnails, centered editor, short viewport, toasts, account menu, CSRF logout and no-JS fallback.");
} finally {
  await browser.close();
}
