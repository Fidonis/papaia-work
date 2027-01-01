// Debug of one of the person's own conversations: the switch, what became of the last time, and the
// way to leave the conversation out of debug of all. While any debug is on, they stand in the
// details of the notice (DebugNotices.tsx); otherwise the switch is folded below the composer.

import { useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";
import { Link } from "react-router";

import { api } from "../../api/client";
import { keys, useConversation, useConversationDebug, useDebugNotices, useMe } from "../../api/queries";
import type { OwnDebug } from "../../api/types";
import { Button } from "../../frame/controls";
import { ConfirmDialog } from "../../frame/dialog";
import { useI18n } from "../../i18n";
import { ErrorText, failureOf, type Failure } from "../../lib/errors";
import { MEMORY_SWITCH } from "../chat/MemoryChoice";
import { OwnReads, Recorded } from "./DebugNotices";
import { openDetails } from "./here";
import { DebugNumber } from "./parts";

type Scope = "one" | "all";

/** Switches it on or off. */
export function useSwitch(conversationId: string) {
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);
  const send = async (method: "PUT" | "DELETE", scope: Scope) => {
    setBusy(true);
    setFailure(null);
    try {
      const path = scope === "all" ? "/api/v1/me/debug" : `/api/v1/conversations/${conversationId}/debug`;
      await api<OwnDebug>(path, { method });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: keys.conversationDebug(conversationId) }),
        queryClient.invalidateQueries({ queryKey: keys.debugNotices }),
      ]);
      if (method === "PUT") openDetails();
      // The control that was pressed is gone; the focus goes on to the notice, or to what is left.
      setTimeout(() =>
        (document.querySelector<HTMLElement>(".debug-more") ?? document.getElementById(ENDED))?.focus(),
      );
    } catch (error) {
      setFailure(failureOf(error));
    } finally {
      setBusy(false);
    }
  };
  return { busy, failure, send };
}

const ENDED = "debug-ended";

export function Failed({ failure }: { failure: Failure | null }) {
  return failure ? (
    <p role="alert">
      <ErrorText failure={failure} />
    </p>
  ) : null;
}

/** With the memory an answer cannot be read in debug. Before the first answer the switch below
 * helps; afterwards only a new conversation does. */
export function MemoryHint({ conversationId }: { conversationId: string }) {
  const { t } = useI18n();
  const memory = useMe().data?.memory;
  const conversation = useConversation(conversationId).data;
  if (!memory || !conversation || conversation.memory === false) return null;
  const answered = conversation.messages.some((m) => m.role === "assistant");
  return (
    <p>
      {t("debug.memory.here")}{" "}
      {answered ? (
        <Link to="/">{t("debug.memory.new")}</Link>
      ) : (
        <Button size="sm" variant="ghost" onClick={() => document.getElementById(MEMORY_SWITCH)?.focus()}>
          {t("debug.memory.switch")}
        </Button>
      )}
    </p>
  );
}

/** The way to take this conversation out of debug of all, or that it is out. */
export function Exclusion({
  conversationId,
  excluded,
  allowed,
}: {
  conversationId: string;
  excluded: boolean;
  allowed: boolean;
}) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);
  const id = useId();
  if (excluded) {
    return (
      <p id={EXCLUDED} tabIndex={-1}>
        {t("debug.excluded")}
      </p>
    );
  }
  if (!allowed) return null;
  const exclude = async () => {
    setBusy(true);
    setFailure(null);
    try {
      const next = await api<OwnDebug>(`/api/v1/conversations/${conversationId}/debug/exclusion`, { method: "POST" });
      queryClient.setQueryData(keys.conversationDebug(conversationId), next);
      // Its answers have no trace any more that could be rated.
      void queryClient.invalidateQueries({ queryKey: keys.conversation(conversationId) });
      setAsking(false);
      setTimeout(() => document.getElementById(EXCLUDED)?.focus());
    } catch (error) {
      setFailure(failureOf(error));
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <Button size="sm" onClick={() => setAsking(true)}>
        {t("debug.exclude")}
      </Button>
      {asking ? (
        <ConfirmDialog
          id={`debug-exclude-${id}`}
          title={t("debug.exclude.title")}
          text={t("debug.exclude.text")}
          confirm={t("debug.exclude.confirm")}
          danger={false}
          busy={busy}
          failure={<Failed failure={failure} />}
          onCancel={() => setAsking(false)}
          onConfirm={() => void exclude()}
        />
      ) : null}
    </>
  );
}

