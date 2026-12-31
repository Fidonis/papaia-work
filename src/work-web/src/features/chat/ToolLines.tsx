// Tool calls in an answer (concept W1 §10.1, W2 §10.3): one collapsible line per call, a
// confirmation card while a write waits for the person (W1 §7.4), and a card when a server
// needs the person to sign in at its provider (W2 §10.4).

import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { keys } from "../../api/queries";
import type { ToolLine } from "../../api/types";
import { Badge, Button, Notice } from "../../frame/controls";
import { Icon } from "../../frame/Icon";
import { useI18n, type MessageKey } from "../../i18n";
import { CLASS_EXCEEDED, ErrorText, failureParts, storedFailure } from "../../lib/errors";
import { CALCULATION_ID, serverTitle, toolTitle } from "../tools/builtin";
import { connectServer } from "../tools/connect";
import { RunOutput, SandboxResult } from "./SandboxResult";

const STATUS_KEYS: Record<ToolLine["status"], MessageKey> = {
  running: "toolLine.running",
  done: "toolLine.done",
  failed: "toolLine.failed",
  stopped: "toolLine.stopped",
  pending: "toolLine.pending",
  confirmed: "toolLine.confirmed",
  declined: "toolLine.declined",
  expired: "toolLine.expired",
};

function StatusIcon({ status }: { status: ToolLine["status"] }) {
  if (status === "running") return <Icon name="loader" size="sm" spin />;
  if (status === "failed") return <Icon name="warning" size="sm" />;
  if (status === "declined" || status === "expired" || status === "stopped") {
    return <Icon name="circle-x" size="sm" />;
  }
  return <Icon name="check" size="sm" />;
}

/** The fields of an object stand on their own lines, one level deep: "input" of a workflow
 * start is what the person has to read before confirming. A label names one field only: where a
 * name holds a colon and could read like a field of an object, nothing is split. */
function argumentRows(values: Record<string, unknown>): [string, unknown][] {
  const entries = Object.entries(values);
  if (entries.some(([key]) => key.includes(":"))) return entries;
  return entries.flatMap(([key, value]): [string, unknown][] => {
    if (typeof value !== "object" || value === null || Array.isArray(value)) return [[key, value]];
    const inner = Object.entries(value);
    if (!inner.length || inner.some(([name]) => name.includes(":"))) return [[key, value]];
    return inner.map(([name, one]) => [`${key}: ${name}`, one]);
  });
}

function Arguments({ values }: { values: Record<string, unknown> }) {
  const entries = argumentRows(values);
  if (!entries.length) return null;
  return (
    <dl className="tool-args">
      {entries.map(([key, value]) => (
        <div key={key} className={key === "code" ? "code" : undefined}>
          <dt>{key}</dt>
          {/* Code keeps its lines, and takes the whole width below its name. */}
          {key === "code" && typeof value === "string" ? (
            <dd>
              <pre tabIndex={0}>{value}</pre>
            </dd>
          ) : (
            <dd>{typeof value === "string" ? value : JSON.stringify(value)}</dd>
          )}
        </div>
      ))}
    </dl>
  );
}

export function ConfirmCard({
  line,
  busy,
  onDecide,
}: {
  line: ToolLine;
  busy: boolean;
  onDecide: (actionId: string, decision: "confirm" | "decline") => void;
}) {
  const { t } = useI18n();
  const id = `confirm-${line.id}`;
  return (
    <div className="tool-confirm" role="group" aria-labelledby={id}>
      <h3 id={id}>
        <Icon name="shield-check" size="sm" />
        {t("toolLine.confirmTitle")}
      </h3>
      <p>{t("toolLine.confirmText", { server: line.server, tool: line.title })}</p>
      <p className="tool-meta">
        <Badge>{line.data_class}</Badge>
        {line.external ? <Badge tone="warning">{t("tools.external")}</Badge> : null}
      </p>
      {line.external ? <p className="muted">{t("toolLine.externalNote")}</p> : null}
      <Arguments values={line.arguments} />
      <div className="pk-form-actions">
        <Button
          variant="primary"
          disabled={busy || !line.action_id}
          onClick={() => line.action_id && onDecide(line.action_id, "confirm")}
        >
          {t("toolLine.confirm")}
        </Button>
        <Button
          disabled={busy || !line.action_id}
          onClick={() => line.action_id && onDecide(line.action_id, "decline")}
        >
          {t("toolLine.decline")}
        </Button>
      </div>
    </div>
  );
}

