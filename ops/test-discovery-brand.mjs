import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";

const { chromium } = await import("../.local/browser-check/node_modules/playwright/index.mjs");
const base = "http://127.0.0.1:18096";
const password = process.env.DISCOVERY_BROWSER_PASSWORD;
const screenshots = new URL("../.local/browser-check/screenshots/", import.meta.url);
await mkdir(screenshots, { recursive: true });
const browser = await chromium.launch();

async function pageWithChecks() {
  const context = await browser.newContext({ reducedMotion: "reduce", colorScheme: "light" });
  const external = [], broken = [], errors = [];
  await context.route("**/*", route => {
    if (new URL(route.request().url()).origin === base) return route.continue();
    external.push(route.request().url());
    return route.abort();
  });
  const page = await context.newPage();
  page.on("pageerror", error => errors.push(error.message));
  page.on("response", response => {
    if (response.status() >= 400) broken.push(response.url());
  });
  page.setDefaultTimeout(8000);
  return { context, page, external, broken, errors };
}

async function open(page, path) {
  const response = await page.goto(base + path);
  assert.equal(response.status(), 200, path);
}

async function fits(page, label) {
  const state = await page.evaluate(() => {
    const doc = document.documentElement;
    const images = [...document.images];
    return { width: doc.clientWidth, scroll: doc.scrollWidth, missing: images.filter(img => img.complete ? !img.naturalWidth : img.loading !== "lazy").map(img => img.src) };
  });
  assert.ok(state.scroll <= state.width + 1, label + " overflow: " + JSON.stringify(state));
  assert.deepEqual(state.missing, [], label);
}

async function login(page, name, route, target) {
  await open(page, route);
  await page.locator("#id_username").fill(name);
  await page.locator("#id_password").fill(password);
  await page.locator(route === "/login/" ? 'button[type="submit"]' : 'input[type="submit"]').last().click();
  await page.waitForURL(base + target);
}

function verify(check) {
  assert.deepEqual(check.errors, []);
  assert.deepEqual(check.external, []);
  assert.deepEqual(check.broken, []);
}

try {
  const personal = await pageWithChecks();
  const publicPage = personal.page;
  for (const width of [320, 360, 390, 768, 1024, 1440]) {
    await publicPage.setViewportSize({ width, height: 850 });
    await open(publicPage, "/");
    await fits(publicPage, "public landing " + width);
    assert.ok(await publicPage.locator("figcaption").getByText(/dados ilustrativos/i).isVisible());
    assert.ok(await publicPage.locator(".hero").getByRole("link", { name: "Acessar minha conta" }).isVisible());
    if ([390, 1440].includes(width)) {
      await publicPage.screenshot({ path: new URL("discovery-landing-" + width + ".png", screenshots).pathname, fullPage: true });
    }
    await open(publicPage, "/login/");
    await fits(publicPage, "login " + width);
    assert.ok(await publicPage.locator("form #id_username").isVisible());
  }
  await open(publicPage, "/");
  await publicPage.keyboard.press("Tab");
  assert.equal(await publicPage.evaluate(() => document.activeElement.getAttribute("href")), "#main");
  const social = await publicPage.locator('meta[property="og:image"]').getAttribute("content");
  const touch = await publicPage.locator('link[rel="apple-touch-icon"]').getAttribute("href");
  for (const [url, width, height] of [[social, 1200, 630], [base + touch, 180, 180]]) {
    const image = await personal.context.request.get(url);
    assert.ok(image.ok());
    assert.match(image.headers()["content-type"], /^image\/png/);
    const png = await image.body();
    assert.deepEqual([png.readUInt32BE(16), png.readUInt32BE(20)], [width, height]);
  }

  await login(publicPage, "discovery-reader", "/login/", "/notificacoes/historico/");
  for (const width of [320, 360, 390, 768, 1024, 1440]) {
    await publicPage.setViewportSize({ width, height: 850 });
    for (const route of ["/", "/notificacoes/historico/", "/alertas/", "/notificacoes/telegram/"]) {
      await open(publicPage, route);
      await fits(publicPage, route + " " + width);
      if (route === "/") assert.ok(await publicPage.locator(".hero").getByRole("link", { name: "Abrir painel" }).isVisible());
      if (route === "/notificacoes/historico/" && [390, 1440].includes(width)) {
        await publicPage.screenshot({ path: new URL("discovery-workspace-" + width + ".png", screenshots).pathname });
      }
    }
  }
  await open(publicPage, "/alertas/");
  await publicPage.getByRole("link", { name: "Criar alerta", exact: true }).click();
  await publicPage.locator("dialog[open] #id_name").waitFor();
  await publicPage.keyboard.press("Escape");
  await publicPage.locator("dialog[open]").waitFor({ state: "hidden" });
  verify(personal);
  await personal.context.close();

  const admin = await pageWithChecks();
  const adminPage = admin.page;
  await login(adminPage, "discovery-admin", "/admin/login/", "/admin/");
  assert.equal(await adminPage.locator("html").getAttribute("data-theme"), "dark");
  for (const width of [320, 360, 390, 768, 1024, 1440]) {
    await adminPage.setViewportSize({ width, height: 850 });
    await open(adminPage, "/admin/");
    await fits(adminPage, "dark admin " + width);
    if (width === 1440) {
      await adminPage.screenshot({ path: new URL("discovery-admin-dark-1440.png", screenshots).pathname, fullPage: true });
    }
  }
  await adminPage.locator(".theme-toggle").click();
  await adminPage.waitForFunction(() => document.documentElement.dataset.theme === "light");
  for (const width of [320, 360, 390, 768, 1024, 1440]) {
    await adminPage.setViewportSize({ width, height: 850 });
    await open(adminPage, "/admin/");
    await fits(adminPage, "light admin " + width);
  }
  verify(admin);
  await admin.context.close();
  console.log("Integrated Chromium preview: 6 widths, public and signed-in landing, login, history, alerts, Telegram, dialog, dark/light admin, assets and zero script/network errors.");
} finally {
  await browser.close();
}
