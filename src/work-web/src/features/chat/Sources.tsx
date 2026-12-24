// The sources of an answer that rests on a web or knowledge search: what the searches returned,
// never what the model wrote (concept: a source is only listed if the search returned it).
// work-bff sends http(s) addresses only; a link is made of nothing else here either. An answer
// cites a page by its address and a document by its reference (`#source-…`).

import { useId } from "react";

import type { DocumentSource, Message, Source } from "../../api/types";
import { useI18n, type MessageKey } from "../../i18n";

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

/** What an answer cites the source by: the reference of a document, the address of a page. */
export function citationKey(source: Source): string | null {
  return source.kind === "document" ? source.ref : webAddress(source.url);
}

/** Whether `text` links exactly `url`, not only an address that starts with it. */
function cites(text: string, url: string): boolean {
  return text
    .split(url)
    .slice(1)
    .some((rest) => rest === "" || /^[\s)>"\]]/.test(rest));
}

/** Page ranges in order; overlapping and neighbouring ones are one range. */
function mergePages(ranges: [number, number][]): [number, number][] {
  const merged: [number, number][] = [];
  for (const [first, last] of [...ranges].sort((a, b) => a[0] - b[0] || a[1] - b[1])) {
    const end = merged.at(-1);
    if (end && first <= end[1] + 1) end[1] = Math.max(end[1], last);
    else merged.push([first, last]);
  }
  return merged;
}

/** The same document found twice: one source with the places of both. */
function join(known: DocumentSource, more: DocumentSource): DocumentSource {
  return {
    ...known,
    url: known.url ?? more.url,
    pages: mergePages([...known.pages, ...more.pages]),
    chunks: [...new Set([...known.chunks, ...more.chunks])].sort((a, b) => a - b),
  };
}

/** What the answers before each message searched, for an answer that cites it again. */
export function sourcesBefore(messages: Pick<Message, "tools">[]): Source[][] {
  let earlier: Source[] = [];
  return messages.map((message) => {
    const before = earlier;
    const own = (message.tools ?? []).flatMap((line) => line.sources ?? []);
    if (own.length) earlier = [...earlier, ...own];
    return before;
  });
}

/** The sources of an answer: what its own searches returned, then what its text cites of
 * earlier ones; each page and each document once. */
export function answerSources(message: Pick<Message, "tools" | "content">, earlier: Source[]): Source[] {
  const own = (message.tools ?? []).flatMap((line) => line.sources ?? []);
  const found = new Map<string, Source>();
  const cited = earlier.filter((s) => cites(message.content, s.kind === "document" ? s.ref : s.url));
  for (const source of [...own, ...cited]) {
    const key = citationKey(source);
    if (!key) continue;
    const known = found.get(key);
    if (!known) found.set(key, source);
    else if (known.kind === "document" && source.kind === "document") found.set(key, join(known, source));
  }
  return [...found.values()];
}

/** "handbuch.pdf, Seite 3-5": the name of a document with the pages of its hits. */
export function documentLabel(
  source: DocumentSource,
  t: (key: MessageKey, params?: Record<string, string>) => string,
): string {
  if (!source.pages.length) return source.title;
  const pages = source.pages.map(([first, last]) => (first === last ? `${first}` : `${first}-${last}`)).join(", ");
  const single = source.pages.length === 1;
  return `${source.title}, ${t(single ? "chat.source.page" : "chat.source.pages", { pages })}`;
}

function DocumentItem({ source }: { source: DocumentSource }) {
  const { t } = useI18n();
  const address = source.url ? webAddress(source.url) : null;
  const label = documentLabel(source, t);
  const place = source.personal
    ? t("chat.source.personal")
    : source.collection
      ? t("chat.source.collection", { collection: source.collection })
      : null;
  return (
    <li>
      {address ? (
        <a href={address} target="_blank" rel="noopener noreferrer nofollow">
          {label}
        </a>
      ) : (
        <span className="source-document">{label}</span>
      )}
      {place ? <span className="source-address">{place}</span> : null}
    </li>
  );
}

export function SourceList({ sources }: { sources: Source[] }) {
  const { t } = useI18n();
  const id = useId();
  if (!sources.length) return null;
  return (
    <section className="sources" aria-labelledby={id}>
      <h3 id={id}>{t("chat.sources")}</h3>
      <ol>
        {sources.map((source) => {
          if (source.kind === "document") return <DocumentItem key={source.ref} source={source} />;
          const address = webAddress(source.url);
          return address ? (
            <li key={address}>
              <a href={address} target="_blank" rel="noopener noreferrer nofollow">
                {source.title}
              </a>
              <span className="source-address">{address}</span>
            </li>
          ) : null;
        })}
      </ol>
    </section>
  );
}
