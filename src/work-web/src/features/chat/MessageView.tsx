import { IconAlertTriangle, IconCheck, IconChevronDown, IconCopy, IconRefresh } from "@tabler/icons-react";
import { useState } from "react";

import type { MessageStatus, ToolLine } from "../../api/types";
import { useI18n } from "../../i18n";
import { copyText } from "../../lib/clipboard";
import { ErrorText, storedFailure } from "../../lib/errors";
import { Markdown } from "./Markdown";
import { ToolLines } from "./ToolLines";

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
}

interface Props {
  message: ViewMessage;
  partnerName: string;
  isLast: boolean;
  busy: boolean;
  /** Personal setting: the reasoning starts expanded. */
  showReasoning?: boolean;
  onRegenerate?: () => void;
  /** The person's decision on a write waiting in this answer. */
  onDecide?: (actionId: string, decision: "confirm" | "decline") => void;
}

export function MessageView({
  message,
  partnerName,
  isLast,
  busy,
  showReasoning,
  onRegenerate,
  onDecide,
}: Props) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);

  if (message.role === "user") {
    return (
      <div className="msg me">
        <span className="sr-only">{t("chat.you")}:</span>
        <div className="bubble">{message.content}</div>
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
    <div className="msg" aria-busy={streaming}>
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
              <IconChevronDown size={14} aria-hidden />
              {t("chat.reasoning")}
            </summary>
            <div className="reasoning-text">{message.reasoning}</div>
          </details>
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
        <ToolLines tools={done} busy={busy} onDecide={onDecide} />
        {message.content ? <Markdown text={message.content} /> : null}
        {/* A write waiting for the person comes after the text that explains it. */}
        <ToolLines tools={waitingWrites} busy={busy} onDecide={onDecide} />
        {streaming && message.content ? <span className="caret" aria-hidden /> : null}
        {message.status === "stopped" ? <p className="note">{t("chat.stopped")}</p> : null}
        {message.status === "failed" ? (
          <p className="alert error" role="alert">
            <IconAlertTriangle size={16} aria-hidden />
            <span>
              {t("chat.failed")}{" "}
              <ErrorText failure={storedFailure(message.error, message.error_class, message.correlation_id)} />
            </span>
          </p>
        ) : null}
        {!streaming ? (
          <div className="acts">
            {message.content ? (
              <button
                type="button"
                className="icon-btn sm"
                aria-label={copied ? t("chat.copied") : t("chat.copy")}
                title={copied ? t("chat.copied") : t("chat.copy")}
                onClick={async () => {
                  if (await copyText(message.content)) {
                    setCopied(true);
                    setTimeout(() => setCopied(false), 1500);
                  }
                }}
              >
                {copied ? <IconCheck size={16} aria-hidden /> : <IconCopy size={16} aria-hidden />}
              </button>
            ) : null}
            {isLast && onRegenerate ? (
              <button
                type="button"
                className="icon-btn sm"
                aria-label={t("chat.regenerate")}
                title={t("chat.regenerate")}
                disabled={busy}
                onClick={onRegenerate}
              >
                <IconRefresh size={16} aria-hidden />
              </button>
            ) : null}
          </div>
        ) : null}
      </div>
    </div>
  );
}
