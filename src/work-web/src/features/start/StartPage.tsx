import { useQueryClient } from "@tanstack/react-query";
import {
  IconAlertTriangle,
  IconArrowAutofitUp,
  IconChartBar,
  IconCheck,
  IconLayoutDashboard,
  IconPlus,
  IconRestore,
} from "@tabler/icons-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";

import { api } from "../../api/client";
import { keys, useDashboard, useMe, useSettings, withConversation } from "../../api/queries";
import type { Conversation, ConversationList, ConversationSummary, Widget, WidgetType } from "../../api/types";
import { announced } from "../../frame/bridge";
import { useI18n, type MessageKey } from "../../i18n";
import { ErrorText, failureOf, type Failure } from "../../lib/errors";
import { Composer } from "../chat/Composer";
import { ModelSelect } from "../chat/ModelSelect";
import { ToolChips, ToolsMenu, useDraftTools } from "../tools/ToolsMenu";
import { useTurns } from "../chat/turns";
import { DashboardGrid } from "./DashboardGrid";
import { MAX_WIDGETS, compact } from "./grid";
import { createWidget } from "./kinds";
import { StartProvider } from "./parts";
import { useResetDashboard, useSaveDashboard } from "./store";
import { WidgetCatalog } from "./WidgetCatalog";
import { WidgetSettings } from "./WidgetSettings";

function greetingKey(hour: number): MessageKey {
  if (hour < 11) return "start.morning";
  if (hour < 18) return "start.day";
  return "start.evening";
}

const SUGGESTIONS: MessageKey[] = ["start.suggest.1", "start.suggest.2", "start.suggest.3"];

export function StartPage() {
  const { t, locale } = useI18n();
  const me = useMe();
  const settings = useSettings();
  const turns = useTurns();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [model, setModel] = useState<string | null>(settings.default_model);
  const [preset, setPreset] = useState<{ text: string; nonce: number }>();
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<Failure | null>(null);
  const hero = useRef<HTMLDivElement>(null);
  // Servers chosen before the conversation exists; sent along when it is created.
  const tools = useDraftTools();
  const toolsOn = Boolean(me.data?.mcp);

  const partner = me.data?.partner_name ?? "papaia";
  const firstName = (me.data?.name ?? "").split(" ")[0] ?? "";


  const send = async (text: string) => {
    setCreating(true);
    setError(null);
    try {
      const body: Record<string, unknown> = model ? { model } : {};
      if (toolsOn) body.servers = tools.items;
      const created = await api<ConversationSummary>("/api/v1/conversations", {
        method: "POST",
        body,
      });
      queryClient.setQueryData<Conversation>(keys.conversation(created.id), {
        ...created,
        messages: [],
      });
      // The panel shows the new conversation at once; the list comes again from work-bff.
      queryClient.setQueryData<ConversationList>(keys.conversations, (list) => withConversation(list, created, true));
      void queryClient.invalidateQueries({ queryKey: keys.conversations });
      void turns.start({ conversationId: created.id, content: text, model, locale });
      void navigate(`/c/${created.id}`, { state: announced(t("panel.created")) });
    } catch (err) {
      setError(failureOf(err));
    } finally {
      setCreating(false);
    }
  };

  const focusComposer = useCallback(() => {
    const area = hero.current?.querySelector("textarea");
    area?.scrollIntoView?.({ block: "center" });
    area?.focus();
  }, []);

  return (
    <section className="start" aria-labelledby="start-title">
      <div className="start-inner wide">
        <div className="start-hero" ref={hero}>
          <p className="eyebrow">{new Intl.DateTimeFormat(locale, { dateStyle: "full" }).format(new Date())}</p>
          <h2 id="start-title" className="hello">
            {t(greetingKey(new Date().getHours()), { name: firstName })}
          </h2>
          <p className="lead">{t("start.lead", { partner })}</p>
          <Composer
            partnerName={partner}
            busy={creating}
            onSend={(text) => void send(text)}
            onStop={() => undefined}
            autoFocus
            large
            preset={preset}
            sendOnEnter={settings.send_on_enter}
            toolbar={toolsOn ? <ToolsMenu selection={tools} model={model} /> : undefined}
            above={toolsOn ? <ToolChips selection={tools} /> : undefined}
            partner={<ModelSelect value={model} onChange={setModel} />}
          />
          {error ? (
            <p className="alert error" role="alert">
              <IconAlertTriangle size={16} aria-hidden />
              <ErrorText failure={error} />
            </p>
          ) : null}
          <div className="start-row">
            <div className="chips">
              {SUGGESTIONS.map((key) => (
                <button
                  key={key}
                  type="button"
                  className="chip"
                  onClick={() => setPreset({ text: t(key), nonce: Date.now() })}
                >
                  {t(key)}
                </button>
              ))}
              <Link to="/analyses" className="chip chip-link">
                <IconChartBar size={14} aria-hidden />
                {t("start.analyse")}
              </Link>
            </div>
          </div>
        </div>
        <StartProvider value={{ focusComposer }}>
          <Dashboard mail={Boolean(me.data?.mail.enabled)} />
        </StartProvider>
      </div>
    </section>
  );
}

