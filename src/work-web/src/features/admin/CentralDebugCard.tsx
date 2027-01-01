// Debug of all conversations: an administrator asks for it with a reason; a second person releases
// it, or the same one while the platform's four-eyes setting is off.

import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { api } from "../../api/client";
import { keys, useCentralDebug } from "../../api/queries";
import type { CentralDebug } from "../../api/types";
import { Button, Field, Notice } from "../../frame/controls";
import { Moment } from "../../frame/formats";
import { ErrorMessage, Loading } from "../../frame/states";
import { useI18n, type MessageKey } from "../../i18n";
import { failureOf, type Failure } from "../../lib/errors";
import { ReadableTexts } from "../debug/ReadableTexts";

const PATH = "/api/v1/admin/telemetry/debug";

function Latest({ latest }: { latest: NonNullable<CentralDebug["latest"]> }) {
  const { t } = useI18n();
  const nobody = t("telemetry.debug.erased");
  return (
    <>
      <p>
        {latest.state === "active" ? (
          <>
            {t("telemetry.debug.until")} <Moment value={latest.expires_at} />
          </>
        ) : (
          t(`telemetry.debug.state.${latest.ended ?? "open"}` as MessageKey)
        )}
      </p>
      {latest.reason ? <p>{t("telemetry.debug.why", { reason: latest.reason })}</p> : null}
      <p className="muted">
        {t("telemetry.debug.requestedBy", { name: latest.requested_by ?? nobody })} ·{" "}
        <Moment value={latest.requested_at} />
      </p>
      {latest.approved_at ? (
        <p className="muted">
          {latest.self_approved
            ? t("telemetry.debug.selfApproved")
            : t("telemetry.debug.approvedBy", { name: latest.approved_by ?? nobody })}{" "}
          · <Moment value={latest.approved_at} />
        </p>
      ) : null}
    </>
  );
}

export function CentralDebugCard() {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const debug = useCentralDebug();
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);

  if (debug.isError) {
    return <ErrorMessage failure={failureOf(debug.error)} onRetry={() => void debug.refetch()} />;
  }
  if (!debug.data) return <Loading />;
  const { available, four_eyes: fourEyes, may_request: mayRequest, may_approve: mayApprove, latest } = debug.data;
  const pending = latest?.state === "open" || latest?.state === "active";

  const send = async (path: string, method: "POST" | "DELETE", body?: { reason: string }) => {
    setBusy(true);
    setFailure(null);
    try {
      queryClient.setQueryData(keys.centralDebug, await api<CentralDebug>(path, { method, body }));
      setReason("");
      // The notice for everybody comes up, or goes, on this page at once.
      void queryClient.invalidateQueries({ queryKey: keys.debugNotices });
    } catch (error) {
      setFailure(failureOf(error));
      // Somebody else may have decided meanwhile.
      void queryClient.invalidateQueries({ queryKey: keys.centralDebug });
    } finally {
      setBusy(false);
    }
  };
  const ask = (event: FormEvent) => {
    event.preventDefault();
    void send(PATH, "POST", { reason: reason.trim() });
  };

  return (
    <section className="pk-card" aria-labelledby="central-debug">
      <div className="pk-card-head">
        <h2 id="central-debug">{t("telemetry.debug.title")}</h2>
      </div>
      {latest ? <Latest latest={latest} /> : null}
      <details className="wording">
        <summary>{t("telemetry.debug.about")}</summary>
        <p>{t("telemetry.debug.about.what")}</p>
        <ReadableTexts readable={debug.data.readable} everybody />
        <p>{t("telemetry.debug.about.class")}</p>
        <p>{t(fourEyes ? "telemetry.debug.about.two" : "telemetry.debug.about.one")}</p>
        <p>{t("telemetry.debug.about.few")}</p>
      </details>
      {failure ? <ErrorMessage failure={failure} /> : null}
      {!available ? <Notice tone="info">{t("telemetry.debug.off")}</Notice> : null}
      {latest && pending ? (
        <div className="pk-form-actions">
          {mayApprove ? (
            <Button
              variant="primary"
              busy={busy}
              disabled={!available}
              onClick={() => void send(`${PATH}/${latest.id}/approve`, "POST")}
            >
              {t("telemetry.debug.approve")}
            </Button>
          ) : null}
          <Button busy={busy} onClick={() => void send(PATH, "DELETE")}>
            {t(
              latest.state === "active"
                ? "telemetry.debug.end"
                : mayApprove
                  ? "telemetry.debug.decline"
                  : "telemetry.debug.withdraw",
            )}
          </Button>
        </div>
      ) : mayRequest && available ? (
        <form onSubmit={ask}>
          <Field label={t("telemetry.debug.reason")} hint={t("telemetry.debug.reasonHint")} required>
            {(control) => (
              <textarea {...control} rows={2} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} />
            )}
          </Field>
          <div className="pk-form-actions">
            <Button variant="primary" type="submit" busy={busy} disabled={!reason.trim()}>
              {t(fourEyes ? "telemetry.debug.ask" : "telemetry.debug.start")}
            </Button>
          </div>
        </form>
      ) : null}
    </section>
  );
}
