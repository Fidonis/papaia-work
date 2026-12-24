import { useState } from "react";

import { useAnalyses, useCatalogWidgets, useMailAccounts, useMailFolders, useMe } from "../../api/queries";
import type { Widget, WidgetOf } from "../../api/types";
import { Button, Check, Field } from "../../frame/controls";
import { useI18n } from "../../i18n";
import { accountName, folderName } from "../mail/mailText";
import { catalogWidget } from "./catalog";
import { kindOf } from "./kinds";
import { Dialog } from "../../frame/dialog";

const LIMITS = [3, 4, 5, 6, 8, 10, 12, 15, 20];
const NOTE_MAX = 4000;

/** The settings of one widget; applied to the page being edited with "Übernehmen". */
export function WidgetSettings({
  widget,
  onSave,
  onClose,
}: {
  widget: Widget;
  onSave: (widget: Widget) => void;
  onClose: () => void;
}) {
  const { t, locale } = useI18n();
  const catalog = useCatalogWidgets(widget.type === "catalog");
  const [draft, setDraft] = useState<Widget>(widget);
  const set = (patch: Partial<Widget>) => setDraft((current) => ({ ...current, ...patch }) as Widget);
  const kindTitle = catalogWidget(catalog.data, widget)?.title[locale] ?? t(kindOf(widget).title);

  return (
    <Dialog id="work-widget-settings" title={t("dash.settings.title", { title: widget.title || kindTitle })} onCancel={onClose}>
      <form
        id="widget-settings"
        onSubmit={(event) => {
          event.preventDefault();
          onSave({ ...draft, title: draft.title.trim() });
        }}
      >
        <Field label={t("dash.settings.name")} hint={t("dash.settings.nameHelp")}>
          {(control) => (
            <input
              {...control}
              value={draft.title}
              maxLength={80}
              placeholder={kindTitle}
              onChange={(event) => set({ title: event.target.value })}
            />
          )}
        </Field>
        {draft.type === "analysis" ? <AnalysisField widget={draft} onChange={set} /> : null}
        {draft.type === "mail" ? <MailFields widget={draft} onChange={set} /> : null}
        {draft.type === "recent" || draft.type === "analyses" || draft.type === "mail" ? (
          <Field label={t("dash.settings.limit")}>
            {(control) => (
              <select {...control} value={draft.limit} onChange={(event) => set({ limit: Number(event.target.value) })}>
                {LIMITS.map((n) => (
                  <option key={n} value={n}>
                    {n}
                  </option>
                ))}
              </select>
            )}
          </Field>
        ) : null}
        {draft.type === "note" ? (
          <Field label={t("dash.settings.text")}>
            {(control) => (
              <textarea
                {...control}
                rows={6}
                maxLength={NOTE_MAX}
                value={draft.text}
                onChange={(event) => set({ text: event.target.value })}
              />
            )}
          </Field>
        ) : null}
        <div className="pk-dialog-actions">
          <Button variant="primary" type="submit">
            {t("dash.settings.save")}
          </Button>
          <Button onClick={onClose}>{t("dash.cancel")}</Button>
        </div>
      </form>
    </Dialog>
  );
}

function AnalysisField({
  widget,
  onChange,
}: {
  widget: WidgetOf<"analysis">;
  onChange: (patch: Partial<WidgetOf<"analysis">>) => void;
}) {
  const { t } = useI18n();
  const analyses = useAnalyses();
  const items = analyses.data?.items ?? [];
  const known = !widget.analysis_id || items.some((a) => a.id === widget.analysis_id);
  return (
    <Field label={t("dash.settings.analysis")}>
      {(control) => (
        <select
          {...control}
          value={widget.analysis_id ?? ""}
          onChange={(event) => onChange({ analysis_id: event.target.value || null })}
        >
          <option value="">{t("dash.settings.choose")}</option>
          {!known && widget.analysis_id ? <option value={widget.analysis_id}>{t("dash.unavailable")}</option> : null}
          {items.map((a) => (
            <option key={a.id} value={a.id}>
              {a.title}
            </option>
          ))}
        </select>
      )}
    </Field>
  );
}

function MailFields({
  widget,
  onChange,
}: {
  widget: WidgetOf<"mail">;
  onChange: (patch: Partial<WidgetOf<"mail">>) => void;
}) {
  const { t } = useI18n();
  const me = useMe();
  const accounts = useMailAccounts(Boolean(me.data?.mail.enabled));
  const items = accounts.data?.items ?? [];
  const accountId = widget.account_id ?? items[0]?.id;
  const folders = useMailFolders(accountId);
  return (
    <>
      <Field label={t("dash.settings.account")}>
        {(control) => (
          <select
            {...control}
            value={widget.account_id ?? ""}
            onChange={(event) => onChange({ account_id: event.target.value || null, folder_id: null })}
          >
            <option value="">{t("dash.settings.firstAccount")}</option>
            {items.map((a) => (
              <option key={a.id} value={a.id}>
                {accountName(a)}
              </option>
            ))}
          </select>
        )}
      </Field>
      <Field label={t("dash.settings.folder")}>
        {(control) => (
          <select
            {...control}
            value={widget.folder_id ?? ""}
            disabled={!accountId}
            onChange={(event) => onChange({ folder_id: event.target.value || null })}
          >
            <option value="">{t("mail.folder.inbox")}</option>
            {(folders.data?.items ?? [])
              .filter((f) => f.selectable && (f.role !== "inbox" || f.id === widget.folder_id))
              .map((f) => (
                <option key={f.id} value={f.id}>
                  {"  ".repeat(f.depth)}
                  {folderName(t, f)}
                </option>
              ))}
          </select>
        )}
      </Field>
      <Check
        label={t("dash.settings.unread")}
        checked={widget.unread_only}
        onChange={(event) => onChange({ unread_only: event.target.checked })}
      />
    </>
  );
}
