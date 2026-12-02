// The pages around the conversations the frame's panel links: all conversations (/c), renaming
// one (/c/:id/rename) and deleting one (/c/:id/delete, the kit's pattern 5). A change updates the
// cached list, so the panel follows at once (frame/ConversationPanel.tsx), and the router opens
// the next page, which says the change in the frame's status region.

import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { api } from "../../api/client";
import { keys, useConversation, useConversations, useFrame, useMe, withConversation, withoutConversation } from "../../api/queries";
import type { Conversation, ConversationList, ConversationSummary } from "../../api/types";
import { announced } from "../../frame/bridge";
import { Button, Field, Notice } from "../../frame/controls";
import { rowLabel } from "../../frame/panel";
import { DestructiveDialog, Loading, NotFound } from "../../frame/parts";
import { useI18n } from "../../i18n";
import { ErrorText, failureOf, type Failure } from "../../lib/errors";
import { useTurns } from "./turns";

/** /c: every conversation of the person, newest first. */
export function ConversationsPage() {
  const { t, locale } = useI18n();
  const frame = useFrame();
  const conversations = useConversations();
  if (conversations.isPending) return <Loading />;
  if (conversations.isError) {
    return (
      <Notice tone="error">
        <ErrorText failure={failureOf(conversations.error)} />
      </Notice>
    );
  }
  const items = conversations.data.items;
  const date = new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short" });
  return (
    <section className="page">
      <div className="page-inner">
        {items.length === 0 ? (
          <p className="muted">{t("nav.empty")}</p>
        ) : (
          <table className="data">
            <thead>
              <tr>
                <th scope="col">{t("conversations.name")}</th>
                <th scope="col">{t("conversations.changed")}</th>
              </tr>
            </thead>
            <tbody>
              {items.map((conversation) => (
                <tr key={conversation.id}>
                  <td>
                    <Link to={`/c/${conversation.id}`}>{conversation.title || frame.data?.untitled}</Link>
                  </td>
                  <td>
                    <time dateTime={conversation.updated_at}>{date.format(new Date(conversation.updated_at))}</time>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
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

  if (conversation.isError) return <NotFound />;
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
        {failure ? (
          <Notice tone="error">
            <ErrorText failure={failure} />
          </Notice>
        ) : null}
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

  if (conversation.isError) return <NotFound />;
  if (!conversation.data) return <Loading />;

  const remove = async () => {
    turns.stop(id);
    try {
      await api(`/api/v1/conversations/${id}`, { method: "DELETE" });
      queryClient.setQueryData<ConversationList>(keys.conversations, (list) => withoutConversation(list, id));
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
          failure={
            failure ? (
              <Notice tone="error">
                <ErrorText failure={failure} />
              </Notice>
            ) : null
          }
          onCancel={() => void navigate(`/c/${id}`)}
          onDelete={() => void remove()}
        />
      </div>
    </section>
  );
}
