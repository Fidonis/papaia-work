// The kit's states (patterns 6, 7 and 8 and the five states of contract/messages/states.*.yaml)
// in its markup and with its fixed texts: loading in three stages, the empty state, the error
// message with its reference, and the state pages and lines "nicht eingerichtet", "nicht
// erreichbar", "Kein Zugang", "Nicht gefunden oder nicht erlaubt" and "Sitzung abgelaufen".

import { useEffect, useState, type ReactNode } from "react";

import { useI18n } from "../i18n";
import { copyText } from "../lib/clipboard";
import { failureText, type Failure } from "../lib/errors";
import { Notice } from "./controls";
import { Icon, type SymbolName } from "./Icon";

/** Pattern 7's timing (`patterns.yaml`, `timing`): appear, second stage, abort. */
export const LOADING_MS = { appear: 300, slow: 10_000, abort: 30_000 } as const;

/** Milliseconds since the component mounted, in the steps of pattern 7. */
function useStage(delay: number): "hidden" | "loading" | "slow" | "failed" {
  const [stage, setStage] = useState<"hidden" | "loading" | "slow" | "failed">(delay > 0 ? "hidden" : "loading");
  useEffect(() => {
    const timers = [
      delay > 0 ? window.setTimeout(() => setStage("loading"), delay) : 0,
      window.setTimeout(() => setStage("slow"), LOADING_MS.slow),
      window.setTimeout(() => setStage("failed"), LOADING_MS.abort),
    ];
    return () => timers.forEach((timer) => window.clearTimeout(timer));
  }, [delay]);
  return stage;
}

/**
 * Pattern 7: nothing for 0.3 s, then the turning symbol and "Wird geladen …", after 10 s also
 * "Das dauert länger als üblich.", after 30 s the error message of a failed load with "Erneut
 * versuchen" (`onRetry`; without, the line stays at the second stage). `delay={0}` where the
 * page showed the loading state already (work-bff writes it into the mount point).
 */
export function Loading({
  delay = LOADING_MS.appear,
  onRetry,
  still = false,
  specimen,
}: {
  delay?: number;
  onRetry?: () => void;
  /** The first stage only, at once (the specimen page with its hook `specimen`). */
  still?: boolean;
  specimen?: string;
}) {
  const { t } = useI18n();
  const running = useStage(delay);
  const stage = still ? "loading" : running;
  if (stage === "hidden") return null;
  if (stage === "failed" && onRetry) return <LoadFailed onRetry={onRetry} />;
  return (
    <div className="pk-loading" data-pk-state="loading" aria-busy="true" data-pk-specimen={specimen}>
      <Icon name="loader" spin />
      <p>{t("app.loading")}</p>
      {stage === "loading" ? null : <p>{t("state.loadingSlow")}</p>}
    </div>
  );
}

/** Pattern 7's skeleton for lists and cards: blocks, the text only for screen readers. */
export function Skeleton({ lines = 2, card = false }: { lines?: number; card?: boolean }) {
  const { t } = useI18n();
  return (
    <div data-pk-state="loading" aria-busy="true">
      <span className="pk-sr-only">{t("app.loading")}</span>
      {Array.from({ length: lines }, (_, index) => (
        <span key={index} className="pk-skeleton" aria-hidden="true" />
      ))}
      {card ? <span className="pk-skeleton" data-pk-shape="card" aria-hidden="true" /> : null}
    </div>
  );
}

/** A load that was aborted or failed without a code: pattern 8 with "Erneut versuchen". */
export function LoadFailed({ onRetry, correlationId }: { onRetry: () => void; correlationId?: string | null }) {
  const { t } = useI18n();
  return (
    <ErrorBlock
      what={t("state.loadingFailed")}
      consequence={t("state.notChanged")}
      todo={
        <button type="button" className="pk-btn" data-pk-variant="secondary" onClick={onRetry}>
          {t("app.retry")}
        </button>
      }
      correlationId={correlationId}
    />
  );
}

/**
 * Pattern 6: a symbol (`inbox` by default), one sentence what appears here, at most one action
 * as a secondary button. `compact` inside cards and widgets.
 */
export function EmptyState({
  icon = "inbox",
  compact = false,
  action,
  specimen,
  children,
}: {
  icon?: SymbolName;
  compact?: boolean;
  action?: ReactNode;
  /** The kit's hook on the specimen page. */
  specimen?: string;
  children: ReactNode;
}) {
  return (
    <div className="pk-empty" data-pk-state="empty" data-pk-compact={compact ? "" : undefined} data-pk-specimen={specimen}>
      <Icon name={icon} size="lg" />
      <p>{children}</p>
      {action}
    </div>
  );
}

