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

async function screenshot(page, name) {
  await page.screenshot({ path: new URL(name + ".png", screenshots).pathname, fullPage: true });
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
  const sidebar = page.getByRole("navigation", { name: "Seções administrativas" });
  const menu = page.locator(".discovery-admin-nav summary");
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
      if (path === sources) {
        const search = page.locator("#searchbar");
        const submit = page.locator('#changelist-search input[type="submit"]');
        const [field, button] = await Promise.all([search.boundingBox(), submit.boundingBox()]);
        assert.ok(field.width >= 105 && field.height >= 40, "Useful search field at " + width);
        assert.equal(field.height, button.height, "Aligned search controls at " + width);
      }
      if (path === "/admin/" && width <= 390) {
        const summaryFits = await page.locator(".console-table-scroll").evaluate(el => el.scrollWidth === el.clientWidth);
        assert.ok(summaryFits, "Stacked index sources fit at " + width);
      }
      if (path === sources && width <= 390) {
        const scroll = await page.locator(".results").evaluate(el => el.scrollWidth > el.clientWidth);
        assert.ok(scroll, "The native table scrolls locally at " + width);
      }
      if (path === edit) {
        const remove = page.locator(".submit-row a.deletelink");
        assert.equal(await remove.evaluate(element => getComputedStyle(element).color), "rgb(255, 170, 167)");
      }
    }
    if ([390, 1440].includes(width)) {
      await open(page, sources);
      await screenshot(page, "navigation-admin-list-" + width);
      if (width < 992) await menu.press("Enter");
      assert.deepEqual(await sidebar.getByRole("heading").allTextContents(), ["Monitoramento", "Processamento", "Acesso e segurança"]);
      assert.equal(await sidebar.getByRole("link", { name: "Fontes do Telegram" }).getAttribute("aria-current"), "page");
      await fits(page, "open menu " + width);
      await screenshot(page, "navigation-admin-menu-" + width);
      await open(page, edit);
      if (width < 992) await menu.press("Enter");
      assert.equal(await sidebar.getByRole("link", { name: "Fontes do Telegram" }).getAttribute("aria-current"), "location");
      if (width < 992) await menu.press("Enter");
      await screenshot(page, "navigation-admin-form-" + width);
    }
    await open(page, "/notificacoes/historico/");
    const account = page.locator("[data-account-menu]");
    const trigger = account.locator("summary");
    const admin = account.getByRole("link", { name: "Painel administrativo" });
    assert.equal(await admin.isVisible(), false);
    await trigger.press("Enter");
    await admin.waitFor();
    await page.keyboard.press("Tab");
    assert.equal(await admin.evaluate(element => element === document.activeElement), true);
    assert.equal(await account.getByRole("button", { name: "Sair da conta" }).count(), 1);
    const bounds = await page.locator(".account-popover").boundingBox();
    assert.ok(bounds.x >= 0 && bounds.x + bounds.width <= width, width + " account menu fits");
    if ([390, 1440].includes(width)) await screenshot(page, "navigation-account-admin-" + width);
    await page.keyboard.press("Escape");
    assert.equal(await trigger.evaluate(element => element === document.activeElement), true);
  }
  await page.setViewportSize({ width: 390, height: 850 });
  await open(page, "/admin/");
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
  await page.locator("#searchbar").fill("Fonte em revisão");
  await page.locator('#changelist-search input[type="submit"]').click();
  assert.equal(new URL(page.url()).searchParams.get("q"), "Fonte em revisão");
  await page.locator(".results").getByRole("link", { name: "Fonte em revisão" }).waitFor();
  assert.equal(await page.locator(".results tbody tr").count(), 1);
  const inactive = page.locator('#changelist-filter a[href*="is_active__exact=0"]');
  await inactive.click();
  assert.equal(new URL(page.url()).searchParams.get("is_active__exact"), "0");
  assert.equal(new URL(page.url()).searchParams.get("q"), "Fonte em revisão");
  // Django binds the theme switch on the new document's load event.
  await page.waitForLoadState("load");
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
  const staffSidebar = staffPage.getByRole("navigation", { name: "Seções administrativas" });
  assert.deepEqual(await staffSidebar.getByRole("heading").allTextContents(), ["Monitoramento"]);
  assert.equal(await staffSidebar.getByRole("link", { name: "Voltar ao DealWatch" }).count(), 1);
  await open(staffPage, "/admin/monitoring/workerstate/", 403);
  await open(staffPage, "/admin/monitoring/delivery/", 403);
  await open(staffPage, sources);
  assert.equal(await staffPage.getByRole("link", { name: /Adicionar.*fonte/i }).count(), 0);
  await limited.close();

  console.log("Chromium validated 6 widths, 11 Admin routes, current location, staff permissions, both account actions, native search and filters, localized table overflow and 3 theme modes.");
} finally {
  await browser.close();
}
