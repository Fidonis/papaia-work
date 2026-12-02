// The Content Security Policy check of the browser checks (scripts/browser/csp-check.mjs) with a
// stand-in for playwright-core's Chromium: the command line, the pages it opens, the policy it
// leaves in force and what makes it fail. The run in a real browser is scripts/browser-check.sh.
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterEach, describe, expect, it, vi } from "vitest";

import {
  EXIT_FAIL,
  EXIT_OK,
  EXIT_USAGE,
  FORMAT,
  SPECIMEN,
  STORE,
  UsageError,
  fromConsole,
  fromEvent,
  main,
  parseOptions,
  run,
} from "../../../scripts/browser/csp-check.mjs";

const BASE = "http://127.0.0.1:8411";
const POLICY = "default-src 'self'; style-src 'self'";
const INLINE_STYLE =
  "Refused to apply inline style because it violates the following Content Security Policy " +
  "directive: \"style-src 'self'\". Either the 'unsafe-inline' keyword, a hash ('sha256-...'), " +
  "or a nonce ('nonce-...') is required to enable inline execution.";
const IMAGE =
  "Refused to load the image 'https://cdn.example/a.png' because it violates the following " +
  "Content Security Policy directive: \"img-src 'self' data:\".";

/** A stand-in for playwright-core's `chromium`: each path answers as `answers` says (status,
 * policy, events the init script kept, console errors, whether the listener is there). */
function fakeChromium(answers = {}) {
  const log = { contexts: [], visited: [], closed: [] };
  const page = (theme) => {
    const handlers = {};
    let answer = {};
    return {
      on(event, handler) {
        handlers[event] = handler;
      },
      async goto(url) {
        const path = new URL(url).pathname;
        log.visited.push(`${theme} ${path}`);
        answer = answers[path] ?? {};
        for (const text of answer.console ?? []) {
          handlers.console?.({
            type: () => "error",
            text: () => text,
            location: () => ({ url, lineNumber: 3, columnNumber: 7 }),
          });
        }
        return {
          status: () => answer.status ?? 200,
          headerValue: async (name) => (name === "content-security-policy" ? (answer.policy ?? POLICY) : null),
        };
      },
      async evaluate(_fn, arg) {
        if (arg !== STORE) return undefined;
        return answer.listener === false ? null : (answer.events ?? []);
      },
      async waitForLoadState() {},
      async close() {},
    };
  };
  const chromium = {
    async launch() {
      return {
        async newContext(options) {
          const context = {
            options,
            initScripts: [],
            async addInitScript(script, arg) {
              context.initScripts.push({ script, arg });
            },
            async newPage() {
              return page(options.colorScheme);
            },
            async close() {
              log.closed.push(`context ${options.colorScheme}`);
            },
          };
          log.contexts.push(context);
          return context;
        },
        async close() {
          log.closed.push("browser");
        },
      };
    },
  };
  return { chromium, log };
}

function options(...pages) {
  return parseOptions(["--base-url", BASE, ...pages.flatMap((p) => ["--page", p])]);
}

describe("the command line", () => {
  it("takes the pages once each and adds the specimen page", () => {
    const parsed = options("/", "/c", "/", SPECIMEN, "/help");
    expect(parsed.baseUrl).toBe(BASE);
    expect(parsed.paths).toEqual(["/", "/c", SPECIMEN, "/help"]);
    expect(parsed.themes).toEqual(["light", "dark"]);
    expect(options("/").paths).toEqual(["/", SPECIMEN]);
  });

  it.each([
    [[]],
    [["--base-url", BASE]],
    [["--page", "/"]],
    [["--base-url", `${BASE}/c`, "--page", "/"]],
    [["--base-url", "http://anna:x@127.0.0.1:8411", "--page", "/"]],
    [["--base-url", "file:///etc", "--page", "/"]],
    [["--base-url", BASE, "--page", "//evil.example/"]],
    [["--base-url", BASE, "--page", "/c/../admin"]],
    [["--base-url", BASE, "--page", "relative"]],
    [["--base-url", BASE, "--page", "/", "--themes", "light,blue"]],
    [["--base-url", BASE, "--page", "/", "--themes", "dark,dark"]],
    [["--base-url", BASE, "--page", "/", "--known", "ui/a11y-known.yaml"]],
  ])("refuses %j before a browser starts", (argv) => {
    expect(() => parseOptions(argv)).toThrow(UsageError);
  });
});

