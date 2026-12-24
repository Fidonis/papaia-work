// The vectors of attached files are made in the background (work-bff, `files/index.py`). While one
// of them is still waiting and the file search is on, the conversation is read again now and then,
// so the progress shown with the file moves.

import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";

import { keys } from "../../api/queries";
import type { Message } from "../../api/types";

export const REFRESH_MS = 3000;

export function useIndexingRefresh(conversationId: string, searching: boolean, messages: Message[] | undefined) {
  const queryClient = useQueryClient();
  const waiting =
    searching && Boolean(messages?.some((message) => message.files?.some((file) => file.search?.state === "pending")));
  useEffect(() => {
    if (!waiting) return;
    const timer = window.setInterval(() => {
      void queryClient.invalidateQueries({ queryKey: keys.conversation(conversationId), exact: true });
    }, REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [waiting, conversationId, queryClient]);
}