/** Part 3 of pattern 8: "Kennung: <code>…</code>", with the small copy button where wanted. */
export function ReferenceLine({ correlationId, copy = true }: { correlationId: string; copy?: boolean }) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);
  return (
    <p data-pk-part="id">
      {t("error.reference")}: <code>{correlationId}</code>
      {copy ? (
        <>
          {" "}
          <button
            type="button"
            className="pk-btn"
            data-pk-variant="ghost"
            data-pk-size="sm"
            aria-pressed={copied ? "true" : undefined}
            onClick={() => void copyText(correlationId).then(setCopied)}
          >
            <Icon name="copy" />
            {t("error.copyReference")}
          </button>
        </>
      ) : null}
    </p>
  );
}

function ErrorBlock({
  what,
  consequence,
  todo,
  correlationId,
  specimen,
}: {
  what: string;
  consequence?: string | null;
  todo: ReactNode;
  correlationId?: string | null;
  specimen?: string;
}) {
  return (
    <div className="pk-error" role="alert" data-pk-specimen={specimen}>
      <Icon name="circle-x" />
      <p data-pk-part="what">
        {what}
        {consequence ? (
          <>
            {" "}
            <span data-pk-part="consequence">{consequence}</span>
          </>
        ) : null}
      </p>
      {todo ? <p data-pk-part="todo">{todo}</p> : null}
      {correlationId ? <ReferenceLine correlationId={correlationId} /> : null}
    </div>
  );
}

/**
 * Pattern 8 for a failure: what happened with its consequence, what to do (or "Erneut versuchen"
 * with `onRetry`), and the reference with its copy button where the correlation id is known.
 */
export function ErrorMessage({
  failure,
  onRetry,
  specimen,
}: {
  failure: Failure;
  onRetry?: () => void;
  /** The kit's hook on the specimen page. */
  specimen?: string;
}) {
  const { t, locale } = useI18n();
  const text = failureText(failure, locale, t);
  return (
    <ErrorBlock
      what={text.what}
      consequence={text.consequence}
      todo={
        onRetry ? (
          <button type="button" className="pk-btn" data-pk-variant="secondary" onClick={onRetry}>
            {t("app.retry")}
          </button>
        ) : (
          text.todo
        )
      }
      correlationId={failure.correlationId}
      specimen={specimen}
    />
  );
}

/** The five states of the kit (contract/messages/states.*.yaml). */
export type StateKind = "not_installed" | "stopped" | "no_access" | "not_found" | "session_expired";

/**
 * A state as a page in the main region (`div.pk-state-page`): its title stands in the frame's h1
 * (`stateTitle`), the page holds the sentences and the reference. "nicht eingerichtet", "nicht
 * erreichbar" and "Sitzung abgelaufen" have no title of their own and stand as a line in the
 * page (`StateLine`).
 */
export function StatePage({
  kind,
  module,
  contact,
  correlationId,
}: {
  kind: "no_access" | "not_found";
  module?: string;
  contact?: string | null;
  correlationId?: string | null;
}) {
  const { t } = useI18n();
  const name = module ?? t("app.area");
  return (
    <div className="pk-state-page">
      {kind === "no_access" ? (
        <>
          <p>{t("state.noAccess.text", { module: name })}</p>
          <p>{contact ? t("state.noAccess.todo", { contact }) : t("state.noAccess.todoWithoutContact")}</p>
        </>
      ) : (
        <>
          <p>{t("state.notFound.text")}</p>
          <p>{t("state.notFound.todo")}</p>
        </>
      )}
      {correlationId ? <ReferenceLine correlationId={correlationId} copy={false} /> : null}
    </div>
  );
}

/** The title of a state page, for the frame's h1. */
export function useStateTitle(): (kind: "no_access" | "not_found") => string {
  const { t } = useI18n();
  return (kind) => t(kind === "no_access" ? "state.noAccess.title" : "state.notFound.title");
}

/**
 * The states without a page of their own, as a line in the flow of the page: a module that is not
 * set up (info), not reachable (warning, `role=status`), a session that had expired (info).
 */
export function StateLine({
  kind,
  module,
  action,
}: {
  kind: "not_installed" | "stopped" | "session_expired";
  module?: string;
  action?: ReactNode;
}) {
  const { t } = useI18n();
  const name = module ?? t("app.area");
  const text =
    kind === "not_installed"
      ? t("state.notInstalled.text", { module: name })
      : kind === "stopped"
        ? t("state.stopped.text", { module: name })
        : t("state.sessionExpired.text");
  return (
    <Notice tone={kind === "stopped" ? "warning" : "info"} role="status" action={action}>
      {text}
    </Notice>
  );
}

