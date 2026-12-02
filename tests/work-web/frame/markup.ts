// Comparing markup the front end renders with markup work-bff or the kit writes: the shared
// files in tests/fixtures, compared as trees of tags, attributes and text.

import { readFileSync } from "node:fs";
import { join, resolve } from "node:path";

// Vitest runs in the workspace src/work-web.
const ROOT = resolve(process.cwd(), "../..");

/** A file of tests/fixtures, shared with the tests of work-bff. */
export function fixture(name: string): string {
  return readFileSync(join(ROOT, "tests/fixtures", name), "utf-8");
}

export type Shape = string | { tag: string; attrs: Record<string, string>; children: Shape[] };

/** The children of `node` as tags, attributes and text; whitespace between tags is left out. */
export function shape(node: Node, ignore: readonly string[] = []): Shape[] {
  const out: Shape[] = [];
  for (const child of Array.from(node.childNodes)) {
    if (child.nodeType === Node.TEXT_NODE) {
      const text = (child.textContent ?? "").replace(/\s+/g, " ").trim();
      if (text) out.push(text);
    } else if (child instanceof Element) {
      const attrs = Object.fromEntries(
        Array.from(child.attributes)
          .filter((attr) => !ignore.includes(attr.name))
          .map((attr) => [attr.name, attr.value]),
      );
      out.push({ tag: child.tagName.toLowerCase(), attrs, children: shape(child, ignore) });
    }
  }
  return out;
}

/** The shape of an HTML fragment. */
export function shapeOf(html: string, ignore: readonly string[] = []): Shape[] {
  const template = document.createElement("template");
  template.innerHTML = html;
  return shape(template.content, ignore);
}
