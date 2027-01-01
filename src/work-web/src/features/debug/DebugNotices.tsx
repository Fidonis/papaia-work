// The notices of debug above every page: of debug of all conversations, for everybody and without
// a way to close it, and of debug of all of the person's own. Each goes with its end. And for the
// person who releases debug of all conversations: that a request waits for them.

import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useState } from "react";
import { Link, useLocation } from "react-router";

import { api } from "../../api/client";
import { keys, useDebugNotices, useMe } from "../../api/queries";
import type { DebugNotices as Notices } from "../../api/types";
import { Button } from "../../frame/controls";
import { Moment } from "../../frame/formats";
import { Icon } from "../../frame/Icon";
import { useI18n, type MessageKey } from "../../i18n";
import { failureOf, ErrorText, type Failure } from "../../lib/errors";
import { TimeLeft, useTimeLeft } from "./parts";
import { useShown } from "./shown";

const PAGE = "/admin/telemetry";

export function DebugNotices() {
  const { t } = useI18n();
  const { pathname } = useLocation();
  const notices = useDebugNotices();
  const queryClient = useQueryClient();
  const readAgain = useCallback(
    () => void queryClient.invalidateQueries({ queryKey: keys.debugNotices }),
    [queryClient],
  );
  const { central, own, waiting } = notices.data ?? { central: null, own: null, waiting: false };
  const readAt = notices.dataUpdatedAt;
  return (
    <div className="debug-notices">
      {/* On the page from the start and empty at first: only then a screen reader says what comes
          up later. Without the time that is left, which would be said each minute. */}
      <div role="status" className="pk-sr-only">
        {central ? `${t("debug.central.label")}: ${t("debug.central.on")} ` : ""}
        {own ? `${t("debug.own.all.on")} ` : ""}
        {waiting ? t("debug.waiting") : ""}
      </div>
      {central ? <CentralNotice key={central.id} notice={central} readAt={readAt} onEnd={readAgain} /> : null}
      {own ? <OwnNotice key={own.id} notice={own} readAt={readAt} onEnd={readAgain} /> : null}
      {waiting && pathname !== PAGE ? (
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

interface Props<T> {
  notice: T;
  /** When work-bff said how long it lasts. */
  readAt: number;
  onEnd: () => void;
}

function CentralNotice({ notice, readAt, onEnd }: Props<NonNullable<Notices["central"]>>) {
  const left = useTimeLeft(notice.seconds_left, readAt, onEnd);
  return left > 0 ? <CentralText notice={notice} /> : null;
}

function CentralText({ notice }: { notice: NonNullable<Notices["central"]> }) {
  const { t } = useI18n();
  const manages = Boolean(useMe().data?.telemetry);
  const { pathname } = useLocation();
  useShown(notice.id);
  return (
    <section className="pk-alert" data-pk-tone="warning" aria-label={t("debug.central.label")}>
      <Icon name="warning" />
      <div className="pk-message-text">
        <p>
          <strong>{t("debug.central.on")}</strong> {t("debug.central.what")}{" "}
          <Moment value={notice.expires_at} />. {t(notice.can_exclude ? "debug.exclude.yes" : "debug.exclude.no")}
        </p>
        <details>
          <summary>{t("debug.about")}</summary>
          <Recorded upTo={notice.max_class} who="debug.central.about.who" />
          <p>{t("debug.about.from")}</p>
          {manages && pathname !== PAGE ? <Link to={PAGE}>{t("debug.central.manage")}</Link> : null}
        </details>
      </div>
    </section>
  );
}

/** What is recorded, who can read it and how long it is kept: the only place where people are told.
 * The hint at the memory only where the installation has one. */
export function Recorded({ upTo, who }: { upTo: "internal" | "personal"; who: MessageKey }) {
  const { t } = useI18n();
  const memory = useMe().data?.memory;
  return (
    <>
      <p>{t("debug.about.what")}</p>
      <p>{t(`debug.about.${upTo}`)}</p>
      <p>
        {t(who)} {t("debug.about.kept")}
      </p>
      {memory ? <p>{t("debug.memory")}</p> : null}
    </>
  );
}

function OwnNotice({ notice, readAt, onEnd }: Props<NonNullable<Notices["own"]>>) {
  const left = useTimeLeft(notice.seconds_left, readAt, onEnd);
  return left > 0 ? <OwnText notice={notice} left={left} /> : null;
}

function OwnText({ notice, left }: { notice: NonNullable<Notices["own"]>; left: number }) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);
  useShown(notice.id);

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

  return (
    <section className="pk-alert" data-pk-tone="info" aria-label={t("debug.own.label")}>
      <Icon name="info" />
      <div className="pk-message-text">
        <p>
          <strong>{t("debug.own.all.on")}</strong> {t("debug.own.what")} <Moment value={notice.expires_at} />.
        </p>
        <p>
          <TimeLeft left={left} />{" "}
          <Button size="sm" busy={busy} onClick={() => void end()}>
            {t("debug.own.all.end")}
          </Button>
        </p>
        {failure ? (
          <p role="alert">
            <ErrorText failure={failure} />
          </p>
        ) : null}
        <details>
          <summary>{t("debug.about")}</summary>
          <Recorded upTo="personal" who="debug.own.about.who" />
          <p>{t("debug.own.all.merge")}</p>
          <p>{t("debug.about.from")}</p>
        </details>
      </div>
    </section>
  );
}
