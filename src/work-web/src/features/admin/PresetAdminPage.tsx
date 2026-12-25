// One preset in the administration: its content in both languages, who sees it, its release,
// and what a new version of its source would change.

import { useQueryClient } from "@tanstack/react-query";
import { useRef, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { api, ApiError } from "../../api/client";
import { keys, useAdminPreset, useMe, useModelName, usePresetOptions } from "../../api/queries";
import type { AdminPreset, Localized, PresetContent, PresetOptions } from "../../api/types";
import { Button, Check, Field, Notice } from "../../frame/controls";
import { useFrameTitle } from "../../frame/FrameBridge";
import { NoAccessPage, NotFound } from "../../frame/parts";
import { ErrorMessage, Loading } from "../../frame/states";
import { useToast } from "../../frame/toasts";
import { useI18n, type MessageKey } from "../../i18n";
import { failureOf, type Failure } from "../../lib/errors";
import { localized } from "../presets/localized";
import { PresetState, useSourceText } from "./PresetsAdminPage";

const LANGUAGES = ["de", "en"] as const;
type Language = (typeof LANGUAGES)[number];

interface Form {
  title: Record<Language, string>;
  description: Record<Language, string>;
  instructions: Record<Language, string>;
  examples: Record<Language, string>;
  tools: string[];
  model: string;
  roles: string;
}

function texts(value: Localized = {}): Record<Language, string> {
  return { de: value.de ?? "", en: value.en ?? "" };
}

function formOf(preset: AdminPreset | null): Form {
  const content = preset?.content;
  return {
    title: texts(content?.title),
    description: texts(content?.description),
    instructions: texts(content?.instructions),
    examples: {
      de: (content?.examples.de ?? []).join("\n"),
      en: (content?.examples.en ?? []).join("\n"),
    },
    tools: content?.tools ?? [],
    model: content?.model ?? "",
    roles: (preset?.roles ?? []).join(", "),
  };
}

const filled = (value: Record<Language, string>) =>
  Object.fromEntries(LANGUAGES.filter((l) => value[l].trim()).map((l) => [l, value[l].trim()]));

const lines = (value: string) =>
  value
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);

function bodyOf(form: Form): { content: PresetContent; roles: string[] } {
  return {
    content: {
      title: filled(form.title),
      description: filled(form.description),
      instructions: filled(form.instructions),
      tools: form.tools,
      model: form.model || null,
      examples: Object.fromEntries(
        LANGUAGES.map((l) => [l, lines(form.examples[l])] as const).filter(([, list]) => list.length),
      ),
    },
    roles: form.roles
      .split(",")
      .map((role) => role.trim())
      .filter(Boolean),
  };
}

export function PresetAdminPage() {
  const { id = "" } = useParams<{ id: string }>();
  const { t, locale } = useI18n();
  const me = useMe();
  const admin = Boolean(me.data?.admin);
  const creating = id === "new";
  const preset = useAdminPreset(admin && !creating ? id : undefined);
  const options = usePresetOptions(admin);
  useFrameTitle(
    creating ? t("presets.admin.new") : preset.data ? localized(preset.data.content.title, locale) : undefined,
  );

  if (!admin) return <NoAccessPage />;
  const failed = options.isError ? options.error : preset.isError ? preset.error : null;
  if (failed) {
    const failure = failureOf(failed);
    if (failed instanceof ApiError && failed.status === 404) return <NotFound correlationId={failure.correlationId} />;
    return <ErrorMessage failure={failure} onRetry={() => void Promise.all([options.refetch(), preset.refetch()])} />;
  }
  const data = creating ? null : preset.data;
  if (!options.data || data === undefined) return <Loading />;
  return <Editor key={data?.id ?? "new"} preset={data} options={options.data} />;
}

