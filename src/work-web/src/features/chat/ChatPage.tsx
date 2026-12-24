import { useLocation, useParams } from "react-router";

import { ApiError } from "../../api/client";
import { useConversation, useFrame } from "../../api/queries";
import { useFrameTitle } from "../../frame/FrameBridge";
import { NotFound } from "../../frame/parts";
import { ErrorMessage } from "../../frame/states";
import { failureOf } from "../../lib/errors";
import { ConversationView } from "./ConversationView";

/** One conversation. Its title stands in the frame's page header; the choice of the
 * conversation partner (the model) in the composer. */
export function ChatPage() {
  const { id } = useParams<{ id: string }>();
  // A result of the search names the message behind "#" (ConversationSearch.tsx).
  const { hash } = useLocation();
  const frame = useFrame();
  const conversation = useConversation(id);

  const data = conversation.data;
  useFrameTitle(data ? data.title || frame.data?.untitled : undefined);

  if (!id) return null;

  if (conversation.isError) {
    const failure = failureOf(conversation.error);
    if (conversation.error instanceof ApiError && conversation.error.status === 404) {
      return <NotFound correlationId={failure.correlationId} />;
    }
    return <ErrorMessage failure={failure} onRetry={() => void conversation.refetch()} />;
  }

  return (
    <section className="chat">
      <ConversationView conversationId={id} tools found={hash.startsWith("#m-") ? hash.slice(3) : undefined} />
    </section>
  );
}
