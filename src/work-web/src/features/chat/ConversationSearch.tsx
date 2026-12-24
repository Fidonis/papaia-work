// The search over the own conversations on /c (POST /api/v1/conversations/search). What the
// person searches for stays in the memory of this page: never in the address, which proxies
// log, and never stored by the browser.

import { useQueryClient } from "@tanstack/react-query";
import { Fragment, useEffect, useState } from "react";
import { Link } from "react-router";

import { keys, useConversationSearch, useFrame, useMe } from "../../api/queries";
import type { SearchHit } from "../../api/types";
import { Field } from "../../frame/controls";
import { Moment } from "../../frame/formats";
import { List, ListRow, LoadMore } from "../../frame/lists";
import { rowLabel } from "../../frame/panel";
import { ErrorMessage } from "../../frame/states";
import { useI18n } from "../../i18n";
import { failureOf } from "../../lib/errors";
import { DeletionMark } from "./Retention";

/** The longest query work-bff takes. */
const QUERY_MAX = 200;
/** While typing, a query is searched from this many characters; Enter searches any. */
const TYPED_MIN = 2;
const TYPED_PAUSE_MS = 300;

/**
 * The field's text and the query searched: the text after a pause in typing, or at once with
 * Enter. Both are kept while the person opens a result and comes back.
 */
export function useSearchInput() {
  const queryClient = useQueryClient();
  const [text, setText] = useState(() => queryClient.getQueryData<string>(keys.searchTerm) ?? "");
  const [query, setQuery] = useState(() => text.trim());

  useEffect(() => {
    queryClient.setQueryData(keys.searchTerm, text);
    const next = text.trim();
    const short = next.length < TYPED_MIN;
    // What was searched already stays, also a single character sent with Enter.
    const timer = window.setTimeout(
      () => setQuery((now) => (now === next ? now : short ? "" : next)),
      short ? 0 : TYPED_PAUSE_MS,
    );
    return () => window.clearTimeout(timer);
  }, [text, queryClient]);

  return { text, setText, query, submit: () => setQuery(text.trim()) };
}

export function SearchField({
  text,
  onText,
  onSubmit,
}: {
  text: string;
  onText: (text: string) => void;
  onSubmit: () => void;
}) {
  const { t } = useI18n();
  return (
    <form
      role="search"
      className="conversation-search"
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit();
      }}
    >
      <Field label={t("conversations.search")} hint={t("conversations.search.hint")}>
        {(control) => (
          // No `name`: nothing of it can reach an address.
          <input
            {...control}
            type="search"
            value={text}
            maxLength={QUERY_MAX}
            autoComplete="off"
            onChange={(event) => onText(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Escape" && text) {
                event.preventDefault();
                onText("");
              }
            }}
          />
        )}
      </Field>
    </form>
  );
}

/** The piece of the message around the match, the matching places marked. Plain text only. */
function Snippet({ hit }: { hit: SearchHit }) {
  const { t } = useI18n();
  const me = useMe();
  const speaker = hit.role === "user" ? t("chat.you") : (me.data?.partner_name ?? "papaia");
  return (
    <span className="search-snippet">
      {speaker}:{" "}
      {hit.snippet.map((part, index) =>
        part.match ? <mark key={index}>{part.text}</mark> : <Fragment key={index}>{part.text}</Fragment>,
      )}
    </span>
  );
}

export function SearchResults({ query }: { query: string }) {
  const { t } = useI18n();
  const frame = useFrame();
  const search = useConversationSearch(query);
  const hits = search.data;
  const untitled = frame.data?.untitled ?? "";

  let said = t("conversations.search.searching");
  if (hits && !search.isPlaceholderData) {
    said = hits.length
      ? t("conversations.search.count", { count: String(hits.length) })
      : t("conversations.search.none");
  }
  // The first page failed: there is nothing to show, not even from the query before.
  const failed = search.isError && !search.isFetchNextPageError;

  return (
    <>
      <p role="status" className="search-status">
        {failed ? "" : said}
      </p>
      {failed ? (
        <ErrorMessage failure={failureOf(search.error)} onRetry={() => void search.refetch()} />
      ) : null}
      {!failed && hits?.length ? (
        <>
          <List label={t("conversations.search.results")}>
            {hits.map((hit) => (
              <ListRow
                key={hit.id}
                linked
                symbol="chat"
                primary={
                  <Link
                    className="pk-list-link"
                    // The message stands behind "#", which a browser never sends.
                    to={hit.message_id ? `/c/${hit.id}#m-${hit.message_id}` : `/c/${hit.id}`}
                  >
                    {rowLabel(hit.title, untitled)}
                  </Link>
                }
                meta={hit.snippet.length ? <Snippet hit={hit} /> : null}
                trail={
                  <>
                    <DeletionMark at={hit.delete_after} /> <Moment value={hit.updated_at} show="list" />
                  </>
                }
              />
            ))}
          </List>
          <LoadMore query={search} />
        </>
      ) : null}
    </>
  );
}