function Editor({ preset, options }: { preset: AdminPreset | null; options: PresetOptions }) {
  const { t } = useI18n();
  const nameOf = useModelName();
  const source = useSourceText();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const toast = useToast();
  const [form, setForm] = useState<Form>(() => formOf(preset));
  // Another version (saved, or taken over from the source) fills the form again, without
  // remounting it: the keyboard focus stays.
  const [shown, setShown] = useState(preset?.revision);
  if (preset && preset.revision !== shown) {
    setShown(preset.revision);
    setForm(formOf(preset));
  }
  const actions = useRef<HTMLDivElement>(null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);

  const send = async (path: string, method: string, body: unknown) => {
    setBusy(true);
    setFailure(null);
    try {
      const next = await api<AdminPreset>(`/api/v1/admin/presets${path}`, { method, body });
      queryClient.setQueryData(keys.adminPreset(next.id), next);
      // Not the preset just written: what the answer says is current.
      void queryClient.invalidateQueries({ queryKey: keys.adminPresets, exact: true });
      void queryClient.invalidateQueries({ queryKey: keys.presets });
      toast("success", t("presets.saved"));
      return next;
    } catch (error) {
      setFailure(failureOf(error));
      return null;
    } finally {
      setBusy(false);
    }
  };

  const path = preset ? `/${encodeURIComponent(preset.id)}` : "";
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const body = bodyOf(form);
    const next = await send(path, preset ? "PUT" : "POST", preset ? { ...body, revision: preset.revision } : body);
    if (next && !preset) void navigate(`/admin/presets/${next.id}`, { replace: true });
  };

  const set = <K extends keyof Form>(key: K, value: Form[K]) => setForm((f) => ({ ...f, [key]: value }));
  const language = (l: Language) => t(`presets.lang.${l}` as MessageKey);
  const inBoth = (
    key: "title" | "description" | "instructions" | "examples",
    rows: number,
    maxLength: number | undefined,
    hint?: string,
  ) =>
    LANGUAGES.map((l) => (
      <Field
        key={`${key}-${l}`}
        label={t(`presets.f.${key}` as MessageKey, { language: language(l) })}
        hint={hint}
        className={rows > 1 ? "wide" : undefined}
      >
        {(control) => {
          const props = {
            ...control,
            lang: l,
            maxLength,
            value: form[key][l],
            onChange: (e: { target: { value: string } }) => set(key, { ...form[key], [l]: e.target.value }),
          };
          return rows > 1 ? <textarea {...props} rows={rows} /> : <input {...props} />;
        }}
      </Field>
    ));

  // A tool or model the preset names and the workplace does not have stays until unticked.
  const known = new Set(options.tools.map((tool) => tool.ref));
  const gone = (preset?.content.tools ?? []).filter((ref) => !known.has(ref));
  const tools = [
    ...options.tools.map((tool) => ({ ref: tool.ref, label: tool.title })),
    ...gone.map((ref) => ({ ref, label: t("presets.f.toolGone", { ref }) })),
  ];
  const models = [...new Set([...options.models, ...(form.model ? [form.model] : [])])];
  const complete = Object.keys(filled(form.title)).length && Object.keys(filled(form.instructions)).length;

  return (
    <section className="page">
      <div className="page-inner">
        <div className="pk-cluster preset-actions" ref={actions} tabIndex={-1}>
          <Link to="/admin/presets" className="pk-btn" data-pk-variant="ghost" data-pk-size="sm">
            {t("presets.back")}
          </Link>
          {preset ? (
            <>
              <PresetState preset={preset} />
              <span className="muted">{source(preset)}</span>
              {preset.removed ? null : (
                <>
                  <Button
                    size="sm"
                    disabled={busy}
                    onClick={() =>
                      void send(`${path}/enabled`, "PUT", {
                        enabled: preset.state !== "enabled",
                        revision: preset.revision,
                      })
                    }
                  >
                    {t(preset.state === "enabled" ? "presets.disable" : "presets.enable")}
                  </Button>
                  <Link
                    to={`/presets/${preset.id}`}
                    className="pk-btn"
                    data-pk-variant="secondary"
                    data-pk-size="sm"
                  >
                    {t("presets.try")}
                  </Link>
                </>
              )}
            </>
          ) : null}
        </div>
        {preset?.removed ? <Notice tone="warning">{t("presets.removedHint")}</Notice> : null}
        {preset?.offer ? (
          <NewVersion
            preset={preset}
            offer={preset.offer}
            options={options}
            busy={busy}
            decide={(take) =>
              void send(`${path}/new-version`, "POST", { take, revision: preset.offer_revision }).then((next) => {
                // The comparison and its buttons are gone: the focus would be lost with them.
                if (next) actions.current?.focus();
              })
            }
          />
        ) : null}
        <form className="pk-card" onSubmit={(event) => void submit(event)}>
          <p className="muted">{t("presets.languageHint")}</p>
          <div className="admin-grid">
            {inBoth("title", 1, 120)}
            {inBoth("description", 2, 500)}
            {inBoth("instructions", 8, 20_000)}
            <fieldset className="pk-field wide">
              <legend>{t("presets.f.tools")}</legend>
              {tools.length ? (
                <div className="pk-cluster">
                  {tools.map((tool) => (
                    <Check
                      key={tool.ref}
                      label={tool.label}
                      checked={form.tools.includes(tool.ref)}
                      onChange={(e) =>
                        set(
                          "tools",
                          e.target.checked ? [...form.tools, tool.ref] : form.tools.filter((r) => r !== tool.ref),
                        )
                      }
                    />
                  ))}
                </div>
              ) : (
                <p>{t("presets.f.toolsNone")}</p>
              )}
            </fieldset>
            <Field label={t("presets.f.model")}>
              {(control) => (
                <select {...control} value={form.model} onChange={(e) => set("model", e.target.value)}>
                  <option value="">{t("presets.f.modelNone")}</option>
                  {models.map((model) => (
                    <option key={model} value={model}>
                      {nameOf(model)}
                    </option>
                  ))}
                </select>
              )}
            </Field>
            <Field label={t("presets.f.roles")} hint={t("presets.f.rolesHint")}>
              {(control) => <input {...control} value={form.roles} onChange={(e) => set("roles", e.target.value)} />}
            </Field>
            {inBoth("examples", 3, undefined, t("presets.f.examplesHint"))}
          </div>
          {failure ? <ErrorMessage failure={failure} /> : null}
          <div className="pk-form-actions">
            <Button variant="primary" type="submit" busy={busy} disabled={!complete}>
              {t("presets.save")}
            </Button>
          </div>
        </form>
      </div>
    </section>
  );
}

