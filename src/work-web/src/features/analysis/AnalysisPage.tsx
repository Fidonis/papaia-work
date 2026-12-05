import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useMemo, useRef, useState } from "react";
import { useParams } from "react-router";

import { ApiError, api } from "../../api/client";
import { failureOf } from "../../lib/errors";
import { keys, useAnalysis, useMe } from "../../api/queries";
import type { Analysis, AnalysisList, ViewSpec } from "../../api/types";
import { Badge, Button } from "../../frame/controls";
import { Icon } from "../../frame/Icon";
import { NotFound } from "../../frame/parts";
import { ErrorMessage, Loading } from "../../frame/states";
import { useToast } from "../../frame/toasts";
import { useI18n } from "../../i18n";
import {
  ChatLauncher,
  ChatPanelHead,
  chatRem,
  ChatResizeHandle,
  mediaMatches,
  useChatPanel,
  useChatWidth,
} from "../chat/ChatPanel";
import { ConversationView } from "../chat/ConversationView";
import { CodeRenderersProvider, type CodeRenderers } from "../chat/Markdown";
import { useFrameTitle } from "../../frame/FrameBridge";
import { useIsRunning } from "../chat/turns";
import { usePinAnalysis } from "../start/store";
import { AnalysisCanvas } from "./AnalysisCanvas";
import { parseViewSuggestion } from "./format";
import { ViewSuggestion } from "./ViewSuggestion";

// Beside the view where the screen has room; on a phone the conversation is opened on demand.
const ROOM = "(min-width: 768px)";

export function AnalysisPage() {
  const { id } = useParams<{ id: string }>();
  const { t } = useI18n();
  const me = useMe();
  const queryClient = useQueryClient();
  const analysis = useAnalysis(id);
  const conversationId = analysis.data?.conversation_id;
  const busy = useIsRunning(conversationId ?? "");
  const [draft, setDraft] = useState<ViewSpec | null>(null);
  const [showQuery, setShowQuery] = useState(false);
  const [talking, setTalking] = useChatPanel("analysis", ROOM);
  const chatWidth = useChatWidth("analysis", 416);
  const pin = usePinAnalysis();
  const toast = useToast();
  const latest = useRef(0);

  const partner = me.data?.partner_name ?? "papaia";
  const view = draft ?? analysis.data?.view;
  useFrameTitle(analysis.data?.title);

  const store = useCallback(
    (updated: Analysis) => {
      queryClient.setQueryData<Analysis>(keys.analysis(updated.id), updated);
      queryClient.setQueryData<AnalysisList>(keys.analyses, (list) =>
        list
          ? { items: list.items.map((a) => (a.id === updated.id ? { ...a, ...updated } : a)) }
          : list,
      );
    },
    [queryClient],
  );

  const applyView = useCallback(
    async (next: ViewSpec) => {
      if (!id) return;
      const request = ++latest.current;
      setDraft(next);
      try {
        const updated = await api<Analysis>(`/api/v1/analyses/${id}`, {
          method: "PATCH",
          body: { view: next },
        });
        if (request !== latest.current) return; // a newer change is on its way
        store(updated);
        setDraft(null);
      } catch {
        if (request === latest.current) setDraft(null);
      }
    },
    [id, store],
  );

  const columns = analysis.data?.columns;
  const renderers = useMemo<CodeRenderers>(
    () => ({
      "papaia-view": (text) => {
        if (!columns || !view) return null;
        const suggested = parseViewSuggestion(text, columns);
        return suggested ? (
          <ViewSuggestion
            view={suggested}
            current={view}
            onApply={(next) => {
              void applyView(next);
              // On a phone the view is hidden behind the conversation: show it.
              if (!mediaMatches(ROOM)) setTalking(false, false);
            }}
          />
        ) : null;
      },
    }),
    [columns, view, applyView, setTalking],
  );

  if (!id) return null;

  if (analysis.isError) {
    const failure = failureOf(analysis.error);
    if (analysis.error instanceof ApiError && analysis.error.status === 404) {
      return <NotFound correlationId={failure.correlationId} />;
    }
    return <ErrorMessage failure={failure} onRetry={() => void analysis.refetch()} />;
  }
  if (!analysis.data || !view || !conversationId) return <Loading />;
  const data = analysis.data;

  return (
    <section className="analysis" aria-label={data.title}>
      <div className="analysis-split" data-conv={talking ? "open" : "closed"}>
        <section className="canvas" aria-label={t("analysis.paneView")}>
          <div className="canvas-bar">
            <Icon name="chart-column" size="sm" />
            <b>{t("analysis.module")}</b>
            <Badge>{t("analysis.ownFile")}</Badge>
            <Badge icon="file-spreadsheet" className="hide-narrow" title={data.source_name}>
              <span className="ellipsis">{data.source_name}</span>
            </Badge>
            <span className="spacer" />
            <Button
              icon="code"
              variant="ghost"
              size="sm"
              aria-pressed={showQuery}
              onClick={() => setShowQuery((value) => !value)}
            >
              {showQuery ? t("analysis.hideQuery") : t("analysis.showQuery")}
            </Button>
            <Button
              icon="pin"
              variant="ghost"
              size="sm"
              onClick={() => {
                pin(id).then(
                  (result) =>
                    result === "pinned"
                      ? toast("success", t("analysis.pinned"))
                      : result === "already"
                        ? toast("info", t("analysis.alreadyPinned"))
                        : toast("warning", t("analysis.pinFull")),
                  () => toast("error", t("analysis.pinFailed")),
                );
              }}
            >
              {t("analysis.pin")}
            </Button>
          </div>
          <AnalysisCanvas
            analysis={data}
            view={view}
            pending={draft !== null}
            showQuery={showQuery}
            onCloseQuery={() => setShowQuery(false)}
            onView={(next) => void applyView(next)}
          />
        </section>
        {talking ? (
          <section
            className="analysis-conv"
            id="analysis-conv"
            aria-labelledby="analysis-conv-title"
            data-chat-w={chatRem(chatWidth)}
          >
            <ChatResizeHandle size={chatWidth} />
            <ChatPanelHead id="analysis-conv-title" onClose={() => setTalking(false)} />
            <CodeRenderersProvider value={renderers}>
              <ConversationView
                conversationId={conversationId}
                compact
                tools
                empty={<p className="muted">{t("analysis.convEmpty", { partner })}</p>}
                suggestions={[t("analysis.suggest.1"), t("analysis.suggest.2"), t("analysis.suggest.3")]}
              />
            </CodeRenderersProvider>
          </section>
        ) : null}
      </div>
      {talking ? null : <ChatLauncher controls="analysis-conv" busy={busy} onOpen={() => setTalking(true)} />}
    </section>
  );
}
