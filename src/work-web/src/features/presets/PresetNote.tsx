import type { ConversationPreset } from "../../api/types";
import { useI18n } from "../../i18n";
import { LeftOut } from "./LeftOut";
import { localized } from "./localized";

/** The preset a conversation was started with, and what it did not get. */
export function PresetNote({ preset }: { preset: ConversationPreset }) {
  const { t, locale } = useI18n();
  return (
    <div className="preset-note">
      <p className="muted">{t("presets.used", { title: localized(preset.title, locale) })}</p>
      <LeftOut {...preset} />
    </div>
  );
}
