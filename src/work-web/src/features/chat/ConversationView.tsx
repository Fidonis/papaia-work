import { IconAlertTriangle, IconX } from "@tabler/icons-react";
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { useConversation, useMe, useSettings } from "../../api/queries";
import { useI18n } from "../../i18n";
import { Composer } from "./Composer";
import { ToolChips, ToolsMenu, useConversationTools } from "../tools/ToolsMenu";
import { ErrorText, NETWORK } from "../../lib/errors";
import { MessageView, type ViewMessage } from "./MessageView";
import { ConversationModelSelect } from "./ModelSelect";
import { ConnectionCard } from "./ToolLines";
import { useLiveTurn, useTurns, type LiveTurn } from "./turns";

export function merge(stored: ViewMessage[], live: LiveTurn | undefined): ViewMessage[] {
  if (!live) return stored;
  let list = stored;
  if (live.regenerate) {
    while (list.length && list[list.length - 1]?.role === "assistant") list = list.slice(0, -1);
  }
  const user = live.userMessage;
  if (user && !list.some((m) => m.id === user.id)) list = [...list, user];
  if (live.stored || live.status === "streaming") {
    list = [
      ...list.filter((m) => m.id !== live.assistantId),
      {
        id: live.assistantId ?? "live",
        role: "assistant",
        content: live.text,
        reasoning: live.reasoning || null,
        status: live.status === "complete" ? "complete" : live.status,
        error: live.error?.code ?? null,
        error_class: live.error?.errorClass ?? null,
        correlation_id: live.error?.correlationId ?? null,
        model: live.model,
        tools: live.tools,
      },
    ];
  }
  return list;
}

interface Props {
  conversationId: string;
  /** Shown above the composer while the conversation has no messages. */
  empty?: ReactNode;
  /** Questions offered while the conversation has no messages. */
  suggestions?: string[];
  compact?: boolean;
  /** Sent with every question, e.g. the open folder and mail beside the conversation. */
  extra?: Record<string, unknown>;
  /** Offers the tools menu: servers switched on per conversation (concept W2 §10). */
  tools?: boolean;
}

/** Messages and composer of one conversation: the chat module, also used beside other views. */
export function ConversationView({ conversationId, empty, suggestions, compact, extra, tools }: Props) {
  const { t, locale } = useI18n();
  const me = useMe();
  const settings = useSettings();
  const conversation = useConversation(conversationId);
  const live = useLiveTurn(conversationId);
  const turns = useTurns();
  const scroller = useRef<HTMLDivElement>(null);
  const pinned = useRef(true);
  const [preset, setPreset] = useState<{ text: string; nonce: number }>();

  const partner = me.data?.partner_name ?? "papaia";
  const busy = live?.status === "streaming";
  const messages = useMemo(
    () => merge(conversation.data?.messages ?? [], live),
    [conversation.data, live],
  );
  const lastAssistant = [...messages].reverse().find((m) => m.role === "assistant");

  // Keep the newest text in view while it streams, unless the person scrolled up.
  useLayoutEffect(() => {
    const el = scroller.current;
    if (el && pinned.current) el.scrollTop = el.scrollHeight;
  }, [messages]);

  useEffect(() => {
    pinned.current = true;
  }, [conversationId]);

  const send = (text: string) => {
    pinned.current = true;
    void turns.start({ conversationId, content: text, model: conversation.data?.model, locale, extra });
  };
  const regenerate = () => {
    pinned.current = true;
    void turns.start({ conversationId, model: conversation.data?.model, locale, extra });
  };
  const decide = (actionId: string, decision: "confirm" | "decline") => {
    pinned.current = true;
    void turns.decide({ conversationId, actionId, decision, locale });
  };
  const [dismissed, setDismissed] = useState<string | null>(null);
  const connection =
    live?.connection && live.connection.serverId !== dismissed ? live.connection : undefined;
  const toolsOn = Boolean(tools && me.data?.mcp);
  const toolSelection = useConversationTools(conversationId, toolsOn);

  // A note for a step that failed before the server stored anything (e.g. no model reachable).
  const unstoredFailure = live && !live.stored && live.status === "failed" ? live : undefined;
  const isEmpty = conversation.isSuccess && messages.length === 0 && !unstoredFailure;

  return (
    <>
      <div
        className="messages"
        ref={scroller}
        onScroll={(event) => {
          const el = event.currentTarget;
          pinned.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
        }}
      >
        <div className={compact ? "messages-inner compact" : "messages-inner"}>
          {isEmpty && (empty || suggestions?.length) ? (
            <div className="conv-empty">
              {empty}
              {suggestions?.length ? (
                <div className="chips">
                  {suggestions.map((text) => (
                    <button
                      key={text}
                      type="button"
                      className="chip"
                      onClick={() => setPreset({ text, nonce: Date.now() })}
                    >
                      {text}
                    </button>
                  ))}
                </div>
              ) : null}
            </div>
          ) : null}
          {messages.map((message) => (
            <MessageView
              key={message.id}
              message={message}
              partnerName={partner}
              isLast={message === lastAssistant}
              busy={busy}
              showReasoning={settings.show_reasoning}
              onRegenerate={message === lastAssistant ? regenerate : undefined}
              onDecide={decide}
            />
          ))}
          {connection ? (
            <ConnectionCard
              serverId={connection.serverId}
              server={connection.server}
              onDismiss={() => setDismissed(connection.serverId)}
            />
          ) : null}
          {unstoredFailure ? (
            <div className="alert error" role="alert">
              <IconAlertTriangle size={16} aria-hidden />
              <ErrorText failure={unstoredFailure.error ?? { code: NETWORK }} />
              {unstoredFailure.content ? (
                <button
                  type="button"
                  className="btn ghost xs"
                  onClick={() => send(unstoredFailure.content ?? "")}
                >
                  {t("app.retry")}
                </button>
              ) : null}
              <button
                type="button"
                className="icon-btn sm"
                aria-label={t("nav.close")}
                onClick={() => turns.dismiss(conversationId)}
              >
                <IconX size={14} aria-hidden />
              </button>
            </div>
          ) : null}
        </div>
      </div>
      <div className="composer-wrap">
        <Composer
          key={conversationId}
          partnerName={partner}
          busy={busy}
          onSend={send}
          onStop={() => turns.stop(conversationId)}
          sendOnEnter={settings.send_on_enter}
          preset={preset}
          autoFocus
          toolbar={
            toolsOn ? (
              <ToolsMenu selection={toolSelection} model={conversation.data?.model ?? null} />
            ) : undefined
          }
          above={toolsOn ? <ToolChips selection={toolSelection} /> : undefined}
          partner={<ConversationModelSelect conversationId={conversationId} disabled={busy} />}
        />
        <p className="disclaimer">{t("chat.disclaimer", { partner })}</p>
      </div>
    </>
  );
}
