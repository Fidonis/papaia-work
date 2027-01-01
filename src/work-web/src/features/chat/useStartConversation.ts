import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router";

import { api } from "../../api/client";
import { keys, withConversation } from "../../api/queries";
import type { Conversation, ConversationList, ConversationSummary } from "../../api/types";
import { announced } from "../../frame/bridge";
import { useI18n } from "../../i18n";
import { shownNotices } from "../debug/shown";
import { failureOf, type Failure } from "../../lib/errors";
import type { Attachment } from "./files";
import { useTurns, type Draft } from "./turns";

/**
 * A new conversation from a first message: created, shown in the panel, the message sent and the
 * conversation opened. `body` is what the conversation is created with.
 */
export function useStartConversation() {
  const { t, locale } = useI18n();
  const turns = useTurns();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<Failure | null>(null);
  const [unsent, setUnsent] = useState<Draft | null>(null);

  const start = async (body: Record<string, unknown>, model: string | null, text: string, files?: Attachment[]) => {
    const notices = shownNotices();
    setCreating(true);
    setError(null);
    try {
      const created = await api<ConversationSummary>("/api/v1/conversations", { method: "POST", body });
      // What a preset or a project gave the conversation is only in the conversation itself.
      const full = body.preset || body.project
        ? await api<Conversation>(`/api/v1/conversations/${created.id}`)
        : { ...created, messages: [], memory: body.memory !== false };
      queryClient.setQueryData<Conversation>(keys.conversation(created.id), full);
      // The panel shows the new conversation at once; the list comes again from work-bff.
      queryClient.setQueryData<ConversationList>(keys.conversations, (list) => withConversation(list, created, true));
      void queryClient.invalidateQueries({ queryKey: keys.conversations });
      void turns.start({ conversationId: created.id, content: text, files, model: model ?? full.model, locale, notices });
      void navigate(`/c/${created.id}`, { state: announced(t("panel.created")) });
    } catch (err) {
      setError(failureOf(err));
      // Nothing was sent: the message and its files go back to the composer.
      if (files?.length) setUnsent({ nonce: Date.now(), text, files });
    } finally {
      setCreating(false);
    }
  };

  return { start, creating, error, unsent };
}
