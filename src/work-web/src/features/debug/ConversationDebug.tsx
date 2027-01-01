// Debug of one of the person's own conversations: above the composer while it is on, with the
// number to pass on, the time that is left and the way to end it; below it, folded, the switch,
// and after the end why it ended, with the number.

import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useId, useState } from "react";
import { Link } from "react-router";

import { api } from "../../api/client";
import { keys, useConversation, useConversationDebug, useDebugNotices, useMe } from "../../api/queries";
import type { OwnDebug } from "../../api/types";
import { Button } from "../../frame/controls";
import { ConfirmDialog } from "../../frame/dialog";
import { Moment } from "../../frame/formats";
import { Icon } from "../../frame/Icon";
import { useI18n } from "../../i18n";
import { ErrorText, failureOf, type Failure } from "../../lib/errors";
import { MEMORY_SWITCH } from "../chat/MemoryChoice";
import { Recorded } from "./DebugNotices";
import { DebugNumber, TimeLeft, useTimeLeft } from "./parts";
import { useShown } from "./shown";

type Scope = "one" | "all";

/** Switches it on or off. */
function useSwitch(conversationId: string) {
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
      // The control that was pressed is gone; the focus goes on to what took its place.
      setTimeout(() => document.getElementById(focusId(conversationId))?.focus());
    } catch (error) {
      setFailure(failureOf(error));
    } finally {
      setBusy(false);
    }
  };
  return { busy, failure, send };
}

const focusId = (conversationId: string) => `debug-${conversationId}`;

function Failed({ failure }: { failure: Failure | null }) {
  return failure ? (
    <p role="alert">
      <ErrorText failure={failure} />
    </p>
  ) : null;
}

/** The state while it is on, above the composer. */
export function ConversationDebugOn({ conversationId }: { conversationId: string }) {
  const debug = useConversationDebug(conversationId);
  const { t } = useI18n();
  const data = debug.data;
  const running = data?.active && data.notice && data.seconds_left !== null;
  return (
    <>
      {/* As in DebugNotices: there from the start, and without the time that is left. */}
      <div role="status" className="pk-sr-only">
        {running ? `${t("debug.here.label")}: ${t("debug.central.on")}` : ""}
      </div>
      {data?.notice && running ? (
        <Running
          key={data.notice}
          conversationId={conversationId}
          debug={data}
          notice={data.notice}
          secondsLeft={data.seconds_left ?? 0}
          readAt={debug.dataUpdatedAt}
        />
      ) : null}
    </>
  );
}

interface RunningProps {
  conversationId: string;
  debug: OwnDebug;
  notice: string;
  secondsLeft: number;
  readAt: number;
}

function Running({ secondsLeft, readAt, ...rest }: RunningProps) {
  const queryClient = useQueryClient();
  const { conversationId } = rest;
  // Why it ended, and the number, come from work-bff.
  const readAgain = useCallback(
    () => void queryClient.invalidateQueries({ queryKey: keys.conversationDebug(conversationId) }),
    [queryClient, conversationId],
  );
  const left = useTimeLeft(secondsLeft, readAt, readAgain);
  return left > 0 ? <On {...rest} left={left} /> : null;
}

function On({
  conversationId,
  debug,
  notice,
  left,
}: Omit<RunningProps, "secondsLeft" | "readAt"> & { left: number }) {
  const { t } = useI18n();
  const { busy, failure, send } = useSwitch(conversationId);
  useShown(notice);
  return (
    <section className="pk-alert debug-here" data-pk-tone="info" aria-label={t("debug.here.label")}>
      <Icon name="info" />
      <div className="pk-message-text">
        <p id={focusId(conversationId)} tabIndex={-1}>
          <strong>{t("debug.here.on")}</strong> {t("debug.here.until")}{" "}
          <Moment value={debug.expires_at} /> (<TimeLeft left={left} />)
        </p>
        <p className="debug-row">
          {debug.number ? <DebugNumber value={debug.number} /> : <span>{t("debug.number.later")}</span>}
          <Button size="sm" busy={busy} onClick={() => void send("DELETE", "one")}>
            {t("debug.here.end")}
          </Button>
        </p>
        <Failed failure={failure} />
        <MemoryHint conversationId={conversationId} />
        <details>
          <summary>{t("debug.about")}</summary>
          <Recorded upTo="personal" who="debug.own.about.who" />
          <p>{t("debug.about.from")}</p>
        </details>
      </div>
    </section>
  );
}