/** The configurable part of the start page: widgets on a grid, edited in place. */
function Dashboard({ mail }: { mail: boolean }) {
  const { t } = useI18n();
  const dashboard = useDashboard();
  const save = useSaveDashboard();
  const reset = useResetDashboard();
  // A draft while the page is edited; null otherwise.
  const [draft, setDraft] = useState<Widget[] | null>(null);
  const [configuring, setConfiguring] = useState<string | null>(null);
  const [catalog, setCatalog] = useState(false);
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState(false);
  const [stacked, setStacked] = useState(false);
  const [added, setAdded] = useState<string | null>(null);

  const editing = draft !== null;
  const widgets = draft ?? dashboard.data?.widgets ?? [];
  const configured = configuring ? widgets.find((w) => w.id === configuring) : undefined;

  // A new widget may land below the fold: bring it into view.
  useEffect(() => {
    if (!added) return;
    document.getElementById(`widget-${added}-title`)?.scrollIntoView?.({ block: "nearest" });
  }, [added]);

  const persist = async (next: Widget[]) => {
    setFailed(false);
    try {
      await save(next);
    } catch {
      setFailed(true);
    }
  };

  const changeWidget = (id: string, patch: Partial<Widget>) => {
    const next = widgets.map((w) => (w.id === id ? ({ ...w, ...patch } as Widget) : w));
    if (editing) setDraft(next);
    else void persist(next);
  };

  const finish = async () => {
    if (!draft) return;
    setSaving(true);
    setFailed(false);
    try {
      await save(draft);
      setDraft(null);
    } catch {
      setFailed(true);
    } finally {
      setSaving(false);
    }
  };

  const restore = async () => {
    if (!window.confirm(t("dash.resetConfirm"))) return;
    setSaving(true);
    setFailed(false);
    try {
      await reset();
      setDraft(null);
    } catch {
      setFailed(true);
    } finally {
      setSaving(false);
    }
  };

  const add = (type: WidgetType) => {
    const widget = createWidget(type, widgets);
    setDraft([...widgets, widget]);
    setCatalog(false);
    setAdded(widget.id);
    // An analysis widget is useless until one is chosen.
    if (type === "analysis") setConfiguring(widget.id);
  };

  if (dashboard.isError && !editing) {
    return (
      <p className="alert error" role="alert">
        <IconAlertTriangle size={16} aria-hidden />
        <span>{t("dash.loadFailed")}</span>
        <button type="button" className="btn xs" onClick={() => void dashboard.refetch()}>
          {t("app.retry")}
        </button>
      </p>
    );
  }

  return (
    <div className="dashboard" aria-busy={dashboard.isPending}>
      <div className={editing ? "dash-bar editing" : "dash-bar"} role={editing ? "toolbar" : undefined} aria-label={editing ? t("dash.editing") : undefined}>
        {editing ? (
          <>
            <span className="dash-bar-text">
              <b>{t("dash.editing")}</b>
              <small>{t("dash.editHint")}</small>
            </span>
            <button type="button" className="btn xs" onClick={() => setCatalog(true)}>
              <IconPlus size={14} aria-hidden />
              {t("dash.add")}
            </button>
            <button type="button" className="btn ghost xs" onClick={() => setDraft(compact(widgets))}>
              <IconArrowAutofitUp size={14} aria-hidden />
              {t("dash.compact")}
            </button>
            <button type="button" className="btn ghost xs" disabled={saving} onClick={() => void restore()}>
              <IconRestore size={14} aria-hidden />
              {t("dash.reset")}
            </button>
            <span className="spacer" />
            <button
              type="button"
              className="btn xs"
              disabled={saving}
              onClick={() => {
                setDraft(null);
                setFailed(false);
              }}
            >
              {t("dash.cancel")}
            </button>
            <button type="button" className="btn primary xs" disabled={saving} onClick={() => void finish()}>
              <IconCheck size={14} aria-hidden />
              {saving ? t("dash.saving") : t("dash.done")}
            </button>
          </>
        ) : (
          <>
            <span className="spacer" />
            {stacked ? (
              <small className="muted">{t("dash.narrow")}</small>
            ) : (
              <button
                type="button"
                className="btn ghost xs"
                disabled={!dashboard.data}
                onClick={() => {
                  setFailed(false);
                  setDraft(widgets);
                }}
              >
                <IconLayoutDashboard size={14} aria-hidden />
                {t("dash.customize")}
              </button>
            )}
          </>
        )}
      </div>
      {failed ? (
        <p className="alert error" role="alert">
          <IconAlertTriangle size={16} aria-hidden />
          <span>{t("dash.saveFailed")}</span>
        </p>
      ) : null}
      {dashboard.isSuccess && widgets.length === 0 && !editing ? (
        <p className="card dash-empty">{t("dash.empty")}</p>
      ) : null}
      {widgets.length > 0 || editing ? (
        <DashboardGrid
          widgets={widgets}
          editing={editing}
          onLayout={setDraft}
          onWidgetChange={changeWidget}
          onRemove={(id) => setDraft(widgets.filter((w) => w.id !== id))}
          onConfigure={setConfiguring}
          onStacked={setStacked}
        />
      ) : null}
      {catalog ? (
        <WidgetCatalog
          mail={mail}
          full={widgets.length >= MAX_WIDGETS}
          onAdd={add}
          onClose={() => setCatalog(false)}
        />
      ) : null}
      {configured ? (
        <WidgetSettings
          key={configured.id}
          widget={configured}
          onSave={(updated) => {
            changeWidget(updated.id, updated);
            setConfiguring(null);
          }}
          onClose={() => setConfiguring(null)}
        />
      ) : null}
    </div>
  );
}
