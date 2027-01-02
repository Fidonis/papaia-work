import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import type { FileNote, Message, MessageStatus, Source, Thumb, ToolLine, ToolPick } from "../../api/types";
import { IconButton, Notice } from "../../frame/controls";
import { Icon } from "../../frame/Icon";
import { useI18n } from "../../i18n";
import { copyText } from "../../lib/clipboard";
import { ErrorText, storedFailure } from "../../lib/errors";
import { ReadAloud } from "../voice/ReadAloud";
import { AnswerRating } from "./AnswerRating";
import { FileNotes, MessageFiles } from "./FileList";
import { linkedTargets } from "./links";
import { CitationsProvider, Markdown } from "./Markdown";
import { answerSources, citationKey, SourceList } from "./Sources";
import { ToolLines } from "./ToolLines";
import { ToolNotes } from "./ToolNotes";

export interface ViewMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  reasoning: string | null;
  status: MessageStatus;
  /** Envelope code and class of a failed answer; the correlation id only while it is live. */
  error: string | null;
  error_class?: string | null;
  correlation_id?: string | null;
  model: string | null;
  tools?: ToolLine[];
  files?: Message["files"];
  file_notes?: FileNote[];
  tool_picks?: ToolPick[];
  rateable?: boolean;
  rating?: Thumb | null;
}

interface Props {
  message: ViewMessage;
  /** The place a search led to: marked, and able to take the focus. */
  found?: boolean;
  partnerName: string;
  isLast: boolean;
  busy: boolean;
  /** Personal setting: the reasoning starts expanded. */
  showReasoning?: boolean;
  onRegenerate?: () => void;
  /** Opens an own message for editing. */
  onEdit?: () => void;
  /** The editor of an own message, shown in place of its text. */
  editor?: ReactNode;
  /** The conversation, to link its files. */
  conversationId: string;
  /** The person's decision on a write waiting in this answer. */
  onDecide?: (actionId: string, decision: "confirm" | "decline") => void;
  /** The conversation's data class, named with a refusal by class. */
  dataClass?: string | null;
  /** What earlier answers searched, for an answer that cites it again. */
  earlierSources?: Source[];
  /** What the answer goes on with in later messages; null while it is not complete. */
  later?: string | null;
  /** The file search is on in the conversation. */
  searching?: boolean;
  /** Offers to keep a sent file among the person's own documents. */
  keepFiles?: boolean;
  /** Offers to read an answer aloud (the core's profile voice). */
  readAloud?: boolean;
}

const NO_SOURCES: Source[] = [];

