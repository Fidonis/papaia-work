// Which notices of debug the person could read on this page. work-bff begins debug for an answer
// only when the message names its notice (`NOTICE_HEADER`), so nothing is recorded that a page did
// not announce: one that was opened before, or an older version of it, names none.

import { useEffect, type RefObject } from "react";

export const NOTICE_HEADER = "X-Papaia-Debug-Notice";

const onPage = new Map<string, number>();

export function shownNotices(): string[] {
  return [...onPage.keys()];
}

/**
 * Counts the notice `id` as shown from the moment its line `ref` was completely in view until the
 * line goes. Being in the document is not enough: it may be cut off or below the window. A browser
 * that cannot tell (without IntersectionObserver) counts none, and nothing is recorded then.
 */
export function useShown(id: string, ref: RefObject<HTMLElement | null>): void {
  useEffect(() => {
    const line = ref.current;
    if (!line || typeof IntersectionObserver === "undefined") return;
    let seen = false;
    const observer = new IntersectionObserver(
      (entries) => {
        if (seen || !entries.some((entry) => entry.isIntersecting && entry.intersectionRatio >= 0.99)) return;
        seen = true;
        observer.disconnect();
        onPage.set(id, (onPage.get(id) ?? 0) + 1);
      },
      { threshold: [0, 0.99, 1] },
    );
    observer.observe(line);
    return () => {
      observer.disconnect();
      if (!seen) return;
      const left = (onPage.get(id) ?? 1) - 1;
      if (left > 0) onPage.set(id, left);
      else onPage.delete(id);
    };
  }, [id, ref]);
}
