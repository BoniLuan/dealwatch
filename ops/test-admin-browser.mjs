import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";

const { chromium } = await import("../.local/browser-check/node_modules/playwright/index.mjs");
const base = "http://127.0.0.1:18094";
const password = process.env.DISCOVERY_BROWSER_PASSWORD;
const screenshots = new URL("../.local/browser-check/screenshots/", import.meta.url);
await mkdir(screenshots, { recursive: true });

const browser = await chromium.launch();

async function context() {
  const session = await browser.newContext({ colorScheme: "light" });
  await session.route("**/*", route => new URL(route.request().url()).origin === base ? route.continue() : route.abort());
  return session;
}

async function open(page, path, status = 200) {
  const response = await page.goto(base + path);
  assert.equal(response.status(), status, path);
}

async function login(page, name) {
  await open(page, "/admin/login/");
  await page.locator("#id_username").fill(name);
  await page.locator("#id_password").fill(password);
  await page.locator('input[type="submit"]').click();
  await page.waitForURL(base + "/admin/");
}

async function fits(page, label) {
  const widths = await page.evaluate(() => ({
    viewport: document.documentElement.clientWidth,
    document: document.documentElement.scrollWidth,
    main: document.querySelector("#content-start").clientWidth,
    mainScroll: document.querySelector("#content-start").scrollWidth,
  }));
  assert.ok(widths.document <= widths.viewport + 1 && widths.mainScroll <= widths.main + 1,
    label + " overflow: " + JSON.stringify(widths));
}

async function expectTheme(page, mode, color) {
  await page.waitForFunction(([mode, color]) => (
    document.documentElement.dataset.theme === mode && getComputedStyle(document.body).backgroundColor === color
  ), [mode, color]);
}

try {
  const session = await context();
  const page = await session.newPage();
  page.setDefaultTimeout(8000);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await login(page, "discovery-admin");
  await expectTheme(page, "dark", "rgb(21, 23, 27)");
  assert.ok(await page.getByRole("heading", { name: "Visão operacional" }).count());
  const sources = "/admin/monitoring/telegramsource/";
  await open(page, sources);
  const edit = await page.locator(".results .field-name a").filter({ hasText: "Fonte em revisão" }).getAttribute("href");
  for (const width of [320, 360, 390, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    for (const path of ["/admin/", sources, sources + "add/", edit, edit + "delete/",
      "/admin/monitoring/delivery/", "/admin/monitoring/collectedpublication/",
      "/admin/monitoring/workerstate/", "/admin/alerts/alert/", "/admin/auth/user/add/", "/admin/auth/group/add/"]) {
      const actual = path.endsWith("/change/delete/") ? path.replace("/change/delete/", "/delete/") : path;
      await open(page, actual);
      await fits(page, width + " " + path);
      if (path === "/admin/" && width <= 390) {
        const summaryFits = await page.locator(".console-table-scroll").evaluate(el => el.scrollWidth === el.clientWidth);
        assert.ok(summaryFits, "Stacked index sources fit at " + width);
      }
      if (path === sources && width <= 390) {
        const scroll = await page.locator(".results").evaluate(el => el.scrollWidth > el.clientWidth);
        assert.ok(scroll, "The native table scrolls locally at " + width);
      }
    }
    if ([390, 1440].includes(width)) {
      await open(page, "/admin/");
      await page.screenshot({ path: new URL("admin-" + width + ".png", screenshots).pathname, fullPage: true });
      await open(page, sources);
      await page.screenshot({ path: new URL("admin-sources-" + width + ".png", screenshots).pathname, fullPage: true });
    }
  }
  await page.setViewportSize({ width: 390, height: 850 });
  await open(page, "/admin/");
  const menu = page.locator(".discovery-admin-nav summary");
  await menu.focus();
  await menu.press("Enter");
  assert.equal(await menu.evaluate(node => node.parentElement.open), true);
  await menu.press("Enter");
  assert.equal(await menu.evaluate(node => node.parentElement.open), false);

  await page.locator(".theme-toggle").click();
  await expectTheme(page, "light", "rgb(250, 247, 242)");
  await open(page, sources);
  await expectTheme(page, "light", "rgb(250, 247, 242)");
  await fits(page, "light source list");
  await page.locator(".theme-toggle").click();
  await expectTheme(page, "auto", "rgb(250, 247, 242)");
  await page.emulateMedia({ colorScheme: "dark" });
  await expectTheme(page, "auto", "rgb(21, 23, 27)");
  await open(page, "/admin/");
  await expectTheme(page, "auto", "rgb(21, 23, 27)");
  await fits(page, "automatic dark index");
  await page.emulateMedia({ colorScheme: "light" });
  await expectTheme(page, "auto", "rgb(250, 247, 242)");
  assert.deepEqual(errors, []);
  await session.close();

  const limited = await context();
  const staffPage = await limited.newPage();
  await login(staffPage, "discovery-staff");
  assert.ok(await staffPage.getByRole("heading", { name: "Fontes monitoradas" }).count());
  assert.equal(await staffPage.getByText("Último heartbeat", { exact: true }).count(), 0);
  assert.equal(await staffPage.getByText("Entregas pendentes", { exact: true }).count(), 0);
  assert.equal(await staffPage.getByText("Usuários ativos", { exact: true }).count(), 0);
  await open(staffPage, "/admin/monitoring/workerstate/", 403);
  await open(staffPage, "/admin/monitoring/delivery/", 403);
  await open(staffPage, sources);
  assert.equal(await staffPage.getByRole("link", { name: /Adicionar.*fonte/i }).count(), 0);
  await limited.close();

  console.log("Chromium validated 6 widths, 11 routes, localized table overflow, keyboard menu, 3 theme modes and limited staff.");
} finally {
  await browser.close();
}
