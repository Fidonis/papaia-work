// The pages around the conversations the frame's panel links: all conversations (/c), renaming
// one (/c/:id/rename) and deleting one (/c/:id/delete). The panel is written by work-bff with the
// document, so after a change these pages load the next page as a new document.

import { useState, type FormEvent } from "react";
import { Link, useParams } from "react-router";

import { api } from "../../api/client";
import { useConversation, useConversations, useFrame } from "../../api/queries";
import { Loading, NotFound } from "../../frame/parts";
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
      <p className="alert error" role="alert">
        <ErrorText failure={failureOf(conversations.error)} />
      </p>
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

function useNamed(id: string) {
  const frame = useFrame();
  const conversation = useConversation(id);
  const label = conversation.data ? conversation.data.title || frame.data?.untitled || "" : "";
  return { conversation, label };
}

/** /c/:id/rename: a new title for the conversation. */
export function RenamePage() {
  const { id = "" } = useParams<{ id: string }>();
  const { t } = useI18n();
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
      await api(`/api/v1/conversations/${id}`, { method: "PATCH", body: { title: next } });
      window.location.assign(`/c/${id}`);
    } catch (error) {
      setFailure(failureOf(error));
    }
  };

  return (
    <section className="page">
      <form className="page-inner narrow conversation-form" onSubmit={(event) => void save(event)}>
        <label className="field wide">
          <span>{t("nav.renameLabel")}</span>
          <input
            className="input"
            value={value}
            maxLength={200}
            required
            autoFocus
            onChange={(event) => setTitle(event.target.value)}
          />
        </label>
        {failure ? (
          <p className="alert error" role="alert">
            <ErrorText failure={failure} />
          </p>
        ) : null}
        <div className="action-row">
          <button type="submit" className="btn primary">
            {t("conversations.save")}
          </button>
          <Link className="btn ghost" to={`/c/${id}`}>
            {t("conversations.cancel")}
          </Link>
        </div>
      </form>
    </section>
  );
}

/** /c/:id/delete: deleting the conversation for good, after a question. */
export function DeletePage() {
  const { id = "" } = useParams<{ id: string }>();
  const { t } = useI18n();
  const turns = useTurns();
  const { conversation, label } = useNamed(id);
  const [failure, setFailure] = useState<Failure | null>(null);

  if (conversation.isError) return <NotFound />;
  if (!conversation.data) return <Loading />;

  const remove = async () => {
    turns.stop(id);
    try {
      await api(`/api/v1/conversations/${id}`, { method: "DELETE" });
      window.location.assign("/");
    } catch (error) {
      setFailure(failureOf(error));
    }
  };

  return (
    <section className="page">
      <div className="page-inner narrow conversation-form">
        <p>{t("nav.confirmDelete", { title: label })}</p>
        {failure ? (
          <p className="alert error" role="alert">
            <ErrorText failure={failure} />
          </p>
        ) : null}
        <div className="action-row">
          <button type="button" className="btn danger" onClick={() => void remove()}>
            {t("nav.delete")}
          </button>
          <Link className="btn ghost" to={`/c/${id}`}>
            {t("conversations.cancel")}
          </Link>
        </div>
      </div>
    </section>
  );
}
