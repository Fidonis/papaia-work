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
    if (!paths.length || !values["storage-state"]) throw new UsageError("--page and --storage-state are needed");
  } catch (error) {
    console.error(`notice-check: ${error.message}`);
    return 2;
  }
  const { chromium } = createRequire(TOOLS)("playwright-core");
  const browser = await chromium.launch();
  let failed = 0;
  try {
    for (const viewport of SIZES) {
      const context = await browser.newContext({
        viewport,
        locale: "de",
        reducedMotion: "reduce",
        storageState: values["storage-state"],
      });
      for (const path of paths) {
        const page = await context.newPage();
        await page.goto(base + path, { waitUntil: "load" });
        await page.waitForFunction(() => document.querySelectorAll("[data-debug-case]").length >= 2, null, {
          timeout: 15000,
        });
        await page.waitForTimeout(500);
        const name = `${path === "/" ? "start" : "conversation"}-${viewport.width}`;
        if (values.pictures) await page.screenshot({ path: join(values.pictures, `notices-${name}.png`) });
        const { findings, heights } = await page.evaluate(measure, LEAST_MESSAGES);
        failed += findings.length;
        console.log(`notice-check: ${name}: ${JSON.stringify(heights)} ${findings.join("; ") || "ok"}`);
        await page.close();
      }
      await context.close();
    }
  } finally {
    await browser.close();
  }
  return failed ? 1 : 0;
}

process.exitCode = await main(process.argv.slice(2));
