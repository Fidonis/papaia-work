// The thumbs of an answer: what the person chose goes to work-bff, which keeps it with the answer
// and passes it on without the person. Only for answers work-bff calls `rateable`.

import { useQueryClient } from "@tanstack/react-query";

import { api, ApiError } from "../../api/client";
import { keys } from "../../api/queries";
import type { Conversation, Thumb } from "../../api/types";
import { useI18n } from "../../i18n";
import { Thumbs } from "../rating/Thumbs";

interface Props {
  conversationId: string;
  messageId: string;
  rating: Thumb | null;
}

export function AnswerRating({ conversationId, messageId, rating }: Props) {
  const { t } = useI18n();
  const queryClient = useQueryClient();

  const rate = async (next: Thumb | null) => {
    const key = keys.conversation(conversationId);
    try {
      await api(`/api/v1/conversations/${conversationId}/messages/${messageId}/rating`, {
        method: "PUT",
        body: { rating: next ?? "withdrawn" },
      });
    } catch (error) {
      // No longer to be rated, e.g. because the administration switched the traces off.
      if (error instanceof ApiError && error.status === 404) void queryClient.invalidateQueries({ queryKey: key });
      throw error;
    }
    queryClient.setQueryData<Conversation>(key, (old) =>
      old ? { ...old, messages: old.messages.map((m) => (m.id === messageId ? { ...m, rating: next } : m)) } : old,
    );
  };

  return (
    <Thumbs
      value={rating}
      onRate={rate}
      texts={{
        group: t("chat.rate"),
        up: t("chat.rate.up"),
        down: t("chat.rate.down"),
        thanks: t("chat.rate.thanks"),
        failed: t("chat.rate.failed"),
      }}
    />
  );
}
