// Content Security Policy check of the workplace (docs/development.md, "Browser checks of the
// kit"). The kit's pk-conform and pk-audit open the pages with the policy bypassed, because they
// inject axe-core; this check opens the same pages under the policy as served and fails on every
// violation of it.
//
//   node scripts/browser/csp-check.mjs --base-url URL --page PATH [--page PATH ...]
//        [--themes light,dark] [--storage-state FILE] [--report FILE]
//
// Every page given with --page and /_kit/specimen is opened in Chromium in each theme (the
// browser's colour scheme and `data-theme`, as the kit's checks set them). The check records
// every `securitypolicyviolation` event of the page (an init script listens before the page's
// own scripts run) and every console error that names a Content Security Policy. A page that
// does not answer 200, comes without a policy or has no listener fails as well, so a missing
// header cannot pass as a clean run. The report (--report, papaia-work.csp-check/1) lists each
// violation with page, theme, directive, blocked URI and source.
//
// Exit: 0 no violation, 1 a violation or a page that failed, 2 usage (checked before a browser
// starts). playwright-core is the one scripts/browser-tools.sh installs to .pk/node_modules from
// scripts/browser/package-lock.json; Chromium comes with the Playwright image.
import { realpathSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";

export const FORMAT = "papaia-work.csp-check/1";
export const SPECIMEN = "/_kit/specimen";
// The window property the init script keeps the page's violation events in.
export const STORE = "__workCspViolations";
export const EXIT_OK = 0;
export const EXIT_FAIL = 1;
export const EXIT_USAGE = 2;

// pk-audit's viewport, the first width of the design check.
const VIEWPORT = { width: 1440, height: 900 };
// How long a page may keep loading after `load` before it is read anyway.
const IDLE_MS = 5000;
const MAX_PAGES = 200;
// scripts/browser-tools.sh installs playwright-core below .pk/ of the repository.
const TOOLS = new URL("../../.pk/", import.meta.url);

const HELP = `usage: node scripts/browser/csp-check.mjs --base-url URL --page PATH [--page PATH ...]
                [--themes light,dark] [--storage-state FILE] [--report FILE]
Opens every page and ${SPECIMEN} under the Content Security Policy as served and reports
every violation. Exit: 0 none, 1 a violation or a page that failed, 2 usage.`;

export class UsageError extends Error {}

/** Origin of the server under test: http(s), no credentials, no path beyond "/". */
export function checkBaseUrl(raw) {
  let url;
  try {
    url = new URL(raw);
  } catch {
    throw new UsageError("--base-url is not a URL");
  }
  if (!["http:", "https:"].includes(url.protocol) || url.username || url.password || url.search || url.hash) {
    throw new UsageError("--base-url must be http(s)://host[:port] without credentials, query or fragment");
  }
  if (url.pathname !== "/") throw new UsageError("--base-url must not carry a path");
  return url.origin;
}

/** A page path: absolute, no scheme-relative form, no dot segments. */
export function checkPath(raw) {
  if (!/^\/(?!\/)[A-Za-z0-9._~/%-]{0,200}$/.test(raw) || /(^|\/)\.\.?(\/|$)/.test(raw)) {
    throw new UsageError(`page path ${JSON.stringify(raw.slice(0, 40))} must be an absolute path`);
  }
  return raw;
}

/** The pages to open: each once, in the order given, and the specimen page. */
export function withSpecimen(paths) {
  return [...new Set([...paths, SPECIMEN])];
}

/** The command line, checked before a browser starts. */
export function parseOptions(argv) {
  let values;
  try {
    ({ values } = parseArgs({
      args: argv,
      strict: true,
      options: {
        "base-url": { type: "string" },
        page: { type: "string", multiple: true },
        themes: { type: "string" },
        "storage-state": { type: "string" },
        report: { type: "string" },
        help: { type: "boolean" },
      },
    }));
  } catch (error) {
    throw new UsageError(error instanceof Error ? error.message : String(error));
  }
  if (values.help) return { help: true };
  if (!values["base-url"] || !values.page?.length) {
    throw new UsageError("--base-url and at least one --page are required");
  }
  if (values.page.length > MAX_PAGES) throw new UsageError(`at most ${MAX_PAGES} pages`);
  const themes = (values.themes ?? "light,dark").split(",");
  if (themes.some((t) => t !== "light" && t !== "dark") || new Set(themes).size !== themes.length) {
    throw new UsageError("--themes must be light, dark or light,dark");
  }
  return {
    help: false,
    baseUrl: checkBaseUrl(values["base-url"]),
    paths: withSpecimen(values.page.map(checkPath)),
    themes,
    storageState: values["storage-state"],
    report: values.report,
  };
}

function place(file, line, column) {
  return file ? `${file}:${line ?? 0}:${column ?? 0}` : "";
}

/** A violation from a `securitypolicyviolation` event the init script kept. */
export function fromEvent(at, event) {
  return {
    page: at.page,
    theme: at.theme,
    via: "event",
    directive: event.directive || "",
    blocked_uri: event.blockedURI || "",
    source: place(event.sourceFile, event.lineNumber, event.columnNumber),
    sample: event.sample || "",
    disposition: event.disposition || "",
  };
}

/** A violation from a console message, or null when the message is no error about a policy.
 * Chromium writes, for example: Refused to load the image 'https://cdn.example/a.png' because it
 * violates the following Content Security Policy directive: "img-src 'self' data:". */
export function fromConsole(at, type, text, location) {
  if (type !== "error" || !/content security policy/i.test(text)) return null;
  const directive = /directive:?\s*"([^"\s]+)/.exec(text)?.[1] ?? "";
  const head = text.split(" because ")[0];
  const quoted = /'([^']+)'/.exec(head)?.[1];
  const blocked = quoted ?? (/\binline\b/i.test(head) ? "inline" : /\b(?:eval|evaluate)\b/i.test(head) ? "eval" : "");
  return {
    page: at.page,
    theme: at.theme,
    via: "console",
    directive,
    blocked_uri: blocked,
    source: place(location?.url, location?.lineNumber, location?.columnNumber),
    sample: "",
    text,
  };
}

