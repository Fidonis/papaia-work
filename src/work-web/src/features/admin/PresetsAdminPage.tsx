// The presets of the organisation: those written here and those add-ons and the operator
// provide, with their state.

import { Link } from "react-router";

import { useAdminPresets, useMe } from "../../api/queries";
import type { AdminPresetSummary } from "../../api/types";
import { Badge } from "../../frame/controls";
import { Icon } from "../../frame/Icon";
import { TableScroll } from "../../frame/lists";
import { NoAccessPage } from "../../frame/parts";
import { EmptyState, ErrorMessage, Skeleton } from "../../frame/states";
import { useI18n, type MessageKey } from "../../i18n";
import { failureOf } from "../../lib/errors";
import { localized } from "../presets/localized";

/** Where a preset comes from, in words. */
export function useSourceText(): (preset: AdminPresetSummary) => string {
  const { t } = useI18n();
  return (preset) => t(`presets.source.${preset.source_type}` as MessageKey, { name: preset.source_name });
}

/** The state of a preset as badges: never told by colour alone. */
export function PresetState({ preset }: { preset: AdminPresetSummary }) {
  const { t } = useI18n();
  const tone = preset.state === "enabled" ? "success" : preset.state === "new" ? "info" : "neutral";
  return (
    <>
      <Badge tone={tone}>{t(`presets.state.${preset.state}` as MessageKey)}</Badge>
      {preset.removed ? <Badge tone="warning">{t("presets.removed")}</Badge> : null}
      {preset.changed ? <Badge>{t("presets.changed")}</Badge> : null}
      {preset.update_available ? <Badge tone="info">{t("presets.newVersion")}</Badge> : null}
    </>
  );
}

export function PresetsAdminPage() {
  const { t, locale } = useI18n();
  const me = useMe();
  const presets = useAdminPresets(Boolean(me.data?.admin));
  const source = useSourceText();

  if (!me.data?.admin) return <NoAccessPage />;

  const items = presets.data?.items ?? [];
  return (
    <section className="page">
      <div className="page-inner">
        <p className="pk-lead">{t("presets.admin.lead")}</p>
        {presets.data ? (
          <p className="muted">
            {t("presets.admin.own", { count: String(presets.data.own_count) })}
            {presets.data.own_enabled ? null : ` ${t("presets.admin.ownOff")}`}
          </p>
        ) : null}
        <div className="pk-cluster preset-actions">
          <Link to="/admin/presets/new" className="pk-btn" data-pk-variant="primary">
            <Icon name="plus" />
            {t("presets.admin.new")}
          </Link>
        </div>
        {presets.isPending ? (
          <Skeleton lines={3} />
        ) : presets.isError ? (
          <ErrorMessage failure={failureOf(presets.error)} onRetry={() => void presets.refetch()} />
        ) : items.length ? (
          <TableScroll label={t("presets.col.title")}>
            <table className="pk-table">
              <thead>
                <tr>
                  <th scope="col">{t("presets.col.title")}</th>
                  <th scope="col">{t("presets.col.source")}</th>
                  <th scope="col">{t("presets.col.state")}</th>
                  <th scope="col">{t("presets.col.roles")}</th>
                </tr>
              </thead>
              <tbody>
                {items.map((preset) => (
                  <tr key={preset.id}>
                    <th scope="row">
                      <Link to={`/admin/presets/${preset.id}`}>{localized(preset.title, locale)}</Link>
                    </th>
                    <td>{source(preset)}</td>
                    <td>
                      <PresetState preset={preset} />
                    </td>
                    <td>{preset.roles.length ? preset.roles.join(", ") : t("presets.everybody")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableScroll>
        ) : (
          <EmptyState icon="sparkles">{t("presets.admin.empty")}</EmptyState>
        )}
      </div>
    </section>
  );
}
