// The conversation on the page, for the one place that tells of debug (DebugNotices.tsx): it stands
// above every page, the conversation somewhere below it, also beside an analysis or a mailbox.

import { useLayoutEffect, useSyncExternalStore } from "react";

interface Here {
  id: string | null;
  /** Opens the details, after the person switched debug on: they hold the number. */
  open: number;
}

let here: Here = { id: null, open: 0 };
const listeners = new Set<() => void>();

function set(next: Here): void {
  here = next;
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function useHere(): Here {
  return useSyncExternalStore(subscribe, () => here);
}

/** Called by the view of the conversation while it is on the page. */
export function useIsHere(conversationId: string): void {
  useLayoutEffect(() => {
    set({ ...here, id: conversationId });
    return () => {
      if (here.id === conversationId) set({ ...here, id: null });
    };
  }, [conversationId]);
}

export function openDetails(): void {
  set({ ...here, open: here.open + 1 });
}
