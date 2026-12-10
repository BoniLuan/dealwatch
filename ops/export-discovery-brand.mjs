import { readFile } from "node:fs/promises";

const { chromium } = await import("../.local/browser-check/node_modules/playwright/index.mjs");
const outputs = [
  ["mobile-icon.svg", "../static/discovery/apple-touch-icon.png", 180, 180],
  ["bot-avatar.svg", "../design/discovery/bot-avatar.png", 512, 512],
  ["open-graph.svg", "../static/discovery/og-image.png", 1200, 630],
];

const browser = await chromium.launch();
try {
  const context = await browser.newContext({ deviceScaleFactor: 1 });
  await context.route("**/*", route => route.abort());
  const page = await context.newPage();
  for (const [source, target, width, height] of outputs) {
    const svg = await readFile(new URL("../design/discovery/" + source, import.meta.url), "utf8");
    await page.setViewportSize({ width, height });
    await page.setContent('<style>body{margin:0}svg{display:block;width:100vw;height:100vh}</style>' + svg);
    await page.screenshot({ path: new URL(target, import.meta.url).pathname });
  }
  await context.close();
} finally {
  await browser.close();
}
