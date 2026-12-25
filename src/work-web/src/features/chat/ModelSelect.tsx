import { useQueryClient } from "@tanstack/react-query";
import { useId } from "react";

import { api } from "../../api/client";
import { keys, useConversation, useModelName, useModels } from "../../api/queries";
import type { Conversation, ConversationSummary } from "../../api/types";
import { useI18n } from "../../i18n";
import { routeTakes } from "../../lib/dataClasses";

interface Props {
  value: string | null;
  onChange: (model: string) => void;
  disabled?: boolean;
  /** The data class of the conversation; without it the class of what a person types. */
  dataClass?: string | null;
}

/**
 * Shown only where there is a choice: with one model the organisation decided for the person.
 * A model whose route is below the conversation's data class cannot be chosen (the gateway
 * would refuse it, PK-CLASS-001); the chosen one stays shown.
 */
export function ModelSelect({ value, onChange, disabled, dataClass }: Props) {
  const { t } = useI18n();
  const models = useModels();
  const nameOf = useModelName();
  const id = useId();
  const list = models.data?.models ?? [];
  if (list.length < 2) return null;
  const current = value && list.includes(value) ? value : (models.data?.default ?? list[0]);
  const routes = models.data?.route_classes ?? {};
  const held = dataClass ?? models.data?.text_class;
  return (
    <span className="model-select">
      <label className="pk-sr-only" htmlFor={id}>
        {t("chat.model")}
      </label>
      <select id={id} value={current} onChange={(event) => onChange(event.target.value)} disabled={disabled}>
        {list.map((model) => {
          const takes = routeTakes(routes[model], held);
          return (
            <option key={model} value={model} disabled={!takes && model !== current}>
              {takes ? nameOf(model) : t("chat.modelNotForClass", { model: nameOf(model) })}
            </option>
          );
        })}
      </select>
    </span>
  );
}

/** The model of an existing conversation; the choice is stored with the conversation. */
interface ConversationProps {
  conversationId: string;
  disabled?: boolean;
  /** With files attached to the message being written: the class the conversation gets. */
  dataClass?: string | null;
}

export function ConversationModelSelect({ conversationId, disabled, dataClass }: ConversationProps) {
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
    <ModelSelect
      value={conversation.data?.model ?? null}
      onChange={(model) => void change(model)}
      disabled={disabled}
      dataClass={dataClass ?? conversation.data?.data_class}
    />
  );
}
