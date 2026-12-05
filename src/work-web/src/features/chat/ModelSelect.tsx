import { useQueryClient } from "@tanstack/react-query";
import { useId } from "react";

import { api } from "../../api/client";
import { keys, useConversation, useModels } from "../../api/queries";
import type { Conversation, ConversationSummary } from "../../api/types";
import { useI18n } from "../../i18n";

interface Props {
  value: string | null;
  onChange: (model: string) => void;
  disabled?: boolean;
}

/** Shown only where there is a choice: with one model the organisation decided for the person. */
export function ModelSelect({ value, onChange, disabled }: Props) {
  const { t } = useI18n();
  const models = useModels();
  const id = useId();
  const list = models.data?.models ?? [];
  if (list.length < 2) return null;
  const current = value && list.includes(value) ? value : (models.data?.default ?? list[0]);
  return (
    <span className="model-select">
      <label className="pk-sr-only" htmlFor={id}>
        {t("chat.model")}
      </label>
      <select id={id} value={current} onChange={(event) => onChange(event.target.value)} disabled={disabled}>
        {list.map((model) => (
          <option key={model} value={model}>
            {model}
          </option>
        ))}
      </select>
    </span>
  );
}

/** The model of an existing conversation; the choice is stored with the conversation. */
export function ConversationModelSelect({ conversationId, disabled }: { conversationId: string; disabled?: boolean }) {
  const conversation = useConversation(conversationId);
  const queryClient = useQueryClient();

  const change = async (model: string) => {
    const updated = await api<ConversationSummary>(`/api/v1/conversations/${conversationId}`, {
      method: "PATCH",
      body: { model },
    });
    queryClient.setQueryData<Conversation>(keys.conversation(conversationId), (old) =>
      old ? { ...old, model: updated.model } : old,
    );
  };

  return (
    <ModelSelect value={conversation.data?.model ?? null} onChange={(model) => void change(model)} disabled={disabled} />
  );
}
