// What the links of an answer point to. The text is read with the parser that renders it, so
// that what counts as cited is what the person sees as a link: not an address in a block of
// code, and also one before a full stop or written in another form of the same address.

import remarkGfm from "remark-gfm";
import remarkMath, { type Options as MathOptions } from "remark-math";
import remarkParse from "remark-parse";
import { unified, type PluggableList } from "unified";

/** The reference of a document of the knowledge search (work-bff, `mcp/knowledge.py`). */
export const DOCUMENT_REFERENCE = /^#source-/;

export const REMARK_PLUGINS: PluggableList = [
  remarkGfm,
  [remarkMath, { singleDollarTextMath: true } satisfies MathOptions],
];

/** `url` as the target of a link: http and https only. */
export function webAddress(url: string): string | null {
  try {
    const parsed = new URL(url);
    const web = parsed.protocol === "https:" || parsed.protocol === "http:";
    // A user name before the host reads like the host.
    return web && !parsed.username && !parsed.password ? parsed.href : null;
  } catch {
    return null;
  }
}

/** What a link to `href` cites: the document it refers to, or the page at its address. The
 * renderer percent-encodes some characters that `URL` leaves alone; both forms are one page. */
export function citationTarget(href: string): string | null {
  if (DOCUMENT_REFERENCE.test(href)) return href;
  return webAddress(href)?.replace(/[[\\\]^`{|}]/g, encodeURIComponent) ?? null;
}

/**
 * Many models write LaTeX with \( … \) and \[ … \]; remark-math knows only dollar signs.
 * Code spans and fenced blocks are left alone.
 */
export function normalizeMath(text: string): string {
  return text
    .split(/(```[\s\S]*?```|`[^`\n]*`)/g)
    .map((part, index) =>
      index % 2 === 1
        ? part
        : part
            .replace(/\\\[([\s\S]+?)\\\]/g, (_, body: string) => `\n$$\n${body.trim()}\n$$\n`)
            .replace(/\\\(([\s\S]+?)\\\)/g, (_, body: string) => `$${body.trim()}$`),
    )
    .join("");
}

interface Node {
  type: string;
  url?: string;
  identifier?: string;
  children?: Node[];
}

/** The targets `text` links to, in the order of its links, each once. */
export function linkedTargets(text: string): string[] {
  const links: Node[] = [];
  const definitions = new Map<string, string>();
  const visit = (node: Node) => {
    if (node.type === "link" || node.type === "linkReference") links.push(node);
    // The first definition of a name counts.
    if (node.type === "definition" && node.identifier && !definitions.has(node.identifier)) {
      definitions.set(node.identifier, node.url ?? "");
    }
    node.children?.forEach(visit);
  };
  visit(unified().use(remarkParse).use(REMARK_PLUGINS).parse(normalizeMath(text)) as Node);
  const targets = links.map((link) => citationTarget(link.url ?? definitions.get(link.identifier ?? "") ?? ""));
  return [...new Set(targets.filter((target) => target !== null))];
}
