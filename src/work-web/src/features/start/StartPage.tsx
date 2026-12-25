import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router";

import { useCatalogWidgets, useDashboard, useMe, useModels, useSettings } from "../../api/queries";
import type { CatalogWidgetInfo, Widget, WidgetType } from "../../api/types";
import { Button, Notice } from "../../frame/controls";
import { ConfirmDialog } from "../../frame/dialog";
import { Moment } from "../../frame/formats";
import { Icon } from "../../frame/Icon";
import { EmptyState, ErrorMessage } from "../../frame/states";
import { useI18n, type MessageKey } from "../../i18n";
import { highestClass } from "../../lib/dataClasses";
import { failureOf } from "../../lib/errors";
import { Composer } from "../chat/Composer";
import { currentModel, type Attachment } from "../chat/files";
import { MemoryChoice } from "../chat/MemoryChoice";
import { ModelSelect } from "../chat/ModelSelect";
import { ToolChips, ToolsMenu, useDraftTools } from "../tools/ToolsMenu";
import { useStartConversation } from "../chat/useStartConversation";
import { PresetChoice } from "../presets/PresetChoice";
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
  const { t } = useI18n();
  const me = useMe();
  const settings = useSettings();
  const { start, creating, error, unsent } = useStartConversation();
  const [model, setModel] = useState<string | null>(settings.default_model);
  const [preset, setPreset] = useState<{ text: string; nonce: number }>();
  const hero = useRef<HTMLDivElement>(null);
  const [today] = useState(() => new Date());
  // Servers chosen before the conversation exists; sent along when it is created.
  const tools = useDraftTools();
  const toolsOn = Boolean(me.data?.mcp);
  const [memory, setMemory] = useState(true);

  const models = useModels();
  const [attached, setAttached] = useState(0);
  // With a file the new conversation gets the class of files.
  const dataClass = attached ? highestClass([models.data?.text_class, models.data?.file_class]) : undefined;
  const chosen = currentModel(models.data, model);

  const partner = me.data?.partner_name ?? "papaia";
  const firstName = (me.data?.name ?? "").split(" ")[0] ?? "";

  const send = (text: string, files?: Attachment[]) => {
    const body: Record<string, unknown> = model ? { model } : {};
    // Named servers count as the person's own choice. Untouched, work-bff starts with their
    // defaults itself.
    if (toolsOn && tools.changed) {
      body.servers = tools.items;
      body.auto_tools = tools.auto;
    }
    if (!memory) body.memory = false;
    void start(body, model, text, files);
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
            onSend={send}
            onStop={() => undefined}
            autoFocus
            large
            preset={preset}
            sendOnEnter={settings.send_on_enter}
            files={me.data?.files}
            seesPictures={!models.data || Boolean(chosen && models.data.vision?.includes(chosen))}
            onFiles={setAttached}
            restore={unsent}
            dictation={me.data?.voice?.dictation ? { maxSeconds: me.data.voice.max_seconds } : undefined}
            toolbar={toolsOn ? <ToolsMenu selection={tools} model={model} dataClass={dataClass} /> : undefined}
            above={toolsOn ? <ToolChips selection={tools} dataClass={dataClass} /> : undefined}
            partner={<ModelSelect value={model} onChange={setModel} dataClass={dataClass} />}
          />
          <MemoryChoice on={memory} onChange={setMemory} disabled={creating} />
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
          <PresetChoice />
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
