// Which notices of debug the person could read when they sent a message. work-bff begins debug for
// an answer only when the message names its notice (`NOTICE_HEADER`), so nothing is recorded that
// the page did not announce: one that was opened before, or an older version of it, names none.
//
// A line counts once it stood for `READ_MS` at a stretch completely in the visible part of the
// window, with nothing over it, in a tab that is shown. Anything else begins the time anew. What
// counts is the moment of sending (`shownNotices`): the line is looked at once more then. The
// person is never kept from sending; the answer is then measured as in `quality`.

import { useEffect, type RefObject } from "react";

export const NOTICE_HEADER = "X-Papaia-Debug-Notice";
export const READ_MS = 2000;
/** How often a line is looked at, and a pause of the page (a sleeping device) that breaks it off. */
export const LOOK_MS = 200;
const GAP_MS = 1000;

interface Line {
  id: string;
  element: HTMLElement;
  /** Since when it is readable at a stretch; null while it is not. */
  since: number | null;
  looked: number;
}

const lines = new Set<Line>();

/** Every row of the line stands in the visible part of the window, and nothing lies over it: a
 * dialog, a menu, the header of the page, the keyboard of a phone. */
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
  if (now - line.looked > GAP_MS) line.since = null;
  line.looked = now;
  if (!readable(line.element)) line.since = null;
  else line.since ??= now;
}

/** The notices that count for a message sent now. */
export function shownNotices(): string[] {
  const counted = new Set<string>();
  for (const line of lines) {
    look(line);
    if (line.since !== null && performance.now() - line.since >= READ_MS) counted.add(line.id);
  }
  return [...counted];
}

/** Watches the line `ref` of the notice `id` while it stands on the page. */
export function useShown(id: string, ref: RefObject<HTMLElement | null>): void {
  useEffect(() => {
    if (!ref.current) return;
    const line: Line = { id, element: ref.current, since: null, looked: performance.now() };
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
  }, [id, ref]);
}
