// The memory of the platform in a conversation: whether it counts here, and the way to the page
// of papaia Me where the person keeps it. The workplace has no editor of its own for it.

import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api } from "../../api/client";
import { keys, useConversation, useMe } from "../../api/queries";
import type { Conversation, ConversationSummary } from "../../api/types";
import { Notice } from "../../frame/controls";
import { useI18n } from "../../i18n";

/** The page of papaia Me; nothing where the installation has no memory or no papaia Me. */
export function MemoryLink() {
  const { t } = useI18n();
  const url = useMe().data?.memory?.url;
  if (!url) return null;
  return (
    <a className="pk-link" href={url}>
      {t("memory.open")}
    </a>
  );
}

/** The switch on the page, for a text elsewhere that leads to it. */
export const MEMORY_SWITCH = "memory-here";

interface Props {
  on: boolean;
  onChange: (on: boolean) => void;
  disabled?: boolean;
}

/** Nothing while the installation has no memory. */
export function MemoryChoice({ on, onChange, disabled }: Props) {
  const { t } = useI18n();
  const memory = useMe().data?.memory;
  if (!memory) return null;
  return (
    <p className="memory-choice">
      <label>
        <input
          id={MEMORY_SWITCH}
          type="checkbox"
          role="switch"
          checked={on}
          disabled={disabled}
          onChange={(event) => onChange(event.target.checked)}
        />{" "}
        {t("memory.here")}
      </label>{" "}
      <MemoryLink />
    </p>
  );
}

/** The choice of an existing conversation, stored with it; it counts from the next answer on. */
export function ConversationMemory({ conversationId }: { conversationId: string }) {
  const { t } = useI18n();
  const conversation = useConversation(conversationId);
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  if (!conversation.data) return null;

  const change = async (memory: boolean) => {
    setBusy(true);
    setFailed(false);
    try {
      await api<ConversationSummary>(`/api/v1/conversations/${conversationId}`, { method: "PATCH", body: { memory } });
      queryClient.setQueryData<Conversation>(keys.conversation(conversationId), (old) => (old ? { ...old, memory } : old));
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <MemoryChoice on={conversation.data.memory ?? true} disabled={busy} onChange={(on) => void change(on)} />
      {failed ? <Notice tone="error">{t("memory.failed")}</Notice> : null}
    </>
  );
}
