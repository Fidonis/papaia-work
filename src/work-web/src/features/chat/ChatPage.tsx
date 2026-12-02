import { IconMessages } from "@tabler/icons-react";
import { Link, useParams } from "react-router";

import { ApiError } from "../../api/client";
import { useConversation, useFrame } from "../../api/queries";
import { useFrameTitle } from "../../frame/FrameBridge";
import { useI18n } from "../../i18n";
import { ConversationView } from "./ConversationView";

/** One conversation. Its title stands in the frame's page header; the choice of the
 * conversation partner (the model) in the composer. */
export function ChatPage() {
  const { id } = useParams<{ id: string }>();
  const { t } = useI18n();
  const frame = useFrame();
  const conversation = useConversation(id);

  const data = conversation.data;
  useFrameTitle(data ? data.title || frame.data?.untitled : undefined);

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
    <section className="chat">
      <ConversationView conversationId={id} tools />
    </section>
  );
}
