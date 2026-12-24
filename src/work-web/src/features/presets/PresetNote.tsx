import type { ConversationPreset } from "../../api/types";
import { Notice } from "../../frame/controls";
import { useI18n } from "../../i18n";
import { LeftOut } from "./LeftOut";
import { localized } from "./localized";

/** The preset a conversation was started with, and what it did not get. */
export function PresetNote({ preset }: { preset: ConversationPreset }) {
  const { t, locale } = useI18n();
  const title = localized(preset.title, locale);
  return (
    <div className="preset-note">
      <p className="muted">{t(preset.own ? "presets.ownUsed" : "presets.used", { title })}</p>
      {preset.off ? <Notice tone="warning">{t("presets.ownOff")}</Notice> : null}
      <LeftOut {...preset} />
    </div>
  );
}
