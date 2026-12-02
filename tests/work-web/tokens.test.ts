// The kit's rules for the sources of the front end (docs/kit-integration.md: D37, §6.5, §15):
// colours, fonts and radii only from the kit's tokens, no style attribute in markup (the Content
// Security Policy has no 'unsafe-inline' for styles), symbols only from the kit's sprite.

import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, resolve } from "node:path";

// Vitest runs in the workspace src/work-web.
const ROOT = resolve(process.cwd(), "../..");
const SRC = join(ROOT, "src/work-web/src");

/** Literals that stay: the file below src/work-web/src, the declaration and why. */
const ALLOWED: { file: string; literal: string; reason: string }[] = [
  {
    file: "styles/tokens.css",
    literal: "--radius-full: 999px",
    reason: "a pill: the value the kit's own pills use (papaia-kit.css); the kit has no token for it",
  },
];

interface Finding {
  file: string;
  text: string;
  rule: string;
}

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? sources(path) : /\.(css|tsx?)$/.test(name) ? [path] : [];
  });
}

const HEX = /#[0-9a-f]{3,8}\b/i;
const COLOUR_FUNCTION = /\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color|color-mix)\(/gi;
// A kit colour with an alpha: rgb(var(--pk-color-<role>-rgb) / 35%).
const TOKEN_CHANNELS = /^rgba?\(\s*var\(--pk-color-[a-z-]+-rgb\)/i;
const NAMED =
  /\b(?:white|black|red|green|blue|gr[ae]y|silver|orange|yellow|purple|pink|brown|navy|teal|maroon|olive|lime|aqua|fuchsia|gold|beige|ivory|tan)\b/i;
const COLOUR_PROPERTY =
  /^(?:color|background(?:-color)?|border(?:-[a-z]+)*|outline(?:-color)?|fill|stroke|box-shadow|text-shadow|text-decoration(?:-color)?|caret-color|accent-color|column-rule(?:-color)?)$/;
const GENERIC_FAMILY = /\b(?:serif|sans-serif|monospace|cursive|fantasy|system-ui|ui-monospace|ui-sans-serif|ui-serif|emoji|math)\b/i;
const LENGTH = /-?\d*\.?\d+(?:px|rem|em|%|vh|vw|vmin|vmax|ch|ex|pt)\b/g;

function colourFunctions(value: string): string[] {
  return [...value.matchAll(COLOUR_FUNCTION)]
    .filter((m) => !TOKEN_CHANNELS.test(value.slice(m.index)))
    .map((m) => m[0]);
}

/** The declarations of a stylesheet, without comments: [property, value]. */
function declarations(css: string): [string, string][] {
  const blocks = [...css.replace(/\/\*[\s\S]*?\*\//g, "").matchAll(/\{([^{}]*)\}/g)];
  return blocks.flatMap((block) =>
    block[1]!.split(";").flatMap((part): [string, string][] => {
      const colon = part.indexOf(":");
      return colon > 0 ? [[part.slice(0, colon).trim().toLowerCase(), part.slice(colon + 1).trim()]] : [];
    }),
  );
}

function withoutVariables(value: string): string {
  let rest = value;
  while (/var\([^()]*\)/.test(rest)) rest = rest.replace(/var\([^()]*\)/g, "");
  return rest;
}

function cssFindings(file: string, css: string): Finding[] {
  const found: Finding[] = [];
  for (const [property, value] of declarations(css)) {
    const text = `${property}: ${value}`;
    const add = (rule: string) => found.push({ file, text, rule });
    if (HEX.test(value) || colourFunctions(value).length) add("colour");
    else if (COLOUR_PROPERTY.test(property) && NAMED.test(value)) add("colour");
    if (property === "font-family" && !/^(?:inherit|var\(--[a-z-]+\))$/.test(value)) add("font");
    if (property === "font" && value !== "inherit" && (/["']/.test(value) || GENERIC_FAMILY.test(value) || !value.includes("var(--"))) {
      add("font");
    }
    if (/(?:^|-)radius(?:-[a-z]+)*$/.test(property)) {
      const lengths = withoutVariables(value).match(LENGTH) ?? [];
      if (lengths.some((length) => length !== "50%" && Number.parseFloat(length) !== 0)) add("radius");
    }
  }
  return found;
}

function scriptFindings(file: string, source: string): Finding[] {
  const found: Finding[] = [];
  const rules: [string, RegExp][] = [
    ["style attribute", /\sstyle=\{/g],
    ["colour", /["'`]#[0-9a-f]{3,8}["'`]/gi],
    ["colour", /\b(?:fill|stroke|color|stopColor|floodColor|lightingColor)=["'](?!none["']|currentColor["']|var\(--)[^"']*["']/g],
    ["font", /\bfontFamily\b/g],
    ["symbol set", /from\s+["'](?:@tabler\/|lucide|react-icons|@heroicons\/|@fortawesome\/)[^"']*["']/g],
  ];
  for (const [rule, pattern] of rules) {
    for (const m of source.matchAll(pattern)) found.push({ file, text: m[0].trim(), rule });
  }
  for (const name of colourFunctions(source)) found.push({ file, text: name, rule: "colour" });
  return found;
}

const all: Finding[] = sources(SRC).flatMap((path) => {
  const file = relative(SRC, path).split("\\").join("/");
  const text = readFileSync(path, "utf-8");
  return path.endsWith(".css") ? cssFindings(file, text) : scriptFindings(file, text);
});
const allowed = (finding: Finding) => ALLOWED.some((a) => a.file === finding.file && finding.text.includes(a.literal));

describe("the sources of the front end", () => {
  it("take colours, fonts and radii only from the kit's tokens", () => {
    expect(all.filter((f) => f.rule !== "style attribute" && f.rule !== "symbol set" && !allowed(f))).toEqual([]);
  });

  it("keep a small allow list whose every entry is still needed and says why", () => {
    for (const entry of ALLOWED) {
      expect(entry.reason.length, entry.literal).toBeGreaterThan(20);
      expect(all.some((f) => f.file === entry.file && f.text.includes(entry.literal)), entry.literal).toBe(true);
    }
  });

  it("write no style attribute, which the Content Security Policy would refuse", () => {
    expect(all.filter((f) => f.rule === "style attribute")).toEqual([]);
  });

  it("draw symbols only from the kit's sprite", () => {
    expect(all.filter((f) => f.rule === "symbol set")).toEqual([]);
    const manifest = JSON.parse(readFileSync(join(ROOT, "src/work-web/package.json"), "utf-8")) as {
      dependencies: Record<string, string>;
    };
    expect(Object.keys(manifest.dependencies).filter((name) => /icons|fontsource/.test(name))).toEqual([]);
  });
});

describe("the literal scan", () => {
  it("finds what it is meant to find", () => {
    const css = [
      ".a { color: #0a2f4d; background: rgb(0 0 0 / 10%); border: 1px solid white; }",
      ".b { font-family: \"Inter\", sans-serif; font: 600 1rem system-ui; border-radius: 6px; }",
      ".c { border-top-left-radius: 0.5rem; --radius-x: 4px; }",
    ].join("\n");
    expect(cssFindings("x.css", css).map((f) => f.rule)).toEqual([
      "colour",
      "colour",
      "colour",
      "font",
      "font",
      "radius",
      "radius",
      "radius",
    ]);
    const tsx = '<i style={{ color: "red" }} /><path fill="#fff" stroke="blue" />';
    expect(scriptFindings("x.tsx", tsx).map((f) => f.rule)).toEqual(["style attribute", "colour", "colour", "colour"]);
  });

  it("lets the kit's tokens pass", () => {
    const css = [
      ".a { color: var(--pk-color-text); background: rgb(var(--pk-color-neutral-rgb) / 35%); }",
      ".b { font: 600 var(--text-sm) var(--font-heading); font-family: var(--pk-font-mono); font: inherit; }",
      ".c { border-radius: calc(var(--pk-radius-btn) / 4); border-radius: 50%; border-radius: 0 0 var(--radius) var(--radius); }",
      ".d { border: 1px solid transparent; white-space: nowrap; }",
    ].join("\n");
    expect(cssFindings("x.css", css)).toEqual([]);
    expect(scriptFindings("x.tsx", '<path fill="var(--series)" stroke="none" />')).toEqual([]);
  });
});
