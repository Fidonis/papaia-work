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
// A case counts after two seconds in view (features/debug/shown.ts), with some time to load.
const READ_MS = 3000;
// The share of the window the messages keep, whatever its size.
const LEAST_MESSAGES = 1 / 3;
const TOOLS = new URL("../../.pk/", import.meta.url);

/** Runs in the page as it is after loading, nothing scrolled: what is wrong with it, in words, and
 * the heights. */
function measure(leastMessages) {
  const findings = [];
  const inView = (element) => {
    // Each row of it: words that wrap do not fill the box around them.
    const rows = [...element.getClientRects()].filter((row) => row.width && row.height);
    if (!rows.length) return false;
    return rows.every((row) =>
      [row.top + 2, row.bottom - 2].every((y) =>
        [0.02, 0.2, 0.4, 0.6, 0.8, 0.98].every((across) => {
          const hit = document.elementFromPoint(row.left + row.width * across, y);
          return hit !== null && (element.contains(hit) || hit.contains(element));
        }),
      ),
    );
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
      // A phone has larger controls, which take height from the conversation.
      hasTouch: viewport.width < 768,
      isMobile: viewport.width < 768,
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
          // At once after loading nobody has read the notice; the message goes all the same.
          await write(page);
          if (sent[0]?.length !== 0) findings.push(`named too early: ${JSON.stringify(sent[0])}`);
          sent.length = 0;
          await page.waitForTimeout(READ_MS);
          const cases = await page.$$eval("[data-debug-case]", (all) => all.map((line) => line.dataset.debugCase));
          await write(page);
          if (JSON.stringify(sent.map((ids) => ids.sort())) !== JSON.stringify([cases.sort()])) {
            findings.push(`the message named ${JSON.stringify(sent)}, in view were ${JSON.stringify(cases)}`);
          }
          const field = page.locator("textarea");
          const before = (await field.boundingBox()).height;
          await field.fill("Zeile\nZeile\nZeile\nZeile");
          const after = (await field.boundingBox()).height;
          if (after < before + 40) findings.push(`the field does not grow: ${before} to ${after}`);
          await field.fill("");
          const send = await page.locator("[data-pk-composer-send]").boundingBox();
          if (viewport.width < 768 && Math.min(send.width, send.height) < 44) {
            findings.push(`the button to send has ${send.width} x ${send.height}`);
          }
          const label = await page.locator("[data-pk-composer-send]").innerText();
          if (!label.trim()) findings.push("the button to send has no name");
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
      await page.waitForTimeout(READ_MS);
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
    // Against the check itself and against the page: what nobody can read is found here and is
    // not named, and the person writes all the same.
    const HIDDEN = {
      "behind a dialog": () => {
        const dialog = document.createElement("dialog");
        dialog.id = "over";
        Object.assign(dialog.style, { position: "fixed", inset: "0 0 auto 0", margin: "0", width: "100vw", maxWidth: "none", height: "45vh", zIndex: "9999" });
        document.body.append(dialog);
        dialog.show();
      },
      "only the sentence behind a menu": () => {
        const line = document.querySelector(".debug-on .pk-message-text > p:nth-of-type(1)").getBoundingClientRect();
        const menu = document.createElement("div");
        menu.id = "over";
        menu.setAttribute("role", "menu");
        Object.assign(menu.style, {
          position: "fixed",
          top: `${line.top}px`,
          left: `${line.left}px`,
          width: `${line.width}px`,
          height: `${line.height}px`,
          background: "white",
          zIndex: "9999",
        });
        document.body.append(menu);
      },
      "only the cases behind a menu": () => {
        const line = document.querySelector(".debug-on .pk-message-text > p:nth-of-type(2)").getBoundingClientRect();
        const menu = document.createElement("div");
        menu.id = "over";
        menu.setAttribute("role", "menu");
        Object.assign(menu.style, {
          position: "fixed",
          top: `${line.top}px`,
          left: `${line.left}px`,
          width: `${line.width}px`,
          height: `${line.height}px`,
          background: "white",
          zIndex: "9999",
        });
        document.body.append(menu);
      },
      "cut off": () => {
        // A rule in a style sheet of the page: the policy allows none written into the document.
        document.adoptedStyleSheets = [new CSSStyleSheet()];
        document.adoptedStyleSheets[0].replaceSync(".debug-on { height: 3.2rem; overflow: hidden; }");
      },
    };
    for (const [how, hide] of Object.entries(HIDDEN)) {
      const sent = [];
      const { page, close } = await open(SIZES[1], conversation, { sent });
      const findings = [];
      await page.evaluate(hide);
      await page.waitForTimeout(READ_MS);
      const wrong = await page.evaluate(measure, 0);
      if (!wrong.findings.some((finding) => finding.endsWith("is not in view"))) {
        findings.push("this check takes it for in view");
      }
      const all = await page.locator("[data-debug-case]").count();
      await write(page);
      if (sent.length !== 1 || sent[0].length > (how === "cut off" ? all - 1 : 0)) findings.push(`the message named ${JSON.stringify(sent)}`);
      await page.evaluate(() => {
        document.getElementById("over")?.remove();
        document.adoptedStyleSheets = [];
      });
      await write(page);
      if (sent[1]?.length >= all) findings.push("named at once after it was uncovered");
      await page.waitForTimeout(READ_MS);
      await write(page);
      if (sent[2]?.length !== all) findings.push(`uncovered, the message named ${JSON.stringify(sent[2])}`);
      report(how, findings);
      await close();
    }
    // The keyboard of a phone takes half of the window, and the notice goes out of view behind it.
    const phone = SIZES[1];
    const keyboard = { width: phone.width, height: 300 };
    {
      const sent = [];
      const { page, close } = await open(phone, conversation, { sent });
      const findings = [];
      const all = await page.locator("[data-debug-case]").count();
      await page.waitForTimeout(READ_MS);
      await page.setViewportSize(keyboard);
      await page.locator("textarea").tap();
      await page.locator("textarea").pressSequentially("Hallo", { delay: 30 });
      await page.waitForTimeout(READ_MS);
      await write(page);
      if (sent[0]?.length !== all) findings.push(`read before, the message named ${JSON.stringify(sent[0])}`);
      // Another release while the person writes: what they read does not count for it.
      await page.route("**/api/v1/debug", async (route) => {
        const response = await route.fetch();
        const body = await response.json();
        await route.fulfill({ response, json: { ...body, central: { ...body.central, id: "another-release" } } });
      });
      await page.locator("textarea").fill("Hal");
      await page.evaluate(() => window.dispatchEvent(new Event("visibilitychange")));
      await page.waitForSelector('[data-debug-case="another-release"]', { state: "attached", timeout: 10000 });
      await write(page);
      if (sent[1]?.length !== 0) {
        findings.push(`after another release the message named ${JSON.stringify(sent[1])}`);
      }
      report("keyboard after reading", findings);
      await close();
    }
    {
      const sent = [];
      const { page, close } = await open(keyboard, conversation, { sent });
      const findings = [];
      await page.locator("textarea").tap();
      await page.waitForTimeout(READ_MS);
      await write(page);
      if (sent[0]?.length !== 0) findings.push(`never in view, but named: ${JSON.stringify(sent[0])}`);
      report("notice behind the keyboard", findings);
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
        if (style(".pk-composer-note > span").display === "none") wrong.push("the words on the partner are missing");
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
