// The notice of debug in a real window (docs/development.md, "The notices of debug"). Right after
// loading, before the person can write, every case that applies has to be in view, and the
// conversation has to stay usable below it: the composer in view, and a third of the window for
// the messages. Tests in jsdom have no layout.
//
//   node scripts/browser/notice-check.mjs --base-url URL --page PATH [--page PATH ...]
//        --storage-state FILE [--pictures DIR]
//
// The pages come from scripts/serve-specimen.py, where debug of all conversations, of all of the
// person's own and of the conversation shown are on. Exit: 0 all well, 1 a finding, 2 usage.
import { createRequire } from "node:module";
import { join } from "node:path";
import { parseArgs } from "node:util";

import { checkBaseUrl, checkPath, UsageError } from "./csp-check.mjs";

const SIZES = [
  { width: 1440, height: 900 },
  { width: 390, height: 844 },
  { width: 320, height: 640 },
];
// Here the notice and the conversation need not fit, but the person can write all the same: enlarged
// to 200 %, with very large letters, and with the keyboard of a phone open.
const HARD = [
  { name: "zoom", width: 720, height: 450 },
  { name: "zoom-phone", width: 195, height: 422 },
  { name: "letters", width: 390, height: 844, letters: "200%" },
  { name: "keyboard", width: 320, height: 300 },
];
// No model service runs beside the test server: the choice of the model needs two.
const MODELS = { models: ["model-a", "model-b"], default: "model-a", names: { "model-a": "Modell A", "model-b": "Modell B" } };
// The share of the window the messages keep, whatever its size.
const LEAST_MESSAGES = 1 / 3;
const TOOLS = new URL("../../.pk/", import.meta.url);

/** Runs in the page as it is after loading, nothing scrolled: what is wrong with it, in words, and
 * the heights. */
function measure(leastMessages) {
  const findings = [];
  const inView = (element) => {
    const box = element.getBoundingClientRect();
    if (!box.width || !box.height) return false;
    return [box.top + 2, box.bottom - 2].every((y) => {
      const hit = document.elementFromPoint(box.left + Math.min(10, box.width / 2), y);
      return hit !== null && (element.contains(hit) || hit.contains(element));
    });
  };
  const cases = [...document.querySelectorAll("[data-debug-case]")];
  if (cases.length < 2) findings.push(`only ${cases.length} cases in the notice`);
  for (const line of cases) if (!inView(line)) findings.push(`"${line.textContent}" is not in view`);
  const notice = document.querySelector(".debug-notices > .pk-alert");
  for (const line of notice?.querySelectorAll(".pk-message-text > p") ?? []) {
    if (!inView(line)) findings.push(`"${line.textContent}" is not in view`);
  }
  if (document.querySelectorAll(".debug-notices > .pk-alert").length !== 1) findings.push("not one notice");
  const root = document.documentElement;
  if (root.scrollWidth > root.clientWidth) findings.push("the page scrolls sideways");
  const field = document.querySelector("textarea");
  const messages = document.querySelector(".messages");
  const heights = {
    notice: notice?.getBoundingClientRect().height,
    messages: messages?.clientHeight,
    composer: document.querySelector(".pk-composer")?.getBoundingClientRect().height,
  };
  if (messages) {
    if (messages.clientHeight < window.innerHeight * leastMessages) {
      findings.push(`the messages have ${messages.clientHeight} of ${window.innerHeight} pixels`);
    }
    if (!field || !inView(field)) findings.push("the composer is not in view");
    for (const [name, selector] of [
      ["the choice of the model", ".pk-composer select"],
      ["the hint that the partner can be wrong", ".disclaimer"],
    ]) {
      const element = document.querySelector(selector);
      if (!element || !inView(element)) findings.push(`${name} is not in view`);
    }
    const send = document.querySelector("[data-pk-composer-send]");
    if (!send || !inView(send)) findings.push("the button to send is not in view");
  }
  return { findings, heights };
}

