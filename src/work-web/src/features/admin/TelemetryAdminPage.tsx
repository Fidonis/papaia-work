// Verwaltung > Telemetrie: what the installation records for the telemetry add-on, and debug of all
// conversations. Only where a receiver is configured (`telemetry` of the signed-in person); who
// releases debug without being an administrator gets that part alone.

import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { api } from "../../api/client";
import { keys, useMe, useTelemetry } from "../../api/queries";
import type { Telemetry } from "../../api/types";
import { Button, Check, Field, Notice } from "../../frame/controls";
import { Moment } from "../../frame/formats";
import { ErrorMessage, Loading } from "../../frame/states";
import { useToast } from "../../frame/toasts";
import { useI18n, type MessageKey } from "../../i18n";
import { failureOf, type Failure } from "../../lib/errors";
import { CentralDebugCard } from "./CentralDebugCard";

const MODES: Telemetry["mode"][] = ["off", "quality"];

export function TelemetryAdminPage() {
  const admin = Boolean(useMe().data?.admin);
  const telemetry = useTelemetry(admin);
  if (telemetry.isError) {
    return <ErrorMessage failure={failureOf(telemetry.error)} onRetry={() => void telemetry.refetch()} />;
  }
  if (admin && !telemetry.data) return <Loading />;
  return (
    <section className="page">
      <div className="page-inner narrow">
        {telemetry.data ? <ModeCard stored={telemetry.data} /> : null}
        {telemetry.data?.central_debug === "no_role" ? <NoRole /> : null}
        {telemetry.data?.exclusion !== undefined && !telemetry.data.held ? <ExclusionCard allowed={telemetry.data.exclusion} /> : null}
        {!admin || telemetry.data?.central_debug === "on" ? <CentralDebugCard /> : null}
      </div>
    </section>
  );
}

function NoRole() {
  const { t } = useI18n();
  return <Notice tone="warning">{t("telemetry.debug.noRole")}</Notice>;
}

/** Whether people may take a conversation out of debug of all; stored with the click. */
function ExclusionCard({ allowed }: { allowed: boolean }) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);
  const change = async (next: boolean) => {
    setBusy(true);
    setFailure(null);
    try {
      const stored = await api<Telemetry>("/api/v1/admin/telemetry/exclusion", {
        method: "PUT",
        body: { allowed: next },
      });
      queryClient.setQueryData(keys.telemetry, stored);
      void queryClient.invalidateQueries({ queryKey: keys.debugNotices });
      toast("success", t("telemetry.saved"));
    } catch (error) {
      setFailure(failureOf(error));
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="pk-card">
      <Check
        label={t("telemetry.exclusion")}
        hint={t("telemetry.exclusion.hint")}
        checked={allowed}
        aria-disabled={busy || undefined}
        onChange={(event) => (busy ? undefined : void change(event.target.checked))}
      />
      {failure ? <ErrorMessage failure={failure} /> : null}
    </section>
  );
}

function ModeCard({ stored }: { stored: Telemetry }) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const toast = useToast();
  const [chosen, setChosen] = useState<Telemetry["mode"] | null>(null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);

  const mode = chosen ?? stored.mode;

  const save = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setFailure(null);
    try {
      const next = await api<Telemetry>("/api/v1/admin/telemetry", { method: "PUT", body: { mode } });
      queryClient.setQueryData(keys.telemetry, next);
      // The mode decides whether debug is there, and ends it.
      void queryClient.invalidateQueries({ queryKey: keys.centralDebug });
      void queryClient.invalidateQueries({ queryKey: keys.debugNotices });
      setChosen(null);
      toast("success", t("telemetry.saved"));
    } catch (error) {
      setFailure(failureOf(error));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      {stored.held ? <Notice tone="warning">{t("telemetry.held")}</Notice> : null}
      {stored.restored_at && !stored.held ? (
        <Notice tone="warning">
          {t("telemetry.restored")} <Moment value={stored.restored_at} />. {t("telemetry.restored.why")}
        </Notice>
      ) : null}
      {stored.resting ? (
        <Notice tone="warning">{t(`telemetry.resting.${stored.resting}` as MessageKey)}</Notice>
      ) : null}
      {stored.ratings_resting ? <Notice tone="warning">{t("telemetry.ratingsResting")}</Notice> : null}
      {stored.deletions_resting ? <Notice tone="warning">{t("telemetry.deletionsResting")}</Notice> : null}
      {stored.deletions_open ? (
        <p className="muted">{t("telemetry.deletionsOpen", { count: String(stored.deletions_open) })}</p>
      ) : null}
      <form className="pk-card" onSubmit={(event) => void save(event)}>
        <Field label={t("telemetry.mode")}>
          {(control) => (
            <select {...control} disabled={stored.held} value={mode} onChange={(e) => setChosen(e.target.value as Telemetry["mode"])}>
              {MODES.map((m) => (
                <option key={m} value={m}>
                  {t(`telemetry.mode.${m}` as MessageKey)}
                </option>
              ))}
            </select>
          )}
        </Field>
        <details className="wording">
          <summary>{t("telemetry.about")}</summary>
          {MODES.map((m) => (
            <p key={m}>{t(`telemetry.about.${m}` as MessageKey)}</p>
          ))}
        </details>
        {failure ? <ErrorMessage failure={failure} /> : null}
        <div className="pk-form-actions">
          <Button variant="primary" type="submit" busy={busy} disabled={mode === stored.mode}>
            {t("telemetry.save")}
          </Button>
        </div>
      </form>
    </>
  );
}
