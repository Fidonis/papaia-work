// Which notices of debug are on the page right now. work-bff begins debug for an answer only when
// the message names its notice (`NOTICE_HEADER`), so nothing is recorded that a page did not
// announce: one that was opened before, or an older version of it, names none.

import { useLayoutEffect } from "react";

export const NOTICE_HEADER = "X-Papaia-Debug-Notice";

const onPage = new Map<string, number>();

export function shownNotices(): string[] {
  return [...onPage.keys()];
}

/** Counts the notice `id` as shown while the calling component is on the page. */
export function useShown(id: string): void {
  useLayoutEffect(() => {
    onPage.set(id, (onPage.get(id) ?? 0) + 1);
    return () => {
      const left = (onPage.get(id) ?? 1) - 1;
      if (left > 0) onPage.set(id, left);
      else onPage.delete(id);
    };
  }, [id]);
}
