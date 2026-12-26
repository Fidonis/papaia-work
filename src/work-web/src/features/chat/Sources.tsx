// The sources of an answer that rests on a web or knowledge search: what the searches returned,
// never what the model wrote (concept: a source is only listed if the search returned it).
// work-bff sends http(s) addresses only; a link is made of nothing else here either. An answer
// cites a page by its address and a document by its reference (`#source-…`).

import { useId } from "react";

import type { DocumentSource, Message, Source } from "../../api/types";
import { useI18n, type MessageKey } from "../../i18n";
import { citationTarget, linkedTargets, webAddress } from "./links";

export { webAddress };

/** What an answer cites the source by: the reference of a document, the address of a page. */
export function citationKey(source: Source): string | null {
  return source.kind === "document" ? source.ref : citationTarget(source.url);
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

export interface AnswerSources {
  /** What the text cites, in the order it does: a number stays while the answer still grows. */
  cited: Source[];
  /** What the answer's own searches returned and no part of the answer cites. */
  searched: Source[];
}

/** The sources of an answer, from its own searches and from earlier ones its text cites; each
 * page and each document once. A hit alone is no source: the search returns the nearest
 * documents also where none answers the question. `linked` is what the text links to, `later`
 * what the text links the answer goes on with after a confirmation: a hit cited there is not one
 * the answer does not cite. A view that renders often passes both, as reading them takes time. */
export function answerSources(
  message: Pick<Message, "tools" | "content">,
  earlier: Source[],
  linked = linkedTargets(message.content),
  later: string[] = [],
): AnswerSources {
  const own = (message.tools ?? []).flatMap((line) => line.sources ?? []);
  const place = (source: Source) => linked.indexOf(citationKey(source) ?? "");
  const found = new Map<string, Source>();
  for (const source of [...own, ...earlier.filter((one) => place(one) >= 0)]) {
    const key = citationKey(source);
    if (!key) continue;
    const known = found.get(key);
    if (!known) found.set(key, source);
    else if (known.kind === "document" && source.kind === "document") found.set(key, join(known, source));
  }
  const all = [...found.values()];
  return {
    cited: all.filter((source) => place(source) >= 0).sort((a, b) => place(a) - place(b)),
    searched: all.filter((source) => place(source) < 0 && !later.includes(citationKey(source) ?? "")),
  };
}

/** For each message the text its answer goes on with in the messages after it, as one that
 * paused for a confirmation does; null while the answer is not complete. */
export function laterText(messages: Pick<Message, "role" | "content" | "status" | "tools">[]): (string | null)[] {
  const later: (string | null)[] = [];
  let rest: string | null = "";
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const message = messages[index];
    if (message?.role !== "assistant") {
      later[index] = rest = "";
      continue;
    }
    const open =
      message.status === "streaming" ||
      (message.tools ?? []).some((line) => line.status === "pending" && line.action_id);
    later[index] = open ? null : rest;
    rest = open || rest === null ? null : `${message.content}\n\n${rest}`;
  }
  return later;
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

/** The cited sources carry the numbers of the text, the others have none. */
export function SourceList({ sources, cited }: { sources: Source[]; cited: boolean }) {
  const { t } = useI18n();
  const id = useId();
  if (!sources.length) return null;
  const List = cited ? "ol" : "ul";
  return (
    <section className="sources" aria-labelledby={id}>
      <h3 id={id}>{t(cited ? "chat.sources" : "chat.searched")}</h3>
      <List>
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
      </List>
    </section>
  );
}
