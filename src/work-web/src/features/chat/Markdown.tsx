// Markdown of the chat module. Raw HTML from the model is never rendered (concept N4), and
// images are shown as links: an image would be fetched automatically and could carry data
// out of the conversation (concept §7.3, "links and hosts are not fetched automatically").
//
// KaTeX lays formulas out with style properties (heights, vertical alignment), and GFM tables
// align their cells with one; react-markdown hands them to React, which sets them through the
// CSSOM, so they need no 'unsafe-inline' in the Content Security Policy.

import "katex/dist/katex.min.css";

import { createContext, memo, useContext, useState, type ReactNode } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import rehypeKatex from "rehype-katex";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";

import { Button } from "../../frame/controls";
import { Icon } from "../../frame/Icon";
import { useI18n } from "../../i18n";
import { copyText } from "../../lib/clipboard";
import { webAddress } from "./Sources";

function CodeBlock({ language, children }: { language: string; children: ReactNode }) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);
  const text = String(children).replace(/\n$/, "");
  return (
    <div className="code">
      <div className="code-bar">
        <span>{language || "text"}</span>
        <Button
          variant="ghost"
          size="sm"
          onClick={async () => {
            if (await copyText(text)) {
              setCopied(true);
              setTimeout(() => setCopied(false), 1500);
            }
          }}
        >
          {copied ? <Icon name="check" size="sm" /> : <Icon name="copy" size="sm" />}
          {copied ? t("chat.copied") : t("chat.codeCopy")}
        </Button>
      </div>
      <pre>
        <code>{text}</code>
      </pre>
    </div>
  );
}

/**
 * Renderers for fenced blocks of a given language, provided by the view around the
 * conversation (e.g. the analysis renders `papaia-view` blocks as a suggestion card).
 * A renderer returns null to fall back to the plain code block.
 */
export type CodeRenderers = Record<string, (text: string) => ReactNode | null>;

const CodeRenderersContext = createContext<CodeRenderers>({});
export const CodeRenderersProvider = CodeRenderersContext.Provider;

/** The numbers of an answer's sources by address, for documents by reference (`#source-…`): a
 * link to one of them carries its number. */
const CitationsContext = createContext<ReadonlyMap<string, number>>(new Map());
export const CitationsProvider = CitationsContext.Provider;

/** The reference of a document of the knowledge search (work-bff, `mcp/knowledge.py`). */
const DOCUMENT_REFERENCE = /^#source-/;

/** A link text that only says "source" or names a number is replaced by the number. */
const BARE_CITATION = /^\s*(\[?\d+\]?|quelle|source)\s*\d*\s*$/i;

function useComponents(): Components {
  const { t } = useI18n();
  const citations = useContext(CitationsContext);
  const renderers = useContext(CodeRenderersContext);
  return {
    code({ className, children }) {
      const match = /language-([\w+#.-]+)/.exec(className ?? "");
      const text = String(children);
      if (!match && !text.includes("\n")) return <code className="inline">{children}</code>;
      const language = match?.[1] ?? "";
      const custom = renderers[language]?.(text.replace(/\n$/, ""));
      if (custom) return <>{custom}</>;
      return <CodeBlock language={language}>{children}</CodeBlock>;
    },
    pre({ children }) {
      return <>{children}</>;
    },
    a({ href, children }) {
      const document = DOCUMENT_REFERENCE.test(href ?? "");
      const cited = href ? citations.get(document ? href : (webAddress(href) ?? "")) : undefined;
      const text = (
        <>
          {cited && typeof children === "string" && BARE_CITATION.test(children) ? null : children}
          {cited ? <sup className="cite">[{cited}]</sup> : null}
        </>
      );
      // A reference is no address; the list below the answer names the document.
      if (document) return text;
      return (
        <a href={href} target="_blank" rel="noopener noreferrer nofollow">
          {text}
        </a>
      );
    },
    img({ src, alt }) {
      const label = t("chat.link", { alt: alt || String(src ?? "") });
      return typeof src === "string" ? (
        <a href={src} target="_blank" rel="noopener noreferrer nofollow">
          {label}
        </a>
      ) : (
        <span>{label}</span>
      );
    },
    table({ children }) {
      return (
        <div className="table-wrap">
          <table>{children}</table>
        </div>
      );
    },
  };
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

export const Markdown = memo(function Markdown({ text }: { text: string }) {
  const components = useComponents();
  return (
    <div className="md">
      <ReactMarkdown
        remarkPlugins={[remarkGfm, [remarkMath, { singleDollarTextMath: true }]]}
        rehypePlugins={[[rehypeKatex, { throwOnError: false, strict: "ignore" }]]}
        components={components}
        skipHtml
      >
        {normalizeMath(text)}
      </ReactMarkdown>
    </div>
  );
});
