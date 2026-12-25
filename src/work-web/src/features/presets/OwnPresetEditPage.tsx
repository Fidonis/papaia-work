// One own preset in the editor: a new one (empty, a copy of a preset, or the settings of a
// conversation) or one the person has. The choices offer only what the person may use.

import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";

import { api, ApiError } from "../../api/client";
import { keys, useModelName, useOwnPreset, useOwnPresetDraft, useOwnPresetOptions, useOwnPresets } from "../../api/queries";
import type { OwnPreset, OwnPresetDraft, OwnPresetOptions, OwnPresetText } from "../../api/types";
import { announced } from "../../frame/bridge";
import { Button, Check, Field, Notice } from "../../frame/controls";
import { useFrameTitle } from "../../frame/FrameBridge";
import { NotFound } from "../../frame/parts";
import { ErrorMessage, Loading } from "../../frame/states";
import { useI18n } from "../../i18n";
import { failureOf, type Failure } from "../../lib/errors";
import { LeftOut } from "./LeftOut";

/** The most example questions a preset holds, as work-bff takes them. */
const EXAMPLES_MAX = 6;
const EXAMPLE_MAX = 200;

interface Start {
  content: OwnPresetText;
  /** The preset being changed; without it a new one is made. */
  preset?: OwnPreset;
  draft?: OwnPresetDraft;
}

export function OwnPresetEditPage() {
  const { id } = useParams<{ id: string }>();
  const [query] = useSearchParams();
  const { t, locale } = useI18n();
  const list = useOwnPresets();
  const enabled = Boolean(list.data?.enabled);
  const copy = id ? null : query.get("copy");
  const conversation = id ? null : query.get("conversation");
  const source =
    copy || conversation
      ? new URLSearchParams({
          ...(copy ? { copy } : { conversation: conversation ?? "" }),
          language: locale,
        }).toString()
      : undefined;
  const preset = useOwnPreset(id);
  const draft = useOwnPresetDraft(enabled ? source : undefined);
  const options = useOwnPresetOptions(enabled);
  useFrameTitle(preset.data?.title);

  // Only what never arrived: a failed reload must not take the form and what was typed away.
  const failed = [list, preset, draft, options].find((q) => q.isLoadingError);
  if (failed) {
    const failure = failureOf(failed.error);
    if (failed.error instanceof ApiError && failed.error.status === 404) {
      return <NotFound correlationId={failure.correlationId} />;
    }
    return <ErrorMessage failure={failure} onRetry={() => void failed.refetch()} />;
  }
  if (!list.data) return <Loading />;
  const full = !id && list.data.items.length >= list.data.limit;
  if (!enabled || full) {
    return (
      <section className="page">
        <div className="page-inner">
          <Notice tone={enabled ? "info" : "warning"}>
            {enabled ? t("presets.mine.full", { limit: String(list.data.limit) }) : t("presets.mine.off")}
          </Notice>
          <p>
            <Link to="/presets">{t("presets.mine")}</Link>
          </p>
        </div>
      </section>
    );
  }
  if (!options.data || (id && !preset.data) || (source && !draft.data)) return <Loading />;

  const start: Start = preset.data
    ? { content: { ...preset.data, tools: preset.data.tools.map((tool) => tool.ref) }, preset: preset.data }
    : draft.data
      ? { content: draft.data.content, draft: draft.data }
      : {
          content: {
            language: locale,
            title: "",
            description: "",
            instructions: "",
            tools: [],
            model: null,
            examples: [],
          },
        };
  return <Editor key={id ?? source ?? "new"} start={start} options={options.data} />;
}

