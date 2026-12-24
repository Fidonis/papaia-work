import { classes } from "@papaia/kit";
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { useConversation, useMe, useSettings } from "../../api/queries";
import { Button, IconButton, Notice } from "../../frame/controls";
import { useI18n } from "../../i18n";
import { Composer } from "./Composer";
import { editLosses, needsNotice, type EditLosses } from "./editLosses";
import { EditDialog, EditMessage } from "./EditMessage";
import { ToolChips, ToolsMenu, useConversationTools } from "../tools/ToolsMenu";
import { ErrorText, NETWORK } from "../../lib/errors";
import { MessageView, type ViewMessage } from "./MessageView";
import { ConversationModelSelect } from "./ModelSelect";
import { sourcesBefore } from "./Sources";
import { ConnectionCard } from "./ToolLines";
import { useLiveTurn, useTurns, type LiveTurn } from "./turns";

export function merge(stored: ViewMessage[], live: LiveTurn | undefined): ViewMessage[] {
  if (!live) return stored;
  let list = stored;
  if (live.editOf) {
    // A refused edit removed nothing.
    if (!live.stored && live.status === "failed") return stored;
    const at = list.findIndex((m) => m.id === live.editOf);
    if (at >= 0) list = list.slice(0, at);
  }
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
  /** Inside the kit's side panel: the messages are its body, the composer its foot. */
  panel?: boolean;
  /** Shown above the messages, e.g. what the partner sees beside the conversation. */
  note?: ReactNode;
  /** The message a search led to: scrolled to and focused instead of the newest text. */
  found?: string;
}

