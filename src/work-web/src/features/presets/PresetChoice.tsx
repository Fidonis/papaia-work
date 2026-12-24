import { Link } from "react-router";

import { useMe, usePresets } from "../../api/queries";
import { Icon } from "../../frame/Icon";
import { useI18n } from "../../i18n";
import { localized } from "./localized";

/** The presets a new conversation can be started with, each a link to its own page. */
export function PresetChoice() {
  const { t, locale } = useI18n();
  const me = useMe();
  const presets = usePresets();
  const items = presets.data ?? [];
  const admin = Boolean(me.data?.admin);
  if (!items.length && !admin) return null;
  return (
    <nav className="start-row" aria-label={t("presets.choice")}>
      <div className="pk-cluster">
        {items.length ? <span className="muted">{t("presets.choice")}</span> : null}
        {items.map((preset) => (
          <Link
            key={preset.id}
            to={`/presets/${encodeURIComponent(preset.id)}`}
            className="pk-btn"
            data-pk-variant="secondary"
            data-pk-size="sm"
            title={localized(preset.description, locale) || undefined}
          >
            {localized(preset.title, locale)}
          </Link>
        ))}
        {admin ? (
          <Link to="/admin/presets" className="pk-btn" data-pk-variant="ghost" data-pk-size="sm">
            <Icon name="settings" />
            {t("presets.manage")}
          </Link>
        ) : null}
      </div>
    </nav>
  );
}