function Editor({ start, options }: { start: Start; options: OwnPresetOptions }) {
  const { t } = useI18n();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const nameOf = useModelName();
  const { preset, draft, content } = start;
  // The revision the form was filled from, not a newer one a reload brings: a change made
  // elsewhere in the meantime answers as a conflict instead of being overwritten.
  const [revision] = useState(preset?.revision);
  const [title, setTitle] = useState(content.title);
  const [description, setDescription] = useState(content.description);
  const [instructions, setInstructions] = useState(content.instructions);
  const [tools, setTools] = useState(content.tools);
  const [model, setModel] = useState(content.model ?? "");
  const [examples, setExamples] = useState(content.examples.join("\n"));
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);

  // A server or model the preset names and the person may not use now stays until taken out.
  const known = new Set(options.tools.map((tool) => tool.ref));
  const choices = [
    ...options.tools.map((tool) => ({ ref: tool.ref, label: tool.title })),
    ...content.tools
      .filter((ref) => !known.has(ref))
      .map((ref) => ({ ref, label: t("presets.own.toolUnavailable", { ref }) })),
  ];
  const models = [...new Set([...options.models, ...(model ? [model] : [])])];
  const questions = examples
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
  // Said instead of cut off: what is saved is what was typed.
  const examplesError =
    questions.length > EXAMPLES_MAX
      ? t("presets.own.examplesTooMany", { count: String(EXAMPLES_MAX) })
      : questions.some((question) => question.length > EXAMPLE_MAX)
        ? t("presets.own.examplesTooLong", { count: String(EXAMPLE_MAX) })
        : null;
  const complete = Boolean(title.trim() && instructions.trim()) && !examplesError;

  const save = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setFailure(null);
    const body = {
      language: content.language,
      title: title.trim(),
      description: description.trim(),
      instructions: instructions.trim(),
      tools,
      model: model || null,
      examples: questions,
    };
    try {
      const saved = await api<OwnPreset>(
        preset ? `/api/v1/own-presets/${encodeURIComponent(preset.id)}` : "/api/v1/own-presets",
        { method: preset ? "PUT" : "POST", body: preset ? { ...body, revision } : body },
      );
      queryClient.setQueryData(keys.ownPreset(saved.id), saved);
      // What the preset's own page and the lists show is made again.
      queryClient.removeQueries({ queryKey: keys.preset(saved.id), exact: true });
      void queryClient.invalidateQueries({ queryKey: keys.ownPresets, exact: true });
      void queryClient.invalidateQueries({ queryKey: keys.presets, exact: true });
      void navigate(`/presets/${saved.id}`, { state: announced(t("presets.saved")) });
    } catch (error) {
      setFailure(failureOf(error));
      setBusy(false);
    }
  };

  return (
    <section className="page">
      <div className="page-inner">
        <div className="pk-cluster preset-actions">
          <Link to="/presets" className="pk-btn" data-pk-variant="ghost" data-pk-size="sm">
            {t("presets.mine")}
          </Link>
        </div>
        {draft ? (
          <>
            <LeftOut {...draft} />
            {draft.whole_servers ? <Notice tone="info">{t("presets.own.wholeServers")}</Notice> : null}
          </>
        ) : null}
        <form className="pk-card" onSubmit={(event) => void save(event)}>
          <div className="admin-grid">
            <Field label={t("presets.own.title")} required className="wide">
              {(control) => (
                <input {...control} maxLength={120} value={title} onChange={(e) => setTitle(e.target.value)} />
              )}
            </Field>
            <Field label={t("presets.own.description")} className="wide">
              {(control) => (
                <textarea
                  {...control}
                  rows={2}
                  maxLength={500}
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                />
              )}
            </Field>
            <Field
              label={t("presets.own.instructions")}
              hint={t("presets.own.instructionsHint")}
              required
              className="wide"
            >
              {(control) => (
                <textarea
                  {...control}
                  rows={8}
                  maxLength={20_000}
                  value={instructions}
                  onChange={(e) => setInstructions(e.target.value)}
                />
              )}
            </Field>
            <fieldset className="pk-field wide">
              <legend>{t("presets.f.tools")}</legend>
              {choices.length ? (
                <div className="pk-cluster">
                  {choices.map((tool) => (
                    <Check
                      key={tool.ref}
                      label={tool.label}
                      checked={tools.includes(tool.ref)}
                      onChange={(e) =>
                        setTools(e.target.checked ? [...tools, tool.ref] : tools.filter((ref) => ref !== tool.ref))
                      }
                    />
                  ))}
                </div>
              ) : (
                <p>{t("presets.own.toolsNone")}</p>
              )}
            </fieldset>
            <Field label={t("presets.f.model")}>
              {(control) => (
                <select {...control} value={model} onChange={(e) => setModel(e.target.value)}>
                  <option value="">{t("presets.f.modelNone")}</option>
                  {models.map((name) => (
                    <option key={name} value={name}>
                      {preset && !preset.model_available && name === preset.model
                        ? t("presets.own.modelUnavailable", { model: nameOf(name) })
                        : nameOf(name)}
                    </option>
                  ))}
                </select>
              )}
            </Field>
            <Field
              label={t("presets.own.examples")}
              hint={t("presets.f.examplesHint")}
              error={examplesError}
              className="wide"
            >
              {(control) => (
                <textarea {...control} rows={3} value={examples} onChange={(e) => setExamples(e.target.value)} />
              )}
            </Field>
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
