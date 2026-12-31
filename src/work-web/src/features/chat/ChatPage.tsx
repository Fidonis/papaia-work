import { useEffect, useMemo, useRef } from "react";
import { useLocation, useParams } from "react-router";

import { ApiError } from "../../api/client";
import { useConversation, useFrame } from "../../api/queries";
import { useFrameTitle } from "../../frame/FrameBridge";
import { NotFound } from "../../frame/parts";
import { openSidePanel, SIDE_BY_SIDE, Split, SplitMain } from "../../frame/side-panel";
import { ErrorMessage } from "../../frame/states";
import { failureOf } from "../../lib/errors";
import { latestPage } from "../../lib/htmlPages";
import { PREVIEW_PANEL, PreviewPanel } from "../preview/PreviewPanel";
import { mediaMatches } from "./ChatPanel";
import { ConversationView, merge } from "./ConversationView";
import { useLiveTurn } from "./turns";

/** The page of HTML of the newest answer that has one. A new one that was just written opens
 * the panel, where there is room beside the conversation. */
function usePage(id: string | undefined, stored: Parameters<typeof merge>[0] | undefined) {
  const live = useLiveTurn(id ?? "");
  const page = useMemo(() => latestPage(merge(stored ?? [], live)), [stored, live]);
  const writing = Boolean(live);
  const shown = useRef<{ conversation: string | undefined; html: string | null }>({ conversation: id, html: null });
  const html = page?.html ?? null;
  useEffect(() => {
    const before = shown.current;
    shown.current = { conversation: id, html };
    const fresh = before.conversation === id && html !== null && html !== before.html && writing;
    if (fresh && mediaMatches(SIDE_BY_SIDE)) openSidePanel(PREVIEW_PANEL);
  }, [id, html, writing]);
  return page;
}

/** One conversation. Its title stands in the frame's page header; the choice of the
 * conversation partner (the model) in the composer. */
export function ChatPage() {
  const { id } = useParams<{ id: string }>();
  // A result of the search names the message behind "#" (ConversationSearch.tsx).
  const { hash } = useLocation();
  const frame = useFrame();
  const conversation = useConversation(id);

  const data = conversation.data;
  useFrameTitle(data ? data.title || frame.data?.untitled : undefined);
  const page = usePage(id, data?.messages);

  if (!id) return null;

  if (conversation.isError) {
    const failure = failureOf(conversation.error);
    if (conversation.error instanceof ApiError && conversation.error.status === 404) {
      return <NotFound correlationId={failure.correlationId} />;
    }
    return <ErrorMessage failure={failure} onRetry={() => void conversation.refetch()} />;
  }

  // The split stands from the start, so that a page that appears beside the conversation leaves
  // the conversation, and what is being typed, as it is.
  return (
    <Split area="preview" className="chat-split">
      <SplitMain>
        <section className="chat">
          <ConversationView conversationId={id} tools found={hash.startsWith("#m-") ? hash.slice(3) : undefined} />
        </section>
      </SplitMain>
      {page ? <PreviewPanel html={page.html} /> : null}
    </Split>
  );
}