async function main(argv) {
  let values;
  let base;
  let paths;
  try {
    ({ values } = parseArgs({
      args: argv,
      options: {
        "base-url": { type: "string" },
        page: { type: "string", multiple: true },
        "storage-state": { type: "string" },
        pictures: { type: "string" },
      },
    }));
    base = checkBaseUrl(values["base-url"] ?? "");
    paths = (values.page ?? []).map(checkPath);
    if (!paths.some((path) => path.startsWith("/c/")) || !values["storage-state"]) throw new UsageError("--page with a conversation and --storage-state are needed");
  } catch (error) {
    console.error(`notice-check: ${error.message}`);
    return 2;
  }
  const { chromium } = createRequire(TOOLS)("playwright-core");
  const browser = await chromium.launch();
  let failed = 0;
  const report = (name, findings, heights = "") => {
    failed += findings.length;
    console.log(`notice-check: ${name}: ${heights && `${JSON.stringify(heights)} `}${findings.join("; ") || "ok"}`);
  };
  const conversation = paths.find((path) => path.startsWith("/c/"));
  /** The page at `path`; `sent` gets the notices each message names, `debug` is that of the person. */
  const open = async (viewport, path, { sent = [], debug = true, letters } = {}) => {
    const context = await browser.newContext({
      viewport: { width: viewport.width, height: viewport.height },
      locale: "de",
      reducedMotion: "reduce",
      storageState: values["storage-state"],
    });
    const page = await context.newPage();
    await page.route("**/api/v1/models", (route) => route.fulfill({ json: MODELS }));
    await page.route("**/api/v1/conversations/*/messages", (route) => {
      sent.push((route.request().headers()["x-papaia-debug-notice"] ?? "").split(",").filter(Boolean));
      return route.fulfill({ status: 200, contentType: "text/event-stream", body: "" });
    });
    if (!debug) {
      await page.route("**/api/v1/me", async (route) => {
        const response = await route.fetch();
        await route.fulfill({ response, json: { ...(await response.json()), debug: false } });
      });
    }
    await page.goto(base + path, { waitUntil: "load" });
    if (letters) await page.evaluate((size) => (document.documentElement.style.fontSize = size), letters);
    if (debug) {
      await page.waitForFunction(() => document.querySelectorAll("[data-debug-case]").length >= 2, null, {
        timeout: 15000,
      });
    }
    await page.waitForSelector("textarea");
    await page.waitForTimeout(700);
    return { page, close: () => context.close() };
  };
  const write = async (page) => {
    await page.locator("textarea").fill("Hallo");
    await page.locator("[data-pk-composer-send]").click({ timeout: 5000 });
    await page.waitForTimeout(300);
  };
  try {
    for (const viewport of SIZES) {
      for (const path of paths) {
        const sent = [];
        const { page, close } = await open(viewport, path, { sent });
        const name = `${path === "/" ? "start" : "conversation"}-${viewport.width}`;
        if (values.pictures) await page.screenshot({ path: join(values.pictures, `notices-${name}.png`) });
        const { findings, heights } = await page.evaluate(measure, LEAST_MESSAGES);
        if (path === conversation) {
          const cases = await page.$$eval("[data-debug-case]", (all) => all.map((line) => line.dataset.debugCase));
          await write(page);
          if (JSON.stringify(sent.map((ids) => ids.sort())) !== JSON.stringify([cases.sort()])) {
            findings.push(`the message named ${JSON.stringify(sent)}, in view were ${JSON.stringify(cases)}`);
          }
          await page.locator(".debug-more").click();
          if (values.pictures) await page.screenshot({ path: join(values.pictures, `notices-${name}-open.png`) });
        }
        report(name, findings, heights);
        await close();
      }
    }
    for (const situation of HARD) {
      const sent = [];
      const { page, close } = await open(situation, conversation, { sent, letters: situation.letters });
      const findings = [];
      try {
        await write(page);
        if (sent.length !== 1) findings.push("nothing was sent");
      } catch (error) {
        findings.push(`nobody can write: ${error.message.split("\n")[0]}`);
      }
      if (values.pictures) await page.screenshot({ path: join(values.pictures, `notices-${situation.name}.png`) });
      report(situation.name, findings, { named: sent[0]?.length });
      await close();
    }
    // Without debug no rule of it applies: the page is as in an installation that has none.
    for (const viewport of SIZES) {
      const { page, close } = await open(viewport, conversation, { debug: false });
      const findings = await page.evaluate(() => {
        const wrong = [];
        const style = (selector) => getComputedStyle(document.querySelector(selector));
        if (document.querySelector(".debug-notices, .debug-off")) wrong.push("something of debug is on the page");
        if (style("#work-root").marginTop !== "0px") wrong.push("the page is moved");
        if (style(".partner-words").display === "none") wrong.push("the words on the partner are missing");
        if (style(".pk-composer-note").borderTopWidth !== "1px") wrong.push("the line of the composer is missing");
        if (style(".pk-composer").paddingTop !== "12px") wrong.push(`the composer has ${style(".pk-composer").paddingTop}`);
        return wrong;
      });
      report(`without-debug-${viewport.width}`, findings);
      await close();
    }
  } finally {
    await browser.close();
  }
  return failed ? 1 : 0;
}

process.exitCode = await main(process.argv.slice(2));
