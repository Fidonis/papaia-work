import { Link } from "react-router";

import { useMe, usePresets } from "../../api/queries";
import type { PresetSummary } from "../../api/types";
import { Icon } from "../../frame/Icon";
import { useI18n } from "../../i18n";
import { localized } from "./localized";

/**
 * The presets a new conversation can be started with, each a link to its own page: those of the
 * organisation and, in a row of their own, the person's.
 */
export function PresetChoice() {
  const { t } = useI18n();
  const me = useMe();
  const presets = usePresets();
  const items = presets.data?.items ?? [];
  const theirs = items.filter((preset) => !preset.own);
  const own = items.filter((preset) => preset.own);
  const admin = Boolean(me.data?.admin);
  // While switched off, the way to the list stays for a person who has some.
  const mine = Boolean(presets.data && (presets.data.own_enabled || presets.data.own_count));
  return (
    <>
      {theirs.length || admin ? (
        <Row label={t("presets.choice")} presets={theirs}>
          {admin ? (
            <Link to="/admin/presets" className="pk-btn" data-pk-variant="ghost" data-pk-size="sm">
              <Icon name="settings" />
              {t("presets.manage")}
            </Link>
          ) : null}
        </Row>
      ) : null}
      {mine ? (
        <Row label={t("presets.own")} presets={own}>
          <Link to="/presets" className="pk-btn" data-pk-variant="ghost" data-pk-size="sm">
            {t("presets.mine")}
          </Link>
        </Row>
      ) : null}
    </>
  );
}

function Row({ label, presets, children }: { label: string; presets: PresetSummary[]; children: React.ReactNode }) {
  const { locale } = useI18n();
  return (
    <nav className="start-row" aria-label={label}>
      <div className="pk-cluster">
        {presets.length ? <span className="muted">{label}</span> : null}
        {presets.map((preset) => (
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
        {children}
      </div>
    </nav>
  );
}