export function ToolLines({
  tools,
  conversationId,
  busy,
  onDecide,
}: {
  tools: ToolLine[];
  conversationId: string;
  busy: boolean;
  onDecide?: (actionId: string, decision: "confirm" | "decline") => void;
}) {
  const { t, locale } = useI18n();
  if (!tools.length) return null;
  // A failed call shows what happened while the line is collapsed, the whole message when open.
  const failure = (line: ToolLine) =>
    line.error ? storedFailure(line.error, line.error_class, line.correlation_id) : null;
  return (
    <ul className="tool-lines">
      {tools.map((line) => {
        const failed = failure(line);
        // The server served nothing: the data is above the class of the model's route. The
        // kit's text speaks of a destination; here the person chooses the model.
        const refused = line.error === CLASS_EXCEEDED;
        const reference = failed?.correlationId ? failureParts(failed, locale, t).slice(-1) : [];
        // What was searched for, visible without opening the line: the terms of a web search left
        // the installation.
        const query = line.sources ? line.arguments.query : null;
        return line.status === "pending" && line.action_id && onDecide ? (
          <li key={line.id}>
            <ConfirmCard line={line} busy={busy} onDecide={onDecide} />
          </li>
        ) : (
          <li key={line.id}>
            <details className={`tool-line ${line.status}`}>
              <summary>
                <StatusIcon status={line.status} />
                <span className="ellipsis">
                  {t("toolLine.label")}: {serverTitle({ id: line.server_id, title: line.server }, t)} ·{" "}
                  {toolTitle(line.server_id, { name: line.tool, title: line.title }, t)}
                </span>
                {/* A calculation brings no data into the conversation, so it has no class to show. */}
                {line.server_id === CALCULATION_ID ? null : <Badge>{line.data_class}</Badge>}
                {line.external ? <Badge tone="warning">{t("tools.external")}</Badge> : null}
                <span className="tool-status">{t(STATUS_KEYS[line.status])}</span>
                {typeof query === "string" ? <span className="tool-query">{t("toolLine.searched", { query })}</span> : null}
                {failed ? <span className="tool-error-short">{refused ? t("toolLine.classExceeded") : failureParts(failed, locale, t)[0]}</span> : null}
                <Icon name="chevron-down" size="sm" />
              </summary>
              {failed ? (
                <p className="muted">
                  {refused ? (
                    [t("toolLine.classExceeded"), t("toolLine.classExceededTodo"), ...reference].join(" ")
                  ) : (
                    <ErrorText failure={failed} />
                  )}
                </p>
              ) : null}
              <Arguments values={line.arguments} />
              {line.sandbox?.run ? <RunOutput run={line.sandbox.run} /> : null}
              {line.calculation ? (
                <>
                  <p className="tool-result">{t("toolLine.result")}</p>
                  <Arguments values={line.calculation} />
                </>
              ) : null}
            </details>
            {line.sandbox ? <SandboxResult view={line.sandbox} conversationId={conversationId} /> : null}
          </li>
        );
      })}
    </ul>
  );
}

export function ConnectionCard({
  serverId,
  server,
  onDismiss,
  onConnected,
}: {
  serverId: string;
  server: string;
  onDismiss: () => void;
  /** Goes on after the sign-in: the card asked before anything ran at the server. */
  onConnected?: () => void;
}) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const [state, setState] = useState<"idle" | "connected" | "failed">("idle");
  const connect = async () => {
    try {
      const { result } = await connectServer(serverId);
      await queryClient.invalidateQueries({ queryKey: keys.mcpServers });
      if (result === "connected") {
        setState("connected");
        onConnected?.();
      } else if (result !== "closed") setState("failed");
    } catch {
      setState("failed");
    }
  };
  return (
    <Notice
      tone="info"
      className="tool-connect"
      action={
        <>
          {state !== "connected" ? (
            <Button variant="primary" size="sm" onClick={() => void connect()}>
              {t("tools.connect")}
            </Button>
          ) : null}
          <Button variant="ghost" size="sm" onClick={onDismiss}>
            {state === "connected" ? t("nav.close") : t("toolLine.without")}
          </Button>
        </>
      }
    >
      {state === "connected"
        ? t("toolLine.connected", { server })
        : state === "failed"
          ? t("tools.connectFailed")
          : t(onConnected ? "toolLine.askSignIn" : "toolLine.signIn", { server })}
    </Notice>
  );
}
