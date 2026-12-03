// Renders an Adaptive Card (or a Workflows webhook payload) to PNG with the official
// `adaptivecards` JS SDK in headless Chromium. This approximates Teams with a Teams-like
// light host config; it is not a Teams screenshot.
//
//   node notify/docs/render-card.mjs <payload-or-card.json> <out.png> [width]
//
// Dependencies are reused from sibling projects (override with env vars):
//   ADAPTIVECARDS_DIR  default ../../copilot-agent/node_modules   (adaptivecards, markdown-it)
//   PLAYWRIGHT_DIR     default node_modules
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const acDir = process.env.ADAPTIVECARDS_DIR || path.resolve(here, "../../../copilot-agent/node_modules");
const pwDir = process.env.PLAYWRIGHT_DIR || "node_modules";
const require = createRequire(import.meta.url);
const { chromium } = require(path.join(pwDir, "playwright"));

const [inFile, outFile, widthArg] = process.argv.slice(2);
if (!inFile || !outFile) {
  console.error("usage: node render-card.mjs <payload-or-card.json> <out.png> [width]");
  process.exit(2);
}
const width = Number(widthArg || 520);
const doc = JSON.parse(fs.readFileSync(inFile, "utf8"));
const card = doc.type === "message" ? doc.attachments[0].content : doc;
const acVersion = JSON.parse(fs.readFileSync(path.join(acDir, "adaptivecards/package.json"), "utf8")).version;

// Teams-like light theme (values approximated from the Teams light host config).
const hostConfig = {
  fontFamily: "'Segoe UI', 'Apple SD Gothic Neo', 'Malgun Gothic', system-ui, sans-serif",
  spacing: { small: 8, default: 12, medium: 16, large: 20, extraLarge: 24, padding: 16 },
  separator: { lineThickness: 1, lineColor: "#E0E0E0" },
  supportsInteractivity: true,
  fontTypes: {
    default: {
      fontFamily: "'Segoe UI', 'Apple SD Gothic Neo', 'Malgun Gothic', system-ui, sans-serif",
      fontSizes: { small: 12, default: 14, medium: 16, large: 20, extraLarge: 26 },
      fontWeights: { lighter: 300, default: 400, bolder: 600 },
    },
    monospace: {
      fontFamily: "Menlo, Consolas, monospace",
      fontSizes: { small: 12, default: 14, medium: 16, large: 20, extraLarge: 26 },
      fontWeights: { lighter: 300, default: 400, bolder: 600 },
    },
  },
  containerStyles: {
    default: {
      backgroundColor: "#FFFFFF",
      foregroundColors: {
        default: { default: "#242424", subtle: "#616161" },
        accent: { default: "#5B5FC7", subtle: "#5B5FC7" },
        good: { default: "#237B4B", subtle: "#237B4B" },
        warning: { default: "#8A5A00", subtle: "#8A5A00" },
        attention: { default: "#C4314B", subtle: "#C4314B" },
        dark: { default: "#242424", subtle: "#616161" },
        light: { default: "#FFFFFF", subtle: "#F5F5F5" },
      },
    },
    emphasis: {
      backgroundColor: "#F5F5F5",
      foregroundColors: {
        default: { default: "#242424", subtle: "#616161" },
        accent: { default: "#5B5FC7", subtle: "#5B5FC7" },
        good: { default: "#237B4B", subtle: "#237B4B" },
        warning: { default: "#8A5A00", subtle: "#8A5A00" },
        attention: { default: "#C4314B", subtle: "#C4314B" },
      },
    },
  },
  actions: { maxActions: 6, buttonSpacing: 8, actionsOrientation: "horizontal", actionAlignment: "left", showCard: { actionMode: "inline" } },
  factSet: { title: { weight: "bolder", wrap: true, maxWidth: 150 }, value: { wrap: true }, spacing: 12 },
};

const html = `<!doctype html><html lang="ko"><head><meta charset="utf-8">
<style>
  body { margin: 0; padding: 24px; background: #EBEBEB; font-family: 'Segoe UI', 'Apple SD Gothic Neo', sans-serif; }
  #frame { width: ${width}px; background: #fff; border-radius: 8px; box-shadow: 0 1px 4px rgba(0,0,0,.14); overflow: hidden; }
  #card .ac-pushButton { font: 600 14px 'Segoe UI', 'Apple SD Gothic Neo', sans-serif; background: #fff; color: #242424;
    border: 1px solid #D1D1D1; border-radius: 4px; padding: 6px 14px; min-height: 32px; }
  #caption { width: ${width}px; margin-top: 8px; font-size: 11px; color: #707070; }
</style>
<script src="file://${path.join(acDir, "markdown-it/dist/markdown-it.min.js")}"></script>
<script src="file://${path.join(acDir, "adaptivecards/dist/adaptivecards.min.js")}"></script>
</head><body>
<div id="frame"><div id="card"></div></div>
<div id="caption">adaptivecards ${acVersion} (JS SDK), Teams 유사 host config로 렌더링. Teams 화면 캡처가 아닙니다.</div>
<script>
  const md = window.markdownit();
  AdaptiveCards.AdaptiveCard.onProcessMarkdown = (text, result) => { result.outputHtml = md.renderInline(text); result.didProcess = true; };
  const ac = new AdaptiveCards.AdaptiveCard();
  ac.hostConfig = new AdaptiveCards.HostConfig(${JSON.stringify(hostConfig)});
  const errors = [];
  const ctx = new AdaptiveCards.SerializationContext(); ac.parse(${JSON.stringify(card)}, ctx);
  for (let i = 0; i < ctx.eventCount; i++) errors.push(ctx.getEventAt(i).message);
  window.__validation = ac.validateProperties();
  window.__parseEvents = errors;
  document.getElementById('card').appendChild(ac.render());
</script></body></html>`;

const tmp = path.join(path.dirname(path.resolve(outFile)), ".render-card.tmp.html");
fs.writeFileSync(tmp, html);
const browser = await chromium.launch();
try {
  const page = await browser.newPage({ deviceScaleFactor: 2, viewport: { width: width + 48, height: 800 } });
  const consoleErrors = [];
  page.on("pageerror", (e) => consoleErrors.push(String(e)));
  await page.goto("file://" + tmp);
  await page.waitForTimeout(300);
  if (consoleErrors.length) throw new Error("page errors: " + consoleErrors.join(" | "));
  const events = await page.evaluate(() => window.__parseEvents);
  const val = await page.evaluate(() => ({ count: window.__validation.validationEvents.length,
    msgs: window.__validation.validationEvents.map((e) => e.message) }));
  const body = await page.$("body");
  await body.screenshot({ path: outFile });
  console.log(JSON.stringify({ out: outFile, width, adaptivecards: acVersion, parseEvents: events, validationEvents: val, pageErrors: consoleErrors }));
  if (consoleErrors.length) process.exitCode = 1;
} finally {
  await browser.close();
  if (!process.env.KEEP_HTML) fs.rmSync(tmp, { force: true });
}