describe("a run", () => {
  it("opens every page in both themes under the policy as served", async () => {
    const { chromium, log } = fakeChromium();
    const report = await run({ chromium, ...options("/", "/c") });
    expect(log.contexts.map((c) => c.options.colorScheme)).toEqual(["light", "dark"]);
    for (const context of log.contexts) {
      expect(context.options.bypassCSP).toBeUndefined();
      expect(context.initScripts.map((s) => s.arg)).toEqual([STORE]);
    }
    expect(log.visited).toEqual([
      "light /",
      "light /c",
      `light ${SPECIMEN}`,
      "dark /",
      "dark /c",
      `dark ${SPECIMEN}`,
    ]);
    expect(log.closed).toEqual(["context light", "context dark", "browser"]);
    expect(report.format).toBe(FORMAT);
    expect(report.status).toBe("pass");
    expect(report.violations).toEqual([]);
    expect(report.visits[0]).toEqual({ page: "/", theme: "light", status: 200, policy: POLICY });
  });

  it("fails on a violation event or a console error that names the policy", async () => {
    const event = {
      directive: "style-src-attr",
      blockedURI: "inline",
      sourceFile: `${BASE}/assets/main-AbC123.js`,
      lineNumber: 12,
      columnNumber: 34,
      sample: "",
      disposition: "enforce",
    };
    const { chromium } = fakeChromium({ "/c": { events: [event] }, [SPECIMEN]: { console: [IMAGE] } });
    const report = await run({ chromium, ...options("/", "/c") });
    expect(report.status).toBe("fail");
    expect(report.violations).toHaveLength(4);
    expect(report.violations[0]).toEqual({
      page: "/c",
      theme: "light",
      via: "event",
      directive: "style-src-attr",
      blocked_uri: "inline",
      source: `${BASE}/assets/main-AbC123.js:12:34`,
      sample: "",
      disposition: "enforce",
    });
    expect(report.violations[1]).toMatchObject({
      page: SPECIMEN,
      theme: "light",
      via: "console",
      directive: "img-src",
      blocked_uri: "https://cdn.example/a.png",
      source: `${BASE}${SPECIMEN}:3:7`,
    });
  });

  it.each([
    [{ status: 308 }, "HTTP 308"],
    [{ policy: "" }, "without a Content-Security-Policy"],
    [{ listener: false }, "listener"],
  ])("fails a page that answers %j", async (answer, message) => {
    const { chromium } = fakeChromium({ "/": answer });
    const report = await run({ chromium, ...options("/") });
    expect(report.status).toBe("fail");
    expect(report.errors).toHaveLength(2);
    expect(report.errors[0]).toMatchObject({ page: "/", theme: "light" });
    expect(report.errors[0].message).toContain(message);
    expect(report.visits.map((v) => v.page)).toEqual([SPECIMEN, SPECIMEN]);
  });
});

describe("violations", () => {
  const at = { page: "/", theme: "dark" };

  it("reads directive and blocked address from Chromium's console text", () => {
    expect(fromConsole(at, "error", INLINE_STYLE, { url: `${BASE}/` })).toMatchObject({
      directive: "style-src",
      blocked_uri: "inline",
      source: `${BASE}/:0:0`,
    });
    const evaluate =
      "Refused to evaluate a string as JavaScript because 'unsafe-eval' is not an allowed source " +
      "of script in the following Content Security Policy directive: \"script-src 'self'\".";
    expect(fromConsole(at, "error", evaluate, undefined)).toMatchObject({
      directive: "script-src",
      blocked_uri: "eval",
      source: "",
    });
  });

  it("ignores other console messages", () => {
    expect(fromConsole(at, "warning", INLINE_STYLE, {})).toBeNull();
    expect(fromConsole(at, "error", "Failed to load resource: 404", {})).toBeNull();
  });

  it("keeps an event without a source file", () => {
    expect(fromEvent(at, { directive: "img-src", blockedURI: "https://cdn.example/a.png" })).toEqual({
      page: "/",
      theme: "dark",
      via: "event",
      directive: "img-src",
      blocked_uri: "https://cdn.example/a.png",
      source: "",
      sample: "",
      disposition: "",
    });
  });
});

describe("the exit code and the report", () => {
  const folders = [];
  afterEach(() => {
    vi.restoreAllMocks();
    for (const folder of folders.splice(0)) rmSync(folder, { recursive: true, force: true });
  });

  it("is 2 for a usage error, 0 without and 1 with a violation", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const folder = mkdtempSync(join(tmpdir(), "csp-check-"));
    folders.push(folder);
    const report = join(folder, "csp.json");
    const argv = ["--base-url", BASE, "--page", "/", "--report", report];
    expect(await main(["--page", "/"], fakeChromium().chromium)).toBe(EXIT_USAGE);
    expect(await main(argv, fakeChromium().chromium)).toBe(EXIT_OK);
    expect(JSON.parse(readFileSync(report, "utf-8")).status).toBe("pass");
    expect(await main(argv, fakeChromium({ "/": { console: [IMAGE] } }).chromium)).toBe(EXIT_FAIL);
    expect(JSON.parse(readFileSync(report, "utf-8")).violations).toHaveLength(2);
  });
});