/** The fields the source's new version would change, the own wording beside the new one. */
function NewVersion({
  preset,
  offer,
  options,
  busy,
  decide,
}: {
  preset: AdminPreset;
  offer: PresetContent;
  options: PresetOptions;
  busy: boolean;
  decide: (take: boolean) => void;
}) {
  const { t } = useI18n();
  const nameOf = useModelName();
  const language = (l: Language) => t(`presets.lang.${l}` as MessageKey);
  const titles = new Map(options.tools.map((tool) => [tool.ref, tool.title]));
  const shown = (content: PresetContent): [string, string][] => [
    ...(["title", "description", "instructions"] as const).flatMap((key) =>
      LANGUAGES.map((l): [string, string] => [
        t(`presets.f.${key}` as MessageKey, { language: language(l) }),
        content[key][l] ?? "",
      ]),
    ),
    [t("presets.f.tools"), content.tools.map((ref) => titles.get(ref) ?? ref).join(", ")],
    [t("presets.f.model"), content.model ? nameOf(content.model) : t("presets.f.modelNone")],
    ...LANGUAGES.map((l): [string, string] => [
      t("presets.f.examples", { language: language(l) }),
      (content.examples[l] ?? []).join("\n"),
    ]),
  ];
  const theirs = shown(offer);
  const differences = shown(preset.content)
    .map(([label, own], index) => ({ label, own, next: theirs[index]?.[1] ?? "" }))
    .filter((field) => field.own !== field.next);

  return (
    <section className="pk-card" aria-labelledby="preset-update">
      <div className="pk-card-head">
        <h2 id="preset-update">{t("presets.update.title")}</h2>
      </div>
      <p>{t("presets.update.text", { version: preset.source_version ?? "" })}</p>
      {differences.map((field) => (
        <div key={field.label}>
          <h3>{field.label}</h3>
          <dl className="preset-diff">
            <div>
              <dt>{t("presets.update.own")}</dt>
              <dd>{field.own || "–"}</dd>
            </div>
            <div>
              <dt>{t("presets.update.theirs")}</dt>
              <dd>{field.next || "–"}</dd>
            </div>
          </dl>
        </div>
      ))}
      <div className="pk-form-actions">
        <Button disabled={busy} onClick={() => decide(false)}>
          {t("presets.update.keep")}
        </Button>
        <Button disabled={busy} onClick={() => decide(true)}>
          {t("presets.update.take")}
        </Button>
      </div>
    </section>
  );
}