const EXCLUDED = "debug-excluded";

/** What debug of one's own has recorded since the conversation was taken out: taking it out again
 * deletes that, whether any debug is still on or not. */
export function RecordedSince({ conversationId, debug }: { conversationId: string; debug: OwnDebug }) {
  const { t } = useI18n();
  const allowed = Boolean(useDebugNotices().data?.can_exclude);
  if (!debug.recorded_since || !allowed) return null;
  return (
    <>
      <p>{t("debug.excluded.since")}</p>
      <Exclusion conversationId={conversationId} excluded={false} allowed />
    </>
  );
}

/** Why it ended, with the number, and the switch. */
export function OwnSwitch({ conversationId, debug }: { conversationId: string; debug: OwnDebug }) {
  const { t } = useI18n();
  const notices = useDebugNotices().data;
  const all = Boolean(notices?.own);
  const { busy, failure, send } = useSwitch(conversationId);
  const [scope, setScope] = useState<Scope>("one");
  const group = useId();
  const alone = all || debug.excluded;
  return (
    <>
      <Ended debug={debug} />
      {debug.ended && notices?.central && !debug.excluded ? <p>{t("debug.central.also")}</p> : null}
      {debug.ended && all && !debug.excluded ? <p>{t("debug.ended.once")}</p> : null}
      {debug.available ? (
        <>
          <h2>{t(debug.ended ? "debug.again" : "debug.offer")}</h2>
          {debug.excluded ? <p>{t("debug.excluded.again")}</p> : null}
          <p>{t("debug.own.about.start")}</p>
          <OwnReads />
          {alone ? null : (
            <fieldset>
              <legend>{t("debug.scope")}</legend>
              {(["one", "all"] as const).map((value) => (
                <label key={value}>
                  <input
                    type="radio"
                    name={group}
                    checked={scope === value}
                    onChange={() => setScope(value)}
                    aria-describedby={value === "all" && scope === "all" ? `${group}-merge` : undefined}
                  />{" "}
                  {t(`debug.scope.${value}`)}
                </label>
              ))}
              {scope === "all" ? <p id={`${group}-merge`}>{t("debug.own.all.merge")}</p> : null}
            </fieldset>
          )}
          <Button size="sm" busy={busy} onClick={() => void send("PUT", alone ? "one" : scope)}>
            {t("debug.start")}
          </Button>
          <Failed failure={failure} />
        </>
      ) : null}
    </>
  );
}

function Ended({ debug }: { debug: OwnDebug }) {
  const { t } = useI18n();
  return debug.ended ? (
    <p id={ENDED} tabIndex={-1}>
      {t(`debug.ended.${debug.ended}`)} {debug.number ? <DebugNumber value={debug.number} /> : null}
    </p>
  ) : null;
}

/** Below the composer while no debug is on: then there is no notice that could hold the switch. */
export function ConversationDebugOff({ conversationId }: { conversationId: string }) {
  const { t } = useI18n();
  const notices = useDebugNotices().data;
  const debug = useConversationDebug(conversationId).data;
  if (!debug || debug.active || notices?.central || notices?.own) return null;
  if (!debug.available && !debug.ended && !debug.recorded_since) return null;
  return (
    <details className="debug-off">
      <summary>{t(debug.ended ? `debug.ended.${debug.ended}` : "debug.offer")}</summary>
      <RecordedSince conversationId={conversationId} debug={debug} />
      <OwnSwitch conversationId={conversationId} debug={debug} />
      {debug.available ? (
        <>
          <h2>{t("debug.about")}</h2>
          <Recorded />
        </>
      ) : null}
    </details>
  );
}