/** The report: every visit, violation and page that failed. */
export function summarize({ baseUrl, paths, themes, visits, violations, errors }) {
  return {
    format: FORMAT,
    status: violations.length || errors.length ? "fail" : "pass",
    base_url: baseUrl,
    pages: paths,
    themes,
    visits,
    violations,
    errors,
  };
}

// --- in the page (handed to the browser as source, so self-contained) -----------------------

/** Init script: keeps every violation event of the document, before the page's scripts run. */
function listen(store) {
  if (Object.hasOwn(window, store)) return;
  const seen = [];
  // Not writable: the page's own scripts cannot replace the list.
  Object.defineProperty(window, store, { value: seen });
  document.addEventListener(
    "securitypolicyviolation",
    (event) => {
      seen.push({
        directive: event.effectiveDirective || event.violatedDirective,
        blockedURI: event.blockedURI,
        sourceFile: event.sourceFile,
        lineNumber: event.lineNumber,
        columnNumber: event.columnNumber,
        sample: event.sample,
        disposition: event.disposition,
      });
    },
    true,
  );
}

/** Waits for fonts and finite animations, then for the tasks that dispatch violation events. */
async function settle() {
  await document.fonts.ready;
  const finite = document.getAnimations().filter((a) => a.effect?.getTiming().iterations !== Infinity);
  await Promise.all(finite.map((a) => a.finished.catch(() => undefined)));
  await new Promise((resolve) => setTimeout(resolve, 100));
}

function setTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
}

function readStore(store) {
  return Array.isArray(window[store]) ? window[store] : null;
}

// --- in Node ---------------------------------------------------------------------------------

async function visit(page, url, at, violations) {
  const response = await page.goto(url, { waitUntil: "load" });
  if (!response) throw new Error(`${url}: no response`);
  const status = response.status();
  const policy = (await response.headerValue("content-security-policy")) ?? "";
  if (status !== 200) throw new Error(`${url}: HTTP ${status}`);
  if (!policy) throw new Error(`${url}: answered without a Content-Security-Policy`);
  await page.evaluate(setTheme, at.theme);
  await page.waitForLoadState("networkidle", { timeout: IDLE_MS }).catch(() => undefined);
  await page.evaluate(settle);
  const events = await page.evaluate(readStore, STORE);
  if (events === null) throw new Error(`${url}: the listener for violation events is missing`);
  violations.push(...events.map((event) => fromEvent(at, event)));
  return { ...at, status, policy };
}

/** Opens every page in every theme with `chromium` and returns the report. */
export async function run({ chromium, baseUrl, paths, themes, storageState }) {
  const visits = [];
  const violations = [];
  const errors = [];
  const browser = await chromium.launch();
  try {
    for (const theme of themes) {
      // The policy stays in force: the pages run under it exactly as served.
      const context = await browser.newContext({
        viewport: VIEWPORT,
        colorScheme: theme,
        locale: "de",
        reducedMotion: "reduce",
        ...(storageState ? { storageState } : {}),
      });
      try {
        await context.addInitScript(listen, STORE);
        for (const path of paths) {
          const at = { page: path, theme };
          const page = await context.newPage();
          page.on("console", (message) => {
            const found = fromConsole(at, message.type(), message.text(), message.location());
            if (found) violations.push(found);
          });
          try {
            visits.push(await visit(page, new URL(path, baseUrl).href, at, violations));
          } catch (error) {
            errors.push({ ...at, message: error instanceof Error ? error.message : String(error) });
          } finally {
            await page.close();
          }
        }
      } finally {
        await context.close();
      }
    }
  } finally {
    await browser.close();
  }
  return summarize({ baseUrl, paths, themes, visits, violations, errors });
}

function loadChromium() {
  const require = createRequire(new URL("package.json", TOOLS));
  return require("playwright-core").chromium;
}

function write(path, report) {
  const text = JSON.stringify(report, null, 2) + "\n";
  if (path) writeFileSync(path, text, "utf-8");
  else process.stdout.write(text);
}

/** The command line; `chromium` stands in for playwright-core's in tests. */
export async function main(argv, chromium) {
  let options;
  try {
    options = parseOptions(argv);
  } catch (error) {
    console.error(`csp-check: ${error instanceof Error ? error.message : String(error)}`);
    return error instanceof UsageError ? EXIT_USAGE : EXIT_FAIL;
  }
  if (options.help) {
    console.log(HELP);
    return EXIT_OK;
  }
  try {
    const report = await run({ chromium: chromium ?? loadChromium(), ...options });
    write(options.report, report);
    for (const v of report.violations) {
      console.error(`${v.page} (${v.theme}) ${v.directive || "?"}: ${v.blocked_uri || "?"} at ${v.source || "?"} [${v.via}]`);
    }
    for (const e of report.errors) console.error(`${e.page} (${e.theme}): ${e.message}`);
    return report.status === "pass" ? EXIT_OK : EXIT_FAIL;
  } catch (error) {
    console.error(`csp-check: ${error instanceof Error ? error.message : String(error)}`);
    return EXIT_FAIL;
  }
}

function invokedDirectly() {
  try {
    return Boolean(process.argv[1]) && realpathSync(process.argv[1]) === fileURLToPath(import.meta.url);
  } catch {
    return false;
  }
}

if (invokedDirectly()) process.exitCode = await main(process.argv.slice(2));
