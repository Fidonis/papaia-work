import { IconMessages } from "@tabler/icons-react";
import { useEffect } from "react";
import { Link, useParams } from "react-router";

import { ApiError } from "../../api/client";
import { useConversation, useMe } from "../../api/queries";
import { useI18n } from "../../i18n";
import { ConversationView } from "./ConversationView";
import { ConversationModelSelect } from "./ModelSelect";
import { useIsRunning } from "./turns";

export function ChatPage() {
  const { id } = useParams<{ id: string }>();
  const { t } = useI18n();
  const me = useMe();
  const conversation = useConversation(id);
  const busy = useIsRunning(id ?? "");

  const partner = me.data?.partner_name ?? "papaia";
  const title = conversation.data?.title || t("nav.untitled");
  useEffect(() => {
    document.title = `${title} · ${t("app.name")} ${t("app.area")}`;
  }, [title, t]);

  if (!id) return null;

  if (conversation.isError) {
    const notFound = conversation.error instanceof ApiError && conversation.error.status === 404;
    return (
      <section className="chat empty-state">
        <IconMessages size={32} aria-hidden />
        <p>{notFound ? t("chat.notFound") : t("chat.loadFailed")}</p>
        <Link className="btn" to="/">
          {t("chat.backToStart")}
        </Link>
      </section>
    );
  }

  return (
    <section className="chat" aria-labelledby="chat-title">
      <header className="chat-head">
        <h1 id="chat-title" className="ellipsis">
          {conversation.isPending ? "…" : title}
        </h1>
        <span className="tag subtle hide-narrow">{t("chat.partnerNote", { partner })}</span>
        <ConversationModelSelect conversationId={id} disabled={busy} />
      </header>
      <ConversationView conversationId={id} tools />
    </section>
  );
}
