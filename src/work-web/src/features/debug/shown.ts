// Which notices of debug the person could read when they sent a message. work-bff begins debug for
// an answer only when the message names its notice (`NOTICE_HEADER`), so nothing is recorded that
// the page did not announce: one that was opened before, or an older version of it, names none.
//
// A case counts once its words, and the sentence above them on what it means, stood together for
// `READ_MS` at a stretch completely in the visible part of the window, with nothing over them, in a
// tab that is shown. Then it stays read, also behind the keyboard of a phone, as long as the same
// notice says the same beside the same conversation. Another release, another statement, another
// conversation or view, a new load, or a long absence (`AWAY_MS`) begin anew. The person is never
// kept from sending; an answer without a notice that counts is measured as in `quality`.

import { useEffect, type RefObject } from "react";

export const NOTICE_HEADER = "X-Papaia-Debug-Notice";
export const READ_MS = 2000;
/** How often a line is looked at, and a pause of the page (a sleeping device) that breaks it off. */
export const LOOK_MS = 200;
const GAP_MS = 1000;
/** So long in the background, and the person has to be told again. */
export const AWAY_MS = 30 * 60_000;

interface Line {
  id: string;
  /** What the person has to be able to read for this notice. */
  elements: HTMLElement[];
  read: boolean;
  /** Since when it is readable at a stretch; null while it is not. */
  since: number | null;
  looked: number;
  /** When the page was last shown, by the clock: a device may sleep meanwhile. */
  present: number;
}

const lines = new Set<Line>();

/** Every row of the element stands in the visible part of the window, and nothing lies over it: a
 * dialog, a menu, the header of the page, the keyboard of a phone.
 *
 * Limit: `elementFromPoint` passes over what has `pointer-events: none`, and an element with
 * `opacity: 0` is found like any other. Neither text made invisible that way nor a cover that lets
 * clicks through is noticed. No style of the workplace does that to the notice. */
function readable(element: HTMLElement): boolean {
  if (document.visibilityState !== "visible") return false;
  const view = window.visualViewport;
  const left = view?.offsetLeft ?? 0;
  const top = view?.offsetTop ?? 0;
  const right = left + (view?.width ?? window.innerWidth);
  const bottom = top + (view?.height ?? window.innerHeight);
  const rows = Array.from(element.getClientRects()).filter((row) => row.width > 0 && row.height > 0);
  return (
    rows.length > 0 &&
    rows.every(
      (row) =>
        row.left >= left - 1 &&
        row.right <= right + 1 &&
        row.top >= top - 1 &&
        row.bottom <= bottom + 1 &&
        [0.02, 0.25, 0.5, 0.75, 0.98].every((across) =>
          [0.15, 0.85].every((down) => {
            const hit = document.elementFromPoint(row.left + row.width * across, row.top + row.height * down);
            return hit !== null && element.contains(hit);
          }),
        ),
    )
  );
}

function look(line: Line): void {
  const now = performance.now();
  if (Date.now() - line.present >= AWAY_MS) {
    line.read = false;
    line.since = null;
  }
  if (document.visibilityState === "visible") line.present = Date.now();
  if (now - line.looked > GAP_MS) line.since = null;
  line.looked = now;
  if (line.read) return;
  if (!line.elements.every(readable)) line.since = null;
  else line.since ??= now;
  line.read = line.since !== null && now - line.since >= READ_MS;
}

/** The notices that count for a message sent now: read, and still on the page. Something may lie over
 * them by then, as the keyboard; what was taken off the page does not count. A notice that is hidden
 * by style alone after it was read still counts. */
export function shownNotices(): string[] {
  for (const line of lines) look(line);
  const there = [...lines].filter((line) => line.read && line.elements.every((element) => element.isConnected));
  return [...new Set(there.map((line) => line.id))];
}

/** Watches the words `ref` of the notice `id` and the sentence they belong to while they stand on
 * the page. `statement` is all the notice says of this case, and beside which conversation: once it
 * changes, the person has to read it anew. */
export function useShown(
  id: string,
  ref: RefObject<HTMLElement | null>,
  sentence: RefObject<HTMLElement | null>,
  statement: string,
): void {
  useEffect(() => {
    if (!ref.current || !sentence.current) return;
    const elements = [sentence.current, ref.current];
    const line: Line = { id, elements, read: false, since: null, looked: performance.now(), present: Date.now() };
    const again = () => look(line);
    lines.add(line);
    look(line);
    const timer = setInterval(again, LOOK_MS);
    document.addEventListener("visibilitychange", again);
    return () => {
      lines.delete(line);
      clearInterval(timer);
      document.removeEventListener("visibilitychange", again);
    };
  }, [id, ref, sentence, statement]);
}
