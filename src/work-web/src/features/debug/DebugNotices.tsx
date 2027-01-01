// The one notice of debug, above every page: a line on what it means for the person, and a line
// with the cases that apply (all users, all of one's own conversations, this one). It cannot be
// closed; each case goes with its end. Everything else is folded: what is recorded, who reads it,
// the number, and the ways to end debug or to leave the conversation out.
//
// It stays this small because the conversation has to be usable below it at 320 pixels
// (scripts/browser/notice-check.mjs), and a case counts as shown only once its words were in view.

import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useId, useRef, useState, type ReactNode, type RefObject } from "react";
import { Link, useLocation } from "react-router";

import { api } from "../../api/client";
import { keys, useConversationDebug, useDebugNotices, useMe } from "../../api/queries";
import { Button } from "../../frame/controls";
import { Moment } from "../../frame/formats";
import { Icon } from "../../frame/Icon";
import { useI18n, type MessageKey } from "../../i18n";
import { failureOf, type Failure } from "../../lib/errors";
import { Exclusion, Failed, MemoryHint, OwnSwitch, RecordedSince, useSwitch } from "./ConversationDebug";
import { useHere } from "./here";
import { ReadableTexts } from "./ReadableTexts";
import { DebugNumber, TimeLeft, useTimeLeft } from "./parts";
import { useShown } from "./shown";

const PAGE = "/admin/telemetry";

/** Nothing at all, not even an empty place, where the installation has no debug. */
export function DebugNotices() {
  return useMe().data?.debug ? <Area /> : null;
}

function Area() {
  const { t } = useI18n();
  const { pathname } = useLocation();
  const queryClient = useQueryClient();
  const here = useHere();
  const notices = useDebugNotices();
  const conversation = useConversationDebug(here.id);
  const readAgain = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: keys.debugNotices });
    void queryClient.invalidateQueries({ queryKey: ["conversation-debug"] });
  }, [queryClient]);

  const debug = here.id ? conversation.data : undefined;
  const centralLeft = useTimeLeft(notices.data?.central?.seconds_left ?? 0, notices.dataUpdatedAt, readAgain);
  const ownLeft = useTimeLeft(notices.data?.own?.seconds_left ?? 0, notices.dataUpdatedAt, readAgain);
  const hereLeft = useTimeLeft((debug?.active && debug.seconds_left) || 0, conversation.dataUpdatedAt, readAgain);
  const central = centralLeft > 0 ? notices.data?.central : null;
  const own = ownLeft > 0 ? notices.data?.own : null;
  const active = hereLeft > 0 && debug?.notice ? debug : null;
  // Under "all" the conversation has its own words; those of "all" would say the same again.
  const showsOwn = own && !active;
  const waiting = Boolean(notices.data?.waiting) && pathname !== PAGE;

  // The details stand open once the person switched debug on here, for the number.
  const [folded, setFolded] = useState({ at: here.open, open: false });
  const open = folded.at === here.open ? folded.open : true;
  // All that a case tells the person here; once it changes, it has to be read anew.
  const cases = [central?.id, showsOwn && own.id, active?.notice];
  const says = (...facts: unknown[]) => JSON.stringify([here.id, pathname, line, cases, ...facts]);
  const details = useId();
  const sentence = useRef<HTMLParagraphElement>(null);

  const any = central || showsOwn || active;
  const out = Boolean(debug?.excluded) && !active;
  // Whether what the person writes can be read under any of the cases that apply.
  const reads =
    (central && !debug?.excluded && central.readable.written) ||
    ((showsOwn || active) && notices.data?.own_readable.written);
  const line = out ? "debug.line.out" : reads ? "debug.line" : "debug.line.redacted";
  return (
    <div className="debug-notices">
      {/* On the page from the start and empty at first: only then a screen reader says what comes
          up later. Without the time that is left, which would be said each minute. */}
      <div role="status" className="pk-sr-only">
        {any ? `${t(line)} ` : ""}
        {central ? `${t("debug.case.central")}. ` : ""}
        {showsOwn ? `${t("debug.case.own")}. ` : ""}
        {active ? `${t("debug.case.here")}. ` : ""}
        {waiting ? t("debug.waiting") : ""}
      </div>
      {any ? (
        <section className="pk-alert debug-on" data-pk-tone="warning" aria-label={t("debug.label")}>
          <Icon name="warning" />
          <div className="pk-message-text">
            <p ref={sentence}>{t(line)}</p>
            <p>
              <strong>{t("debug.cases")}</strong>{" "}
              {central ? (
                <Case
                  key={central.id}
                  id={central.id}
                  sentence={sentence}
                  statement={says(central.readable, central.can_exclude)}
                  more={Boolean(showsOwn || active)}
                >
                  {t("debug.case.central")} {t("debug.until")} <Moment value={central.expires_at} />
                </Case>
              ) : null}
              {showsOwn ? (
                <Case key={own.id} id={own.id} sentence={sentence} statement={says(notices.data?.own_readable)}>
                  {t("debug.case.own")}
                </Case>
              ) : null}
              {active?.notice ? (
                <Case
                  key={active.notice}
                  id={active.notice}
                  sentence={sentence}
                  statement={says(notices.data?.own_readable)}
                >
                  {t("debug.case.here")}
                </Case>
              ) : null}{" "}
              <button
                type="button"
                className="debug-more"
                aria-expanded={open}
                aria-controls={details}
                onClick={() => setFolded({ at: here.open, open: !open })}
              >
                {t("debug.details")}
              </button>
            </p>
            <div className="debug-details" id={details} hidden={!open}>
              {central ? (
                <CaseDetails title={t("debug.case.central")} until={central.expires_at} left={centralLeft}>
                  <ReadableTexts readable={central.readable} />
                  <p>{t(central.can_exclude ? "debug.exclude.yes" : "debug.exclude.no")}</p>
                  {here.id && debug && !debug.recorded_since ? (
                    <Exclusion
                      conversationId={here.id}
                      excluded={Boolean(debug.excluded) && !active}
                      allowed={central.can_exclude}
                    />
                  ) : null}
                  <Manage />
                </CaseDetails>
              ) : null}
              {own ? (
                <CaseDetails title={t("debug.case.own")} until={own.expires_at} left={ownLeft}>
                  <OwnReads />
                  <p>{t("debug.own.all.merge")}</p>
                  <EndOwn />
                </CaseDetails>
              ) : null}
              {here.id && active ? (
                <CaseDetails title={t("debug.case.here")} until={active.expires_at} left={hereLeft}>
                  <p>{active.number ? <DebugNumber value={active.number} /> : t("debug.number.later")}</p>
                  {own ? null : <OwnReads />}
                  {active.excluded ? <p>{t("debug.excluded.own")}</p> : null}
                  <MemoryHint conversationId={here.id} />
                  <EndHere conversationId={here.id} />
                </CaseDetails>
              ) : null}
              <h2>{t("debug.about")}</h2>
              <Recorded />
              <p>{t("debug.about.from")}</p>
              {here.id && debug ? <RecordedSince conversationId={here.id} debug={debug} /> : null}
              {here.id && debug && !active ? <OwnSwitch conversationId={here.id} debug={debug} /> : null}
            </div>
          </div>
        </section>
      ) : null}
      {waiting ? (
        <section className="pk-alert" data-pk-tone="info" aria-label={t("debug.waiting.label")}>
          <Icon name="info" />
          <p className="pk-message-text">
            {t("debug.waiting")} <Link to={PAGE}>{t("debug.waiting.open")}</Link>
          </p>
        </section>
      ) : null}
    </div>
  );
}

