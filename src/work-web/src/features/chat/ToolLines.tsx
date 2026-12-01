// Tool calls in an answer (concept W1 §10.1, W2 §10.3): one collapsible line per call, a
// confirmation card while a write waits for the person (W1 §7.4), and a card when a server
// needs the person to sign in at its provider (W2 §10.4).

import { useQueryClient } from "@tanstack/react-query";
import {
  IconAlertTriangle,
  IconCheck,
  IconChevronDown,
  IconCircleX,
  IconLoader2,
  IconPlug,
  IconShieldCheck,
} from "@tabler/icons-react";
import { useState } from "react";

import { keys } from "../../api/queries";
import type { ToolLine } from "../../api/types";
import { useI18n, type MessageKey } from "../../i18n";
import { ErrorText, failureParts, storedFailure } from "../../lib/errors";
import { connectServer } from "../tools/connect";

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
  if (status === "running") return <IconLoader2 size={14} className="spin" aria-hidden />;
  if (status === "failed") return <IconAlertTriangle size={14} aria-hidden />;
  if (status === "declined" || status === "expired" || status === "stopped") {
    return <IconCircleX size={14} aria-hidden />;
  }
  return <IconCheck size={14} aria-hidden />;
}

function Arguments({ values }: { values: Record<string, unknown> }) {
  const entries = Object.entries(values);
  if (!entries.length) return null;
  return (
    <dl className="tool-args">
      {entries.map(([key, value]) => (
        <div key={key}>
          <dt>{key}</dt>
          <dd>{typeof value === "string" ? value : JSON.stringify(value)}</dd>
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
        <IconShieldCheck size={16} aria-hidden />
        {t("toolLine.confirmTitle")}
      </h3>
      <p>{t("toolLine.confirmText", { server: line.server, tool: line.title })}</p>
      <p className="tool-meta">
        <span className="tag subtle">{line.data_class}</span>
        {line.external ? <span className="tag warn">{t("tools.external")}</span> : null}
      </p>
      {line.external ? <p className="muted">{t("toolLine.externalNote")}</p> : null}
      <Arguments values={line.arguments} />
      <div className="row-end">
        <button
          type="button"
          className="btn"
          disabled={busy || !line.action_id}
          onClick={() => line.action_id && onDecide(line.action_id, "decline")}
        >
          {t("toolLine.decline")}
        </button>
        <button
          type="button"
          className="btn primary"
          disabled={busy || !line.action_id}
          onClick={() => line.action_id && onDecide(line.action_id, "confirm")}
        >
          {t("toolLine.confirm")}
        </button>
      </div>
    </div>
  );
}

export function ToolLines({
  tools,
  busy,
  onDecide,
}: {
  tools: ToolLine[];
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
                  {t("toolLine.label")}: {line.server} · {line.title}
                </span>
                <span className="tag subtle">{line.data_class}</span>
                {line.external ? <span className="tag warn">{t("tools.external")}</span> : null}
                <span className="tool-status">{t(STATUS_KEYS[line.status])}</span>
                {failed ? <span className="tool-error-short">{failureParts(failed, locale, t)[0]}</span> : null}
                <IconChevronDown size={14} aria-hidden />
              </summary>
              {failed ? (
                <p className="muted">
                  <ErrorText failure={failed} />
                </p>
              ) : null}
              <Arguments values={line.arguments} />
            </details>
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
}: {
  serverId: string;
  server: string;
  onDismiss: () => void;
}) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const [state, setState] = useState<"idle" | "connected" | "failed">("idle");
  const connect = async () => {
    try {
      const { result } = await connectServer(serverId);
      await queryClient.invalidateQueries({ queryKey: keys.mcpServers });
      if (result === "connected") setState("connected");
      else if (result !== "closed") setState("failed");
    } catch {
      setState("failed");
    }
  };
  return (
    <div className="alert info tool-connect" role="status">
      <IconPlug size={16} aria-hidden />
      <span>
        {state === "connected"
          ? t("toolLine.connected", { server })
          : state === "failed"
            ? t("tools.connectFailed")
            : t("toolLine.signIn", { server })}
      </span>
      {state !== "connected" ? (
        <button type="button" className="btn xs primary" onClick={() => void connect()}>
          {t("tools.connect")}
        </button>
      ) : null}
      <button type="button" className="btn ghost xs" onClick={onDismiss}>
        {state === "connected" ? t("nav.close") : t("toolLine.without")}
      </button>
    </div>
  );
}