/** With the memory an answer cannot be read in debug. Before the first answer the switch below
 * helps; afterwards only a new conversation does. */
function MemoryHint({ conversationId }: { conversationId: string }) {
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

/** While debug of all conversations is on: the way to take this one out. And that it is out, also
 * under debug of all of the person's own, which does not cover it any more. */
export function ConversationExclusion({ conversationId }: { conversationId: string }) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const notices = useDebugNotices().data;
  const central = notices?.central;
  const data = useConversationDebug(conversationId).data;
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);
  const id = `exclusion-${conversationId}`;
  if (!data) return null;
  if (data.excluded) {
    if (!central && !notices?.own && !data.active) return null;
    return (
      <p className="debug-off" id={id} tabIndex={-1}>
        {t(data.active ? "debug.excluded.own" : "debug.excluded")}
      </p>
    );
  }
  if (!central?.can_exclude) return null;
  const exclude = async () => {
    setBusy(true);
    setFailure(null);
    try {
      const next = await api<OwnDebug>(`/api/v1/conversations/${conversationId}/debug/exclusion`, { method: "POST" });
      queryClient.setQueryData(keys.conversationDebug(conversationId), next);
      // Its answers have no trace any more that could be rated.
      void queryClient.invalidateQueries({ queryKey: keys.conversation(conversationId) });
      setAsking(false);
      setTimeout(() => document.getElementById(id)?.focus());
    } catch (error) {
      setFailure(failureOf(error));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="debug-off">
      <Button size="sm" variant="ghost" onClick={() => setAsking(true)}>
        {t("debug.exclude")}
      </Button>
      {asking ? (
        <ConfirmDialog
          id="debug-exclude"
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
    </div>
  );
}

/** The switch, and what became of the last time, below the composer. */
export function ConversationDebugOff({ conversationId }: { conversationId: string }) {
  const { t } = useI18n();
  const data = useConversationDebug(conversationId).data;
  const notices = useDebugNotices().data;
  const all = notices?.own ?? null;
  const { busy, failure, send } = useSwitch(conversationId);
  const [scope, setScope] = useState<Scope>("one");
  const group = useId();
  if (!data || data.active || (!data.available && !data.ended)) return null;
  return (
    <div className="debug-off">
      {data.ended ? (
        <p id={focusId(conversationId)} tabIndex={-1}>
          {t(`debug.ended.${data.ended}`)} {data.number ? <DebugNumber value={data.number} /> : null}
        </p>
      ) : null}
      {data.ended && notices?.central && !data.excluded ? <p>{t("debug.central.also")}</p> : null}
      {data.ended && all && !data.excluded ? <p>{t("debug.ended.once")}</p> : null}
      {data.available ? (
        <details>
          <summary>{t(data.ended ? "debug.again" : "debug.offer")}</summary>
          {data.excluded ? <p>{t("debug.excluded.again")}</p> : null}
          <p>{t("debug.own.about.start")}</p>
          <Recorded upTo="personal" who="debug.own.about.who" />
          {all || data.excluded ? null : (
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
          <Button size="sm" busy={busy} onClick={() => void send("PUT", all || data.excluded ? "one" : scope)}>
            {t("debug.start")}
          </Button>
          <Failed failure={failure} />
        </details>
      ) : null}
    </div>
  );
}
