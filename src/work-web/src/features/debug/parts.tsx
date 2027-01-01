// What the notices of debug share: the end, which takes a notice away to the second, the time that
// is left, and the number to pass on.

import { useEffect, useState } from "react";

import { Button } from "../../frame/controls";
import { useI18n } from "../../i18n";
import { copyText } from "../../lib/clipboard";

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;

/**
 * The milliseconds until the end, 0 once it has come: `secondsLeft` as work-bff said at `readAt`,
 * so that a wrong clock of the browser does not matter. Counted down each minute and at the end.
 */
export function useTimeLeft(secondsLeft: number, readAt: number, onEnd?: () => void): number {
  const ends = readAt + secondsLeft * 1000;
  const [now, setNow] = useState(() => Date.now());
  const left = Math.max(0, ends - Math.max(now, readAt));
  useEffect(() => {
    if (left === 0) return;
    const timer = setTimeout(() => {
      setNow(Date.now());
      if (Date.now() >= ends) onEnd?.();
    }, Math.min(Math.max(0, ends - Date.now()), MINUTE));
    return () => clearTimeout(timer);
  }, [left, ends, now, onEnd]);
  return left;
}

/** "noch 23 Std.", "noch 12 Min.": rounded up, so that it never says 0. */
export function TimeLeft({ left }: { left: number }) {
  const { t } = useI18n();
  return left > HOUR
    ? t("debug.left.hours", { count: String(Math.ceil(left / HOUR)) })
    : t("debug.left.minutes", { count: String(Math.max(1, Math.ceil(left / MINUTE))) });
}

/** The number of a conversation in two groups of four, with a button that copies it. */
export function DebugNumber({ value }: { value: string }) {
  const { t } = useI18n();
  const [copied, setCopied] = useState<boolean | null>(null);
  return (
    <span className="debug-number">
      {t("debug.number")} <strong>{`${value.slice(0, 4)} ${value.slice(4)}`}</strong>{" "}
      <Button
        size="sm"
        variant="ghost"
        icon={copied ? "check" : "copy"}
        aria-label={t("debug.number.copy")}
        onClick={() => void copyText(value).then(setCopied)}
      >
        {t("chat.copy")}
      </Button>
      <span role="status" className={copied === false ? "file-hint" : "pk-sr-only"}>
        {copied === null ? "" : t(copied ? "chat.copied" : "debug.number.notCopied")}
      </span>
    </span>
  );
}
