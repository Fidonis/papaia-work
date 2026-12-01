import { useQueryClient } from "@tanstack/react-query";
import {
  IconChartBar,
  IconCode,
  IconDownload,
  IconFileSpreadsheet,
  IconPencil,
  IconPin,
} from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type FormEvent } from "react";
import { Link, useParams } from "react-router";

import { ApiError, api } from "../../api/client";
import { keys, useAnalysis, useMe } from "../../api/queries";
import type { Analysis, AnalysisList, ViewSpec } from "../../api/types";
import { useI18n } from "../../i18n";
import {
  ChatLauncher,
  ChatPanelHead,
  ChatResizeHandle,
  mediaMatches,
  useChatPanel,
  useChatWidth,
} from "../chat/ChatPanel";
import { ConversationView } from "../chat/ConversationView";
import { CodeRenderersProvider, type CodeRenderers } from "../chat/Markdown";
import { ConversationModelSelect } from "../chat/ModelSelect";
import { useIsRunning } from "../chat/turns";
import { usePinAnalysis, type PinResult } from "../start/store";
import { AnalysisCanvas } from "./AnalysisCanvas";
import { parseViewSuggestion } from "./format";
import { ViewSuggestion } from "./ViewSuggestion";

// Beside the view where the screen has room; on a phone the conversation is opened on demand.
const ROOM = "(min-width: 768px)";

export function AnalysisPage() {
  const { id } = useParams<{ id: string }>();
  const { t, locale } = useI18n();
  const me = useMe();
  const queryClient = useQueryClient();
  const analysis = useAnalysis(id);
  const conversationId = analysis.data?.conversation_id;
  const busy = useIsRunning(conversationId ?? "");
  const [draft, setDraft] = useState<ViewSpec | null>(null);
  const [showQuery, setShowQuery] = useState(false);
  const [talking, setTalking] = useChatPanel("analysis", ROOM);
  const chatWidth = useChatWidth("analysis", 416);
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState("");
  // The outcome of pinning, for the analysis it was about.
  const [pinState, setPinState] = useState<{ id: string; result: PinResult | "failed" } | null>(null);
  const pin = usePinAnalysis();
  const latest = useRef(0);

  const partner = me.data?.partner_name ?? "papaia";
  const view = draft ?? analysis.data?.view;
  const pinned = pinState && pinState.id === id ? pinState.result : null;
  const heading = analysis.data?.title ?? "";

  useEffect(() => {
    if (heading) document.title = `${heading} · ${t("app.name")} ${t("app.area")}`;
  }, [heading, t]);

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
    const notFound = analysis.error instanceof ApiError && analysis.error.status === 404;
    return (
      <section className="chat empty-state">
        <IconChartBar size={32} aria-hidden />
        <p>{notFound ? t("analysis.notFound") : t("analysis.loadFailed")}</p>
        <Link className="btn" to="/analyses">
          {t("analysis.back")}
        </Link>
      </section>
    );
  }
  if (!analysis.data || !view || !conversationId) {
    return <section className="chat empty-state" aria-busy="true" />;
  }
  const data = analysis.data;

  const rename = async (event: FormEvent) => {
    event.preventDefault();
    setEditing(false);
    const value = title.trim();
    if (!value || value === data.title) return;
    store(await api<Analysis>(`/api/v1/analyses/${id}`, { method: "PATCH", body: { title: value } }));
  };

  const exportUrl = (scope: "view" | "rows") =>
    `/api/v1/analyses/${id}/export.csv?scope=${scope}&locale=${locale}`;

  return (
    <section className="analysis" aria-labelledby="analysis-title">
      <header className="chat-head">
        <IconChartBar size={18} aria-hidden className="muted" />
        {editing ? (
          <form className="title-edit" onSubmit={(event) => void rename(event)}>
            <label className="sr-only" htmlFor="analysis-rename">
              {t("analysis.renameLabel")}
            </label>
            <input
              id="analysis-rename"
              value={title}
              maxLength={200}
              autoFocus
              onChange={(event) => setTitle(event.target.value)}
              onBlur={(event) => void rename(event)}
              onKeyDown={(event) => {
                if (event.key === "Escape") setEditing(false);
              }}
            />
          </form>
        ) : (
          <>
            <h1 id="analysis-title" className="ellipsis">
              {data.title}
            </h1>
            <button
              type="button"
              className="icon-btn sm"
              aria-label={t("analysis.rename")}
              title={t("analysis.rename")}
              onClick={() => {
                setTitle(data.title);
                setEditing(true);
              }}
            >
              <IconPencil size={15} aria-hidden />
            </button>
          </>
        )}
        <span className="tag subtle hide-narrow" title={data.source_name}>
          <IconFileSpreadsheet size={12} aria-hidden />
          <span className="ellipsis">{data.source_name}</span>
        </span>
      </header>
      <div className="analysis-split" data-conv={talking ? "open" : "closed"}>
        <section className="canvas" aria-label={t("analysis.paneView")}>
          <div className="canvas-bar">
            <IconChartBar size={16} aria-hidden />
            <b>{t("analysis.module")}</b>
            <span className="tag subtle">{t("analysis.ownFile")}</span>
            <span className="spacer" />
            <button
              type="button"
              className="btn ghost xs"
              aria-pressed={showQuery}
              onClick={() => setShowQuery((value) => !value)}
            >
              <IconCode size={14} aria-hidden />
              {showQuery ? t("analysis.hideQuery") : t("analysis.showQuery")}
            </button>
            <button
              type="button"
              className="btn ghost xs"
              onClick={() => {
                setPinState(null);
                pin(id).then(
                  (result) => setPinState({ id, result }),
                  () => setPinState({ id, result: "failed" }),
                );
              }}
            >
              <IconPin size={14} aria-hidden />
              {t("analysis.pin")}
            </button>
            {pinned ? (
              <span className="pin-note" role="status">
                {t(
                  pinned === "pinned"
                    ? "analysis.pinned"
                    : pinned === "already"
                      ? "analysis.alreadyPinned"
                      : pinned === "full"
                        ? "analysis.pinFull"
                        : "analysis.pinFailed",
                )}
              </span>
            ) : null}
            <details className="menu">
              <summary className="btn ghost xs">
                <IconDownload size={14} aria-hidden />
                {t("analysis.export")}
              </summary>
              <div className="menu-list">
                <a href={exportUrl("view")} download>
                  {t("analysis.exportView")}
                </a>
                <a href={exportUrl("rows")} download>
                  {t("analysis.exportRows")}
                </a>
              </div>
            </details>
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
            style={{ "--chat-w": `${chatWidth.width}px` } as CSSProperties}
          >
            <ChatResizeHandle size={chatWidth} />
            <ChatPanelHead id="analysis-conv-title" onClose={() => setTalking(false)}>
              <ConversationModelSelect conversationId={conversationId} disabled={busy} />
            </ChatPanelHead>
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
