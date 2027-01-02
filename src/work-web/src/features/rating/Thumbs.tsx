// Thumbs up and down for a result of a model. It knows neither conversations nor the API and takes
// its texts from outside, so that it can move to papaia-kit and serve every module.

import { useEffect, useRef, useState } from "react";

import { Button } from "../../frame/controls";

export type Thumb = "up" | "down";

export interface ThumbsTexts {
  /** The name of the pair, for assistive technology. */
  group: string;
  up: string;
  down: string;
  /** Shown for a moment after a thumb. It must not promise that anything was stored. */
  thanks: string;
  failed: string;
}

interface Props {
  value: Thumb | null;
  texts: ThumbsTexts;
  /** Passes the new rating on; null takes it back. A rejected promise leaves `value` as it was. */
  onRate: (rating: Thumb | null) => Promise<void>;
}

/** How long the thanks stand, as the kit's confirmations. */
export const THANKS_MS = 6000;

// The kit's sprite has no thumb yet: drawn here in its style (24 x 24, lines of 2).
function ThumbSymbol({ thumb, filled }: { thumb: Thumb; filled: boolean }) {
  return (
    <svg
      className="pk-icon"
      viewBox="0 0 24 24"
      fill={filled ? "currentColor" : "none"}
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <g transform={thumb === "down" ? "matrix(1 0 0 -1 0 24)" : undefined}>
        <path d="M3 11h4v10H3z" />
        <path d="M7 11l4-8a3 3 0 0 1 3 3v3h5a2 2 0 0 1 2 2.3l-1.2 8a2 2 0 0 1-2 1.7H7" />
      </g>
    </svg>
  );
}

export function Thumbs({ value, texts, onRate }: Props) {
  const [sending, setSending] = useState(false);
  const [note, setNote] = useState<"thanks" | "failed" | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);

  const press = async (thumb: Thumb) => {
    if (sending) return;
    const next = value === thumb ? null : thumb;
    clearTimeout(timer.current);
    setNote(null);
    setSending(true);
    try {
      await onRate(next);
      if (next) {
        setNote("thanks");
        timer.current = setTimeout(() => setNote(null), THANKS_MS);
      }
    } catch {
      setNote("failed");
    } finally {
      setSending(false);
    }
  };

  return (
    <>
      <span className="pk-cluster" role="group" aria-label={texts.group}>
        {(["up", "down"] as const).map((thumb) => (
          // Never `disabled` while it is sent: the button would lose the focus.
          <Button
            key={thumb}
            variant="ghost"
            size="sm"
            data-pk-icon-only=""
            aria-label={texts[thumb]}
            title={texts[thumb]}
            aria-pressed={value === thumb}
            aria-disabled={sending || undefined}
            onClick={() => void press(thumb)}
          >
            <ThumbSymbol thumb={thumb} filled={value === thumb} />
          </Button>
        ))}
      </span>
      <span className="file-hint" role="status">
        {note === "thanks" ? texts.thanks : ""}
      </span>
      {note === "failed" ? (
        <span className="file-hint" role="alert">
          {texts.failed}
        </span>
      ) : null}
    </>
  );
}
