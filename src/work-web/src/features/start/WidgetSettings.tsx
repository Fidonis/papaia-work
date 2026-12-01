import { useState } from "react";

import { useAnalyses, useMailAccounts, useMailFolders, useMe } from "../../api/queries";
import type { Widget, WidgetOf } from "../../api/types";
import { useI18n } from "../../i18n";
import { accountName, folderName } from "../mail/mailText";
import { kindOf } from "./kinds";
import { Modal } from "./Modal";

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
  const { t } = useI18n();
  const [draft, setDraft] = useState<Widget>(widget);
  const set = (patch: Partial<Widget>) => setDraft((current) => ({ ...current, ...patch }) as Widget);
  const kindTitle = t(kindOf(widget).title);

  return (
    <Modal
      title={t("dash.settings.title", { title: widget.title || kindTitle })}
      onClose={onClose}
      footer={
        <>
          <button type="button" className="btn" onClick={onClose}>
            {t("dash.cancel")}
          </button>
          <button type="submit" className="btn primary" form="widget-settings">
            {t("dash.settings.save")}
          </button>
        </>
      }
    >
      <form
        id="widget-settings"
        className="widget-settings"
        onSubmit={(event) => {
          event.preventDefault();
          onSave({ ...draft, title: draft.title.trim() });
        }}
      >
        <label className="field wide">
          <span>{t("dash.settings.name")}</span>
          <input
            className="input"
            value={draft.title}
            maxLength={80}
            placeholder={kindTitle}
            onChange={(event) => set({ title: event.target.value })}
          />
          <small>{t("dash.settings.nameHelp")}</small>
        </label>
        {draft.type === "analysis" ? <AnalysisField widget={draft} onChange={set} /> : null}
        {draft.type === "mail" ? <MailFields widget={draft} onChange={set} /> : null}
        {draft.type === "recent" || draft.type === "analyses" || draft.type === "mail" ? (
          <label className="field">
            <span>{t("dash.settings.limit")}</span>
            <select value={draft.limit} onChange={(event) => set({ limit: Number(event.target.value) })}>
              {LIMITS.map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </select>
          </label>
        ) : null}
        {draft.type === "note" ? (
          <label className="field wide">
            <span>{t("dash.settings.text")}</span>
            <textarea
              rows={6}
              maxLength={NOTE_MAX}
              value={draft.text}
              onChange={(event) => set({ text: event.target.value })}
            />
          </label>
        ) : null}
      </form>
    </Modal>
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
    <label className="field wide">
      <span>{t("dash.settings.analysis")}</span>
      <select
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
    </label>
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
      <label className="field wide">
        <span>{t("dash.settings.account")}</span>
        <select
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
      </label>
      <label className="field wide">
        <span>{t("dash.settings.folder")}</span>
        <select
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
      </label>
      <label className="check">
        <input
          type="checkbox"
          checked={widget.unread_only}
          onChange={(event) => onChange({ unread_only: event.target.checked })}
        />
        {t("dash.settings.unread")}
      </label>
    </>
  );
}
