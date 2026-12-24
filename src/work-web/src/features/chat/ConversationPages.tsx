// The pages around the conversations the frame's panel links: all conversations (/c) with the
// search over them, renaming one (/c/:id/rename) and deleting one (/c/:id/delete, the kit's
// pattern 5). A change updates the cached list, so the panel follows at once
// (frame/ConversationPanel.tsx), and the router opens the next page, which confirms the change
// with a toast.

import { panelRowActionsLabel } from "@papaia/kit";
import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { api } from "../../api/client";
import {
  keys,
  useConversation,
  useConversationPages,
  useFrame,
  useMe,
  withConversation,
  withoutConversation,
} from "../../api/queries";
import type { Conversation, ConversationList, ConversationSummary } from "../../api/types";
import { announced } from "../../frame/bridge";
import { Button, Field } from "../../frame/controls";
import { DestructiveDialog } from "../../frame/dialog";
import { Moment } from "../../frame/formats";
import { SPRITE } from "../../frame/Icon";
import { ActionsHead, HeadCell, LoadMore, TableScroll, useSorting } from "../../frame/lists";
import { rowLabel } from "../../frame/panel";
import { ActionsMenu, NotFound } from "../../frame/parts";
import { EmptyState, ErrorMessage, Loading } from "../../frame/states";
import { useI18n } from "../../i18n";
import { failureOf, type Failure } from "../../lib/errors";
import { SearchField, SearchResults, useSearchInput } from "./ConversationSearch";
import { DeletionMark, RetentionNote } from "./Retention";
import { useTurns } from "./turns";

type ConversationColumn = "name" | "changed";

/**
 * /c: every conversation of the person in a table of pattern 1, newest first; sorted by name or
 * change, loaded page by page while scrolling, "Umbenennen" and "Löschen" in each row's
 * "Weitere Aktionen". The search over titles and messages stands above; while it holds a query,
 * its results take the table's place.
 */
