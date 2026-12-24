// The sources of an answer that rests on a web search: what the searches returned, never what
// the model wrote (concept: a source is only listed if the search returned it). work-bff sends
// http(s) addresses only; a link is made of nothing else here either.

import { useId } from "react";

import type { Message, Source } from "../../api/types";
import { useI18n } from "../../i18n";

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

/** Whether `text` links exactly `url`, not only an address that starts with it. */
function cites(text: string, url: string): boolean {
  return text
    .split(url)
    .slice(1)
    .some((rest) => rest === "" || /^[\s)>"\]]/.test(rest));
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
 * earlier ones; each address once. */
export function answerSources(message: Pick<Message, "tools" | "content">, earlier: Source[]): Source[] {
  const own = (message.tools ?? []).flatMap((line) => line.sources ?? []);
  const found = new Map<string, Source>();
  for (const source of [...own, ...earlier.filter((s) => cites(message.content, s.url))]) {
    const address = webAddress(source.url);
    if (address && !found.has(address)) found.set(address, source);
  }
  return [...found.values()];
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
