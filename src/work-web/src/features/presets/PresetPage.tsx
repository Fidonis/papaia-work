import { useState } from "react";
import { Link, useParams } from "react-router";

import { ApiError } from "../../api/client";
import { useMe, useModels, usePreset, usePresets, useSettings } from "../../api/queries";
import type { PresetDetail } from "../../api/types";
import { Button, Notice } from "../../frame/controls";
import { useFrameTitle } from "../../frame/FrameBridge";
import { NotFound } from "../../frame/parts";
import { ErrorMessage, Loading } from "../../frame/states";
import { useI18n } from "../../i18n";
import { highestClass } from "../../lib/dataClasses";
import { failureOf } from "../../lib/errors";
import { Composer } from "../chat/Composer";
import { currentModel, type Attachment } from "../chat/files";
import { MemoryChoice } from "../chat/MemoryChoice";
import { ModelSelect } from "../chat/ModelSelect";
import { useStartConversation } from "../chat/useStartConversation";
import { LeftOut } from "./LeftOut";
import { localized } from "./localized";

/**
 * A preset's own page, the address other modules link to: what it is for, what the
 * conversation gets, example questions and the first message.
 */
export function PresetPage() {
  const { id = "" } = useParams<{ id: string }>();
  const { t, locale } = useI18n();
  const preset = usePreset(id);
  const presets = usePresets();
  useFrameTitle(preset.data ? localized(preset.data.title, locale) : undefined);

  if (preset.isError) {
    const failure = failureOf(preset.error);
    if (preset.error instanceof ApiError && preset.error.status === 404) {
      return <NotFound correlationId={failure.correlationId} />;
    }
    // Only the person's own preset is refused: they are switched off.
    if (preset.error instanceof ApiError && preset.error.status === 403 && presets.data?.own_enabled === false) {
      return (
        <section className="page">
          <div className="page-inner">
            <Notice tone="warning">{t("presets.mine.off")}</Notice>
            <p>
              <Link to="/presets">{t("presets.mine")}</Link>
            </p>
          </div>
        </section>
      );
    }
    return <ErrorMessage failure={failure} onRetry={() => void preset.refetch()} />;
  }
  if (!preset.data) return <Loading />;
  return <PresetStart key={preset.data.id} preset={preset.data} />;
}

function PresetStart({ preset }: { preset: PresetDetail }) {
  const { t, locale } = useI18n();
  const me = useMe();
  const settings = useSettings();
  const models = useModels();
  const ownEnabled = Boolean(usePresets().data?.own_enabled);
  const { start, creating, error, unsent } = useStartConversation();
  // The person's own choice; without one the preset decides.
  const [picked, setPicked] = useState<string | null>(null);
  const [suggestion, setSuggestion] = useState<{ text: string; nonce: number }>();
  const [attached, setAttached] = useState(0);
  const [memory, setMemory] = useState(true);
  const model = picked ?? preset.model ?? settings.default_model;
  const dataClass = attached ? highestClass([models.data?.text_class, models.data?.file_class]) : undefined;
  const chosen = currentModel(models.data, model);
  const partner = me.data?.partner_name ?? "papaia";
  const examples = preset.examples[locale] ?? preset.examples.de ?? preset.examples.en ?? [];
  const description = localized(preset.description, locale);

  const send = (text: string, files?: Attachment[]) =>
    void start(
      { preset: preset.id, ...(picked ? { model: picked } : {}), ...(memory ? {} : { memory: false }) },
      picked,
      text,
      files,
    );

  return (
    <section className="start" aria-label={localized(preset.title, locale)}>
      <div className="start-inner">
        <div className="start-hero">
          <p className="eyebrow">{t(preset.own ? "presets.ownOne" : "presets.one")}</p>
          {description ? <p className="pk-lead">{description}</p> : null}
          {preset.offered ? null : <Notice tone="warning">{t("presets.notOffered")}</Notice>}
          {preset.tools.length ? <p className="muted">{t("presets.tools", { names: preset.tools.join(", ") })}</p> : null}
          <LeftOut {...preset} />
          <Composer
            partnerName={partner}
            busy={creating}
            onSend={send}
            onStop={() => undefined}
            autoFocus
            large
            preset={suggestion}
            sendOnEnter={settings.send_on_enter}
            files={me.data?.files}
            seesPictures={!models.data || Boolean(chosen && models.data.vision?.includes(chosen))}
            onFiles={setAttached}
            restore={unsent}
            dictation={me.data?.voice?.dictation ? { maxSeconds: me.data.voice.max_seconds } : undefined}
            partner={<ModelSelect value={model} onChange={setPicked} dataClass={dataClass} />}
          />
          <MemoryChoice on={memory} onChange={setMemory} disabled={creating} />
          {error ? <ErrorMessage failure={error} /> : null}
          <div className="start-row">
            <div className="pk-cluster">
              {examples.map((text) => (
                <Button key={text} size="sm" onClick={() => setSuggestion({ text, nonce: Date.now() })}>
                  {text}
                </Button>
              ))}
              {preset.own ? (
                <>
                  <Link to={`/presets/${preset.id}/edit`} className="pk-btn" data-pk-variant="ghost" data-pk-size="sm">
                    {t("presets.edit")}
                  </Link>
                  <Link to="/presets" className="pk-btn" data-pk-variant="ghost" data-pk-size="sm">
                    {t("presets.mine")}
                  </Link>
                </>
              ) : (
                <>
                  {/* An administrator trying one that is not offered cannot copy it. */}
                  {ownEnabled && preset.offered ? (
                    <Link
                      to={`/presets/new?copy=${encodeURIComponent(preset.id)}`}
                      className="pk-btn"
                      data-pk-variant="ghost"
                      data-pk-size="sm"
                    >
                      {t("presets.copyOwn")}
                    </Link>
                  ) : null}
                  {me.data?.admin ? (
                    <Link to={`/admin/presets/${preset.id}`} className="pk-btn" data-pk-variant="ghost" data-pk-size="sm">
                      {t("presets.manageOne")}
                    </Link>
                  ) : null}
                </>
              )}
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