export function MessageView({
  message,
  found = false,
  partnerName,
  isLast,
  busy,
  showReasoning,
  onRegenerate,
  onEdit,
  editor,
  conversationId,
  onDecide,
  dataClass,
  earlierSources = NO_SOURCES,
  later = "",
  searching,
  keepFiles = false,
  readAloud = false,
}: Props) {
  const { t } = useI18n();
  // The texts are read once each: the earlier sources are a new list with every step of a stream.
  const rests = earlierSources.length > 0 || Boolean(message.tools?.some((line) => line.sources?.length));
  const linked = useMemo(() => (rests ? linkedTargets(message.content) : []), [rests, message.content]);
  const linkedLater = useMemo(() => (rests && later ? linkedTargets(later) : []), [rests, later]);
  const { cited, searched } = useMemo(
    () => answerSources({ tools: message.tools, content: message.content }, earlierSources, linked, linkedLater),
    [message.tools, message.content, earlierSources, linked, linkedLater],
  );
  const citations = useMemo(
    () => new Map(cited.map((source, index) => [citationKey(source) ?? "", index + 1])),
    [cited],
  );
  const [copied, setCopied] = useState(false);
  const editing = Boolean(editor);
  const wasEditing = useRef(false);
  const ownActions = useRef<HTMLDivElement>(null);

  // A cancelled edit gives the focus back to the button that opened it.
  useEffect(() => {
    if (wasEditing.current && !editing) ownActions.current?.querySelector("button")?.focus();
    wasEditing.current = editing;
  }, [editing]);

  const place = { "data-message": message.id, tabIndex: found ? -1 : undefined };
  const said = found ? <span className="pk-sr-only">{t("chat.found")}: </span> : null;

  if (message.role === "user") {
    return (
      <div className={found ? "msg me found" : "msg me"} {...place}>
        {said}
        <span className="pk-sr-only">{t("chat.you")}:</span>
        {message.files?.length ? (
          <MessageFiles
            files={message.files}
            conversationId={conversationId}
            searching={searching}
            keep={keepFiles}
          />
        ) : null}
        {editor ?? (
          <>
            <div className="bubble">{message.content}</div>
            {onEdit ? (
              <div className="pk-cluster acts" ref={ownActions}>
                <IconButton label={t("chat.edit")} icon="pencil" title={t("chat.edit")} disabled={busy} onClick={onEdit} />
              </div>
            ) : null}
          </>
        )}
      </div>
    );
  }

  const streaming = message.status === "streaming";
  const tools = message.tools ?? [];
  const isWaiting = (line: ToolLine) => line.status === "pending" && Boolean(line.action_id);
  const done = tools.filter((line) => !isWaiting(line));
  const waitingWrites = tools.filter(isWaiting);
  const waiting = streaming && !message.content && !tools.some((line) => line.status === "running");
  return (
    <div className={found ? "msg found" : "msg"} aria-busy={streaming} {...place}>
      {said}
      <span className="avatar partner" aria-hidden>
        {partnerName.charAt(0).toLowerCase()}
      </span>
      <div className="msg-body">
        <div className="who">
          {partnerName}
          {message.model ? <span className="model-tag">{message.model}</span> : null}
        </div>
        {message.reasoning ? (
          <details className="reasoning" open={waiting || showReasoning}>
            <summary>
              <Icon name="chevron-down" size="sm" />
              {t("chat.reasoning")}
            </summary>
            <div className="reasoning-text">{message.reasoning}</div>
          </details>
        ) : null}
        {message.file_notes?.length ? <FileNotes notes={message.file_notes} /> : null}
        {message.tool_picks?.some((pick) => pick.reason) ? <ToolNotes picks={message.tool_picks} /> : null}
        {message.tool_picks?.some((pick) => !pick.reason) ? (
          <p className="note">
            {t("chat.picked", {
              servers: message.tool_picks
                .filter((pick) => !pick.reason)
                .map((pick) => (pick.sign_in ? t("chat.picked.signIn", { server: pick.title }) : pick.title))
                .join(", "),
            })}
          </p>
        ) : null}
        {waiting && !message.reasoning ? (
          <p className="thinking">
            <span className="dots" aria-hidden>
              <i />
              <i />
              <i />
            </span>
            {t("chat.thinking", { partner: partnerName })}
          </p>
        ) : null}
        <ToolLines tools={done} conversationId={conversationId} busy={busy} onDecide={onDecide} />
        {message.content ? (
          <CitationsProvider value={citations}>
            <Markdown text={message.content} />
          </CitationsProvider>
        ) : null}
        <SourceList sources={cited} cited />
        {/* What the answer cites is only known at its end, also one that waits for a decision. */}
        {streaming || later === null ? null : <SourceList sources={searched} cited={false} />}
        {/* A write waiting for the person comes after the text that explains it. */}
        <ToolLines tools={waitingWrites} conversationId={conversationId} busy={busy} onDecide={onDecide} />
        {streaming && message.content ? <span className="caret" aria-hidden /> : null}
        {message.status === "stopped" ? <p className="note">{t("chat.stopped")}</p> : null}
        {message.status === "failed" ? (
          <Notice tone="error">
            {t("chat.failed")}{" "}
            <ErrorText failure={storedFailure(message.error, message.error_class, message.correlation_id, dataClass)} />
          </Notice>
        ) : null}
        {!streaming ? (
          <div className="pk-cluster acts">
            {message.content ? (
              <IconButton
                label={copied ? t("chat.copied") : t("chat.copy")}
                icon={copied ? "check" : "copy"}
                title={copied ? t("chat.copied") : t("chat.copy")}
                onClick={async () => {
                  if (await copyText(message.content)) {
                    setCopied(true);
                    setTimeout(() => setCopied(false), 1500);
                  }
                }}
              />
            ) : null}
            {readAloud && message.content && message.id !== "live" ? (
              <ReadAloud conversationId={conversationId} messageId={message.id} />
            ) : null}
            {isLast && onRegenerate ? (
              <IconButton
                label={t("chat.regenerate")}
                icon="refresh-cw"
                title={t("chat.regenerate")}
                disabled={busy}
                onClick={onRegenerate}
              />
            ) : null}
            {message.rateable ? (
              <AnswerRating conversationId={conversationId} messageId={message.id} rating={message.rating ?? null} />
            ) : null}
          </div>
        ) : null}
      </div>
    </div>
  );
}