export function ConversationsPage() {
  const { t, locale } = useI18n();
  const frame = useFrame();
  const me = useMe();
  const { sorting, sortBy } = useSorting<ConversationColumn>({ key: "changed", direction: "descending" });
  const conversations = useConversationPages({
    sort: sorting.key === "name" ? "title" : "updated",
    order: sorting.direction === "ascending" ? "asc" : "desc",
  });
  const search = useSearchInput();
  const untitled = frame.data?.untitled ?? "";
  const items = conversations.data;

  if (conversations.isPending) return <Loading />;
  if (!items) {
    return <ErrorMessage failure={failureOf(conversations.error)} onRetry={() => void conversations.refetch()} />;
  }
  if (items.length === 0) {
    return (
      <section className="page">
        <div className="page-inner">
          <EmptyState icon="chat">{t("nav.empty")}</EmptyState>
        </div>
      </section>
    );
  }
  const sortCell = (key: ConversationColumn, label: string) => (
    <HeadCell
      sort={sorting.key === key ? sorting.direction : null}
      sortLabel={t("table.sortBy", { column: label })}
      onSort={() => sortBy(key)}
    >
      {label}
    </HeadCell>
  );
  return (
    <section className="page">
      <div className="page-inner">
        <SearchField text={search.text} onText={search.setText} onSubmit={search.submit} />
        <RetentionNote />
        {search.query ? (
          <SearchResults query={search.query} />
        ) : (
          <>
            <TableScroll label={t("conversations.table")}>
              <table className="pk-table">
                <thead>
                  <tr>
                    {sortCell("name", t("conversations.name"))}
                    {sortCell("changed", t("conversations.changed"))}
                    <ActionsHead />
                  </tr>
                </thead>
                <tbody>
                  {items.map((conversation) => {
                    const label = rowLabel(conversation.title, untitled);
                    return (
                      <tr key={conversation.id}>
                        <td>
                          <Link className="pk-link" to={`/c/${conversation.id}`}>
                            {label}
                          </Link>{" "}
                          <DeletionMark at={conversation.delete_after} />
                        </td>
                        <td>
                          <Moment value={conversation.updated_at} />
                        </td>
                        <td>
                          <ActionsMenu
                            label={panelRowActionsLabel(label, locale)}
                            sprite={SPRITE}
                            size="sm"
                            csrfToken={me.data?.csrf_token ?? ""}
                            items={[
                              { label: t("nav.rename"), href: `/c/${conversation.id}/rename` },
                              { label: t("dialog.delete"), href: `/c/${conversation.id}/delete`, destructive: true },
                            ]}
                            link={(item, className) => (
                              <Link
                                className={className}
                                data-pk-destructive={item.destructive ? "" : undefined}
                                to={item.href}
                              >
                                {item.label}
                              </Link>
                            )}
                          />
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </TableScroll>
            <LoadMore query={conversations} />
          </>
        )}
      </div>
    </section>
  );
}

/** The conversation `id` and its label as the panel shows it. */
function useNamed(id: string) {
  const frame = useFrame();
  const conversation = useConversation(id);
  const label = conversation.data ? rowLabel(conversation.data.title, frame.data?.untitled ?? "") : "";
  return { conversation, label };
}

/** /c/:id/rename: a new title for the conversation. */
export function RenamePage() {
  const { id = "" } = useParams<{ id: string }>();
  const { t } = useI18n();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { conversation } = useNamed(id);
  const [title, setTitle] = useState<string | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);

  if (conversation.isError) return <NotFound correlationId={failureOf(conversation.error).correlationId} />;
  if (!conversation.data) return <Loading />;
  const value = title ?? conversation.data.title;

  const save = async (event: FormEvent) => {
    event.preventDefault();
    const next = value.trim();
    if (!next) return;
    try {
      const updated = await api<ConversationSummary>(`/api/v1/conversations/${id}`, {
        method: "PATCH",
        body: { title: next },
      });
      queryClient.setQueryData<ConversationList>(keys.conversations, (list) => withConversation(list, updated));
      queryClient.setQueryData<Conversation>(keys.conversation(id), (old) => (old ? { ...old, ...updated } : old));
      // The order by name and what the search shows changed with it.
      queryClient.removeQueries({ queryKey: keys.conversationPages });
      queryClient.removeQueries({ queryKey: keys.conversationSearch });
      void navigate(`/c/${id}`, { state: announced(t("panel.renamed", { title: updated.title })) });
    } catch (error) {
      setFailure(failureOf(error));
    }
  };

  return (
    <section className="page">
      <form className="page-inner narrow" onSubmit={(event) => void save(event)}>
        <Field label={t("nav.renameLabel")} required>
          {(control) => (
            <input
              {...control}
              value={value}
              maxLength={200}
              autoFocus
              onChange={(event) => setTitle(event.target.value)}
            />
          )}
        </Field>
        {failure ? <ErrorMessage failure={failure} /> : null}
        <div className="pk-form-actions">
          <Button variant="primary" type="submit">
            {t("conversations.save")}
          </Button>
          <Link className="pk-btn" data-pk-variant="ghost" to={`/c/${id}`}>
            {t("conversations.cancel")}
          </Link>
        </div>
      </form>
    </section>
  );
}

/** /c/:id/delete: deleting the conversation for good, after the question of pattern 5. */
export function DeletePage() {
  const { id = "" } = useParams<{ id: string }>();
  const { t } = useI18n();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const turns = useTurns();
  const me = useMe();
  const { conversation, label } = useNamed(id);
  const [failure, setFailure] = useState<Failure | null>(null);

  if (conversation.isError) return <NotFound correlationId={failureOf(conversation.error).correlationId} />;
  if (!conversation.data) return <Loading />;

  const remove = async () => {
    turns.stop(id);
    try {
      await api(`/api/v1/conversations/${id}`, { method: "DELETE" });
      queryClient.setQueryData<ConversationList>(keys.conversations, (list) => withoutConversation(list, id));
      // Nothing of a deleted conversation stays in the pages or in a result.
      queryClient.removeQueries({ queryKey: keys.conversationPages });
      queryClient.removeQueries({ queryKey: keys.conversationSearch });
      void navigate("/", { state: announced(t("panel.deleted", { title: label })) });
      queryClient.removeQueries({ queryKey: keys.conversation(id), exact: true });
    } catch (error) {
      setFailure(failureOf(error));
    }
  };

  return (
    <section className="page">
      <div className="page-inner narrow">
        <DestructiveDialog
          id="work-delete"
          object={label}
          csrfToken={me.data?.csrf_token ?? ""}
          failure={failure ? <ErrorMessage failure={failure} /> : null}
          onCancel={() => void navigate(`/c/${id}`)}
          onDelete={() => void remove()}
        />
      </div>
    </section>
  );
}
