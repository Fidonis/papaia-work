import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";

import { api } from "../../api/client";
import {
  keys,
  useCatalogWidgets,
  useDashboard,
  useMe,
  useModels,
  useSettings,
  withConversation,
} from "../../api/queries";
import type {
  CatalogWidgetInfo,
  Conversation,
  ConversationList,
  ConversationSummary,
  Widget,
  WidgetType,
} from "../../api/types";
import { announced } from "../../frame/bridge";
import { Button, Notice } from "../../frame/controls";
import { ConfirmDialog } from "../../frame/dialog";
import { Moment } from "../../frame/formats";
import { Icon } from "../../frame/Icon";
import { EmptyState, ErrorMessage } from "../../frame/states";
import { useI18n, type MessageKey } from "../../i18n";
import { highestClass } from "../../lib/dataClasses";
import { failureOf, type Failure } from "../../lib/errors";
import { Composer } from "../chat/Composer";
import { currentModel, type Attachment } from "../chat/files";
import { ModelSelect } from "../chat/ModelSelect";
import { ToolChips, ToolsMenu, useDraftTools } from "../tools/ToolsMenu";
import { useTurns, type Draft } from "../chat/turns";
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
  const [unsent, setUnsent] = useState<Draft | null>(null);
  const hero = useRef<HTMLDivElement>(null);
  const [today] = useState(() => new Date());
  // Servers chosen before the conversation exists; sent along when it is created.
  const tools = useDraftTools();
  const toolsOn = Boolean(me.data?.mcp);

  const models = useModels();
  const [attached, setAttached] = useState(0);
  // With a file the new conversation gets the class of files.
  const dataClass = attached ? highestClass([models.data?.text_class, models.data?.file_class]) : undefined;
  const chosen = currentModel(models.data, model);

  const partner = me.data?.partner_name ?? "papaia";
  const firstName = (me.data?.name ?? "").split(" ")[0] ?? "";

  const send = async (text: string, files?: Attachment[]) => {
    setCreating(true);
    setError(null);
    try {
      const body: Record<string, unknown> = model ? { model } : {};
      // Without the list, work-bff starts the conversation with the defaults itself.
      if (toolsOn && !tools.pending) body.servers = tools.items;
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
      void turns.start({ conversationId: created.id, content: text, files, model, locale });
      void navigate(`/c/${created.id}`, { state: announced(t("panel.created")) });
    } catch (err) {
      setError(failureOf(err));
      // Nothing was sent: the message and its files go back to the composer.
      if (files?.length) setUnsent({ nonce: Date.now(), text, files });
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
          <p className="eyebrow">
            <Moment value={today} kind="due" show="date" />
          </p>
          <h2 id="start-title" className="hello">
            {t(greetingKey(new Date().getHours()), { name: firstName })}
          </h2>
          <p className="pk-lead">{t("start.lead", { partner })}</p>
          <Composer
            partnerName={partner}
            busy={creating}
            onSend={(text, files) => void send(text, files)}
            onStop={() => undefined}
            autoFocus
            large
            preset={preset}
            sendOnEnter={settings.send_on_enter}
            files={me.data?.files}
            seesPictures={!models.data || Boolean(chosen && models.data.vision?.includes(chosen))}
            onFiles={setAttached}
            restore={unsent}
            toolbar={toolsOn ? <ToolsMenu selection={tools} model={model} dataClass={dataClass} /> : undefined}
            above={toolsOn ? <ToolChips selection={tools} dataClass={dataClass} /> : undefined}
            partner={<ModelSelect value={model} onChange={setModel} dataClass={dataClass} />}
          />
          {error ? <ErrorMessage failure={error} /> : null}
          <div className="start-row">
            <div className="pk-cluster">
              {SUGGESTIONS.map((key) => (
                <Button key={key} size="sm" onClick={() => setPreset({ text: t(key), nonce: Date.now() })}>
                  {t(key)}
                </Button>
              ))}
              <Link to="/analyses" className="pk-btn" data-pk-variant="secondary" data-pk-size="sm">
                <Icon name="chart-column" />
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
  const offered = useCatalogWidgets(catalog);
  const [resetting, setResetting] = useState(false);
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
    setResetting(false);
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

  const place = (widget: Widget) => {
    setDraft([...widgets, widget]);
    setCatalog(false);
    setAdded(widget.id);
  };

  const add = (type: WidgetType) => {
    const widget = createWidget(type, widgets);
    place(widget);
    // An analysis widget is useless until one is chosen.
    if (type === "analysis") setConfiguring(widget.id);
  };

  const addOffered = (info: CatalogWidgetInfo) =>
    place(createWidget("catalog", widgets, { entry: info.entry, widget_id: info.widget_id }));

  if (dashboard.isError && !editing) {
    return <ErrorMessage failure={failureOf(dashboard.error)} onRetry={() => void dashboard.refetch()} />;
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
            <Button icon="plus" size="sm" onClick={() => setCatalog(true)}>
              {t("dash.add")}
            </Button>
            <Button icon="arrow-up-to-line" variant="ghost" size="sm" onClick={() => setDraft(compact(widgets))}>
              {t("dash.compact")}
            </Button>
            <Button icon="rotate-ccw" variant="ghost" size="sm" disabled={saving} onClick={() => setResetting(true)}>
              {t("dash.reset")}
            </Button>
            <span className="spacer" />
            <Button
              size="sm"
              disabled={saving}
              onClick={() => {
                setDraft(null);
                setFailed(false);
              }}
            >
              {t("dash.cancel")}
            </Button>
            <Button icon="check" variant="primary" size="sm" disabled={saving} onClick={() => void finish()}>
              {saving ? t("dash.saving") : t("dash.done")}
            </Button>
          </>
        ) : (
          <>
            <span className="spacer" />
            {stacked ? (
              <small className="muted">{t("dash.narrow")}</small>
            ) : (
              <Button
                icon="layout-dashboard"
                variant="ghost"
                size="sm"
                disabled={!dashboard.data}
                onClick={() => {
                  setFailed(false);
                  setDraft(widgets);
                }}
              >
                {t("dash.customize")}
              </Button>
            )}
          </>
        )}
      </div>
      {failed ? (
        <Notice tone="error">{t("dash.saveFailed")}</Notice>
      ) : null}
      {dashboard.isSuccess && widgets.length === 0 && !editing ? (
        <EmptyState icon="layout-dashboard">{t("dash.empty")}</EmptyState>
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
      {resetting ? (
        <ConfirmDialog
          id="work-dash-reset"
          title={t("dash.resetTitle")}
          text={t("dash.resetText")}
          confirm={t("dash.reset")}
          busy={saving}
          onCancel={() => setResetting(false)}
          onConfirm={() => void restore()}
        />
      ) : null}
      {catalog ? (
        <WidgetCatalog
          mail={mail}
          full={widgets.length >= MAX_WIDGETS}
          offered={offered.data?.items}
          onAdd={add}
          onAddOffered={addOffered}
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