/** The words of one case. They count as its notice once they could be read together with the
 * sentence that says what it means. */
function Case({
  id,
  sentence,
  statement,
  more = false,
  children,
}: {
  id: string;
  sentence: RefObject<HTMLElement | null>;
  statement: string;
  more?: boolean;
  children: ReactNode;
}) {
  const ref = useRef<HTMLSpanElement>(null);
  useShown(id, ref, sentence, statement);
  return (
    <>
      <span ref={ref} data-debug-case={id}>
        {children}
      </span>
      {more ? ", " : "."}
    </>
  );
}

function CaseDetails({
  title,
  until,
  left,
  children,
}: {
  title: string;
  until: string | null;
  left: number;
  children: ReactNode;
}) {
  const { t } = useI18n();
  return (
    <>
      <h2>{title}</h2>
      <p>
        {t("debug.ends")} <Moment value={until} /> (<TimeLeft left={left} />).
      </p>
      {children}
    </>
  );
}

/** What is recorded, who can read it and how long it is kept: the only place where people are told.
 * The hint at the memory only where the installation has one. */
export function Recorded() {
  const { t } = useI18n();
  const memory = useMe().data?.memory;
  return (
    <>
      <p>{t("debug.about.what")}</p>
      <p>{t("debug.about.credentials")}</p>
      <p>
        {t("debug.about.who")} {t("debug.about.kept")}
      </p>
      {memory ? <p>{t("debug.memory")}</p> : null}
    </>
  );
}

/** What debug of one's own shows, and who can tell whose it is. */
export function OwnReads() {
  const { t } = useI18n();
  const readable = useDebugNotices().data?.own_readable;
  return (
    <>
      {readable ? <ReadableTexts readable={readable} /> : null}
      <p>{t("debug.own.whose")}</p>
    </>
  );
}

function Manage() {
  const { t } = useI18n();
  const manages = Boolean(useMe().data?.telemetry);
  const { pathname } = useLocation();
  return manages && pathname !== PAGE ? (
    <p>
      <Link to={PAGE}>{t("debug.central.manage")}</Link>
    </p>
  ) : null;
}

function End({ label, busy, failure, onEnd }: { label: MessageKey; busy: boolean; failure: Failure | null; onEnd: () => void }) {
  const { t } = useI18n();
  return (
    <>
      <Button size="sm" busy={busy} onClick={onEnd}>
        {t(label)}
      </Button>
      <Failed failure={failure} />
    </>
  );
}

function EndOwn() {
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);
  const end = async () => {
    setBusy(true);
    setFailure(null);
    try {
      await api("/api/v1/me/debug", { method: "DELETE" });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: keys.debugNotices }),
        queryClient.invalidateQueries({ queryKey: ["conversation-debug"] }),
      ]);
    } catch (error) {
      setFailure(failureOf(error));
    } finally {
      setBusy(false);
    }
  };
  return <End label="debug.own.all.end" busy={busy} failure={failure} onEnd={() => void end()} />;
}

function EndHere({ conversationId }: { conversationId: string }) {
  const { busy, failure, send } = useSwitch(conversationId);
  return <End label="debug.here.end" busy={busy} failure={failure} onEnd={() => void send("DELETE", "one")} />;
}