/** Messages and composer of one conversation: the chat module, also used beside other views. */
export function ConversationView({
  conversationId,
  empty,
  suggestions,
  compact,
  extra,
  tools,
  panel,
  note,
  found,
}: Props) {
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
  const earlierSources = useMemo(() => sourcesBefore(messages), [messages]);
  const lastAssistant = [...messages].reverse().find((m) => m.role === "assistant");

  // Keep the newest text in view while it streams, unless the person scrolled up.
  useLayoutEffect(() => {
    const el = scroller.current;
    if (el && pinned.current) el.scrollTop = el.scrollHeight;
  }, [messages]);

  useEffect(() => {
    pinned.current = true;
  }, [conversationId]);

  // Once the message is there; one that was removed since leaves the conversation at its end.
  const present = Boolean(found && conversation.data?.messages.some((m) => m.id === found));
  useEffect(() => {
    if (!present) return;
    const all = scroller.current?.querySelectorAll<HTMLElement>("[data-message]") ?? [];
    const element = Array.from(all).find((el) => el.dataset.message === found);
    if (!element) return;
    pinned.current = false;
    element.scrollIntoView?.({ block: "center" });
    element.focus({ preventScroll: true });
  }, [present, found, conversationId]);

  const send = (text: string) => {
    pinned.current = true;
    void turns.start({ conversationId, content: text, model: conversation.data?.model, locale, extra });
  };
  const regenerate = () => {
    pinned.current = true;
    void turns.start({ conversationId, model: conversation.data?.model, locale, extra });
  };
  // The own message being edited, and the question before it is sent; both belong to the
  // conversation they were opened in.
  const [editing, setEditing] = useState<{ conversation: string; id: string; draft: string } | null>(null);
  const [asking, setAsking] = useState<{
    conversation: string;
    id: string;
    text: string;
    lastMessageId: string;
    losses: EditLosses;
  } | null>(null);
  const editor = editing?.conversation === conversationId ? editing : null;
  const question = asking?.conversation === conversationId ? asking : null;
  const composer = useRef<HTMLDivElement>(null);
  const toComposer = useRef(false);
  // Once the edit is sent its editor is gone: the focus goes on to the composer.
  useEffect(() => {
    if (!toComposer.current) return;
    toComposer.current = false;
    composer.current?.querySelector("textarea")?.focus();
  });
  const sendEdit = (messageId: string, text: string, lastMessageId: string) => {
    pinned.current = true;
    toComposer.current = true;
    setEditing(null);
    setAsking(null);
    void turns.start({
      conversationId,
      content: text,
      model: conversation.data?.model,
      locale,
      extra,
      edit: { messageId, lastMessageId },
    });
  };
  const askOrSendEdit = (messageId: string, text: string) => {
    const stored = conversation.data?.messages ?? [];
    // What the person sees now; work-bff refuses the edit if the conversation changed since.
    const lastMessageId = stored.at(-1)?.id ?? messageId;
    const losses = editLosses(stored, messageId);
    if (needsNotice(losses)) {
      setAsking({ conversation: conversationId, id: messageId, text, lastMessageId, losses });
    } else {
      sendEdit(messageId, text, lastMessageId);
    }
  };
  // Only a stored message can be edited, not the one still on its way.
  const own = new Set((conversation.data?.messages ?? []).filter((m) => m.role === "user").map((m) => m.id));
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
        className={panel ? classes.sidePanelBody : "messages"}
        ref={scroller}
        onScroll={(event) => {
          const el = event.currentTarget;
          pinned.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
        }}
      >
        <div className={compact ? "messages-inner compact" : "messages-inner"}>
          {note}
          {isEmpty && (empty || suggestions?.length) ? (
            <div className="conv-empty">
              {empty}
              {suggestions?.length ? (
                <div className="pk-cluster">
                  {suggestions.map((text) => (
                    <Button key={text} size="sm" onClick={() => setPreset({ text, nonce: Date.now() })}>
                      {text}
                    </Button>
                  ))}
                </div>
              ) : null}
            </div>
          ) : null}
          {messages.map((message, index) => (
            <MessageView
              key={message.id}
              earlierSources={earlierSources[index]}
              message={message}
              found={message.id === found}
              partnerName={partner}
              isLast={message === lastAssistant}
              busy={busy}
              showReasoning={settings.show_reasoning}
              onRegenerate={message === lastAssistant ? regenerate : undefined}
              onEdit={
                own.has(message.id)
                  ? () => setEditing({ conversation: conversationId, id: message.id, draft: message.content })
                  : undefined
              }
              editor={
                editor?.id === message.id ? (
                  <EditMessage
                    initial={editor.draft}
                    busy={busy}
                    sendOnEnter={settings.send_on_enter}
                    onSend={(text) => askOrSendEdit(message.id, text)}
                    onCancel={() => setEditing(null)}
                  />
                ) : undefined
              }
              onDecide={decide}
              dataClass={conversation.data?.data_class}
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
            <Notice
              tone="error"
              action={
                <>
                  {unstoredFailure.editOf ? (
                    // Back to the editor with the text, never a new message.
                    own.has(unstoredFailure.editOf) ? (
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => {
                          setEditing({
                            conversation: conversationId,
                            id: unstoredFailure.editOf ?? "",
                            draft: unstoredFailure.content ?? "",
                          });
                          turns.dismiss(conversationId);
                        }}
                      >
                        {t("app.retry")}
                      </Button>
                    ) : null
                  ) : unstoredFailure.content ? (
                    <Button variant="ghost" size="sm" onClick={() => send(unstoredFailure.content ?? "")}>
                      {t("app.retry")}
                    </Button>
                  ) : null}
                  <IconButton label={t("nav.close")} icon="close" onClick={() => turns.dismiss(conversationId)} />
                </>
              }
            >
              <ErrorText
                failure={
                  unstoredFailure.error
                    ? { ...unstoredFailure.error, dataClass: unstoredFailure.error.dataClass ?? conversation.data?.data_class }
                    : { code: NETWORK }
                }
              />
            </Notice>
          ) : null}
        </div>
      </div>
      {question ? (
        <EditDialog
          losses={question.losses}
          busy={busy}
          onCancel={() => setAsking(null)}
          onConfirm={() => sendEdit(question.id, question.text, question.lastMessageId)}
        />
      ) : null}
      <div className={panel ? classes.sidePanelFoot : "composer-wrap"} ref={composer}>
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
              <ToolsMenu
                selection={toolSelection}
                model={conversation.data?.model ?? null}
                dataClass={conversation.data?.data_class}
              />
            ) : undefined
          }
          above={
            toolsOn ? (
              <ToolChips selection={toolSelection} dataClass={conversation.data?.data_class} />
            ) : undefined
          }
          partner={<ConversationModelSelect conversationId={conversationId} disabled={busy} />}
        />
        <p className="disclaimer">{t("chat.disclaimer", { partner })}</p>
      </div>
    </>
  );
}
