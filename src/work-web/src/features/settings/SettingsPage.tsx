import { useQueryClient } from "@tanstack/react-query";
import { IconDownload, IconExternalLink, IconLogout, IconTrash, IconUserCircle } from "@tabler/icons-react";
import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router";

import { ApiError, api, signOut } from "../../api/client";
import { keys, useMe, useModels, useSaveSettings } from "../../api/queries";
import type { LocaleChoice, PersonalSettings, ThemeChoice } from "../../api/types";
import { useI18n, type Locale, type MessageKey } from "../../i18n";
import { failureParts, redirectFailure, useErrorText } from "../../lib/errors";
import { MailAccounts } from "./MailAccounts";
import { ToolSettings } from "./ToolSettings";

const NOTE_MAX = 2000;

function Section({ id, title, lead, children }: { id: string; title: string; lead?: string; children: ReactNode }) {
  return (
    <section className="card settings-section" aria-labelledby={id}>
      <h2 id={id}>{title}</h2>
      {lead ? <p className="muted">{lead}</p> : null}
      {children}
    </section>
  );
}

function Switch({
  label,
  help,
  checked,
  onChange,
}: {
  label: string;
  help?: string;
  checked: boolean;
  onChange: (value: boolean) => void;
}) {
  return (
    <label className="switch-row">
      <span>
        <b>{label}</b>
        {help ? <small>{help}</small> : null}
      </span>
      <input type="checkbox" role="switch" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      <i className="switch" aria-hidden />
    </label>
  );
}

function Choice<T extends string>({
  legend,
  name,
  value,
  options,
  onChange,
}: {
  legend: string;
  name: string;
  value: T;
  options: [T, string][];
  onChange: (value: T) => void;
}) {
  return (
    <fieldset className="segmented settings-choice">
      <legend>{legend}</legend>
      {options.map(([option, label]) => (
        <label key={option} className={value === option ? "on" : undefined}>
          <input
            type="radio"
            name={name}
            value={option}
            checked={value === option}
            onChange={() => onChange(option)}
          />
          {label}
        </label>
      ))}
    </fieldset>
  );
}

/** Back from the sign-in at Microsoft: `connected`, or the envelope code and its reference. */
function oauthStatus(
  t: (key: MessageKey) => string,
  locale: Locale,
  result: string,
  ref: string | null,
): { ok: boolean; text: string } {
  if (result === "connected") return { ok: true, text: t("settings.mail.oauth.connected") };
  return { ok: false, text: failureParts(redirectFailure(result, ref), locale, t).join(" ") };
}

export function SettingsPage() {
  const { t, locale } = useI18n();
  const errorText = useErrorText();
  const me = useMe();
  const models = useModels();
  const save = useSaveSettings();
  const queryClient = useQueryClient();
  const [status, setStatus] = useState<{ ok: boolean; text: string } | null>(null);
  const [params, setParams] = useSearchParams();
  const mailResult = params.get("mail");
  const mailRef = params.get("ref");
  // Back from the sign-in at Microsoft: /settings?mail=connected, or the code and reference.
  const [mailNotice] = useState(() => (mailResult ? oauthStatus(t, locale, mailResult, mailRef) : null));

  const settings = me.data?.settings;
  const partner = me.data?.partner_name ?? "papaia";
  const [about, setAbout] = useState(settings?.about_me ?? "");
  const [style, setStyle] = useState(settings?.answer_style ?? "");

  useEffect(() => {
    document.title = `${t("settings.title")} · ${t("app.name")} ${t("app.area")}`;
  }, [t]);

  useEffect(() => {
    if (!mailResult) return;
    setParams({}, { replace: true });
    document.getElementById("mail")?.scrollIntoView({ block: "start" });
  }, [mailResult, setParams]);

  if (!me.data || !settings) return null;
  const person = me.data;

  const report = (ok: boolean, text?: string) =>
    setStatus({ ok, text: text ?? (ok ? t("settings.saved") : t("settings.saveFailed")) });

  const change = async (patch: Partial<PersonalSettings>) => {
    try {
      await save(patch);
      report(true);
    } catch (err) {
      report(false, err instanceof ApiError ? errorText(err) : undefined);
    }
  };

  const saveNotes = async (event: FormEvent) => {
    event.preventDefault();
    await change({ about_me: about.trim(), answer_style: style.trim() });
  };

  const removeAll = async (path: string, confirmKey: MessageKey) => {
    if (!window.confirm(t(confirmKey))) return;
    try {
      const { deleted } = await api<{ deleted: number }>(path, { method: "DELETE" });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: keys.conversations }),
        queryClient.invalidateQueries({ queryKey: keys.analyses }),
        queryClient.invalidateQueries({ queryKey: keys.mailAccounts }),
      ]);
      report(true, t("settings.deleted", { n: String(deleted) }));
    } catch {
      report(false);
    }
  };

  const list = models.data?.models ?? [];
  const orgDefault = models.data?.default ?? list[0] ?? "";
  const notesDirty = about !== settings.about_me || style !== settings.answer_style;

  return (
    <section className="page" aria-labelledby="settings-title">
      <div className="page-inner narrow">
        <h1 id="settings-title" className="page-title">
          {t("settings.title")}
        </h1>
        <p className="lead">{t("settings.lead")}</p>
        <p className={status?.ok === false ? "status error" : "status"} role="status" aria-live="polite">
          {status?.text ?? ""}
        </p>

        <Section id="s-display" title={t("settings.display")}>
          <Choice<LocaleChoice>
            legend={t("settings.language")}
            name="locale"
            value={settings.locale}
            options={[
              ["auto", t("settings.language.auto")],
              ["de", "Deutsch"],
              ["en", "English"],
            ]}
            onChange={(locale) => void change({ locale })}
          />
          <Choice<ThemeChoice>
            legend={t("settings.theme")}
            name="theme"
            value={settings.theme}
            options={[
              ["system", t("menu.theme.system")],
              ["light", t("menu.theme.light")],
              ["dark", t("menu.theme.dark")],
            ]}
            onChange={(theme) => void change({ theme })}
          />
        </Section>

        <Section id="s-conversation" title={t("settings.conversation")}>
          {list.length >= 2 ? (
            <label className="field wide">
              <span>{t("settings.model")}</span>
              <select
                value={settings.default_model && list.includes(settings.default_model) ? settings.default_model : ""}
                onChange={(e) => void change({ default_model: e.target.value || null })}
              >
                <option value="">{t("settings.model.org", { model: orgDefault })}</option>
                {list.map((model) => (
                  <option key={model} value={model}>
                    {model}
                  </option>
                ))}
              </select>
              <small>{t("settings.model.help")}</small>
            </label>
          ) : list.length === 1 ? (
            <p className="muted">{t("settings.model.single", { model: list[0] ?? "" })}</p>
          ) : null}
          <Switch
            label={t("settings.sendOnEnter")}
            help={t("settings.sendOnEnter.help")}
            checked={settings.send_on_enter}
            onChange={(send_on_enter) => void change({ send_on_enter })}
          />
          <Switch
            label={t("settings.showReasoning")}
            help={t("settings.showReasoning.help")}
            checked={settings.show_reasoning}
            onChange={(show_reasoning) => void change({ show_reasoning })}
          />
        </Section>

        <Section id="s-notes" title={t("settings.notes")} lead={t("settings.notes.lead", { partner })}>
          <Switch
            label={t("settings.notes.enabled")}
            checked={settings.notes_enabled}
            onChange={(notes_enabled) => void change({ notes_enabled })}
          />
          <form className="notes-form" onSubmit={(event) => void saveNotes(event)}>
            <label className="field wide">
              <span>{t("settings.aboutMe", { partner })}</span>
              <textarea
                rows={3}
                maxLength={NOTE_MAX}
                value={about}
                placeholder={t("settings.aboutMe.placeholder")}
                onChange={(e) => setAbout(e.target.value)}
              />
              <small>{t("settings.chars", { n: String(about.length), max: String(NOTE_MAX) })}</small>
            </label>
            <label className="field wide">
              <span>{t("settings.answerStyle", { partner })}</span>
              <textarea
                rows={3}
                maxLength={NOTE_MAX}
                value={style}
                placeholder={t("settings.answerStyle.placeholder")}
                onChange={(e) => setStyle(e.target.value)}
              />
              <small>{t("settings.chars", { n: String(style.length), max: String(NOTE_MAX) })}</small>
            </label>
            <div className="row-end">
              <button type="submit" className="btn primary" disabled={!notesDirty}>
                {t("settings.save")}
              </button>
            </div>
          </form>
        </Section>

        {person.mail.enabled ? (
          <MailAccounts mail={person.mail} personName={person.name} initialNotice={mailNotice} />
        ) : null}

        {person.mcp ? (
          <Section id="tools" title={t("toolSettings.title")} lead={t("toolSettings.lead")}>
            <ToolSettings credentials={person.mcp.credentials} />
          </Section>
        ) : null}

        <Section id="s-data" title={t("settings.data")} lead={t("settings.data.lead")}>
          <div className="action-row">
            <a className="btn" href="/api/v1/me/export" download>
              <IconDownload size={16} aria-hidden />
              {t("settings.export")}
            </a>
            <small className="muted">{t("settings.export.help")}</small>
          </div>
          <div className="action-row">
            <button
              type="button"
              className="btn danger"
              onClick={() => void removeAll("/api/v1/conversations", "settings.deleteConversations.confirm")}
            >
              <IconTrash size={16} aria-hidden />
              {t("settings.deleteConversations")}
            </button>
            <button
              type="button"
              className="btn danger"
              onClick={() => void removeAll("/api/v1/analyses", "settings.deleteAnalyses.confirm")}
            >
              <IconTrash size={16} aria-hidden />
              {t("settings.deleteAnalyses")}
            </button>
            {person.mail.enabled ? (
              <button
                type="button"
                className="btn danger"
                onClick={() => void removeAll("/api/v1/mail/accounts", "settings.deleteMail.confirm")}
              >
                <IconTrash size={16} aria-hidden />
                {t("settings.deleteMail")}
              </button>
            ) : null}
          </div>
        </Section>

        <Section id="s-account" title={t("settings.account")}>
          <dl className="account">
            <dt>{t("settings.name")}</dt>
            <dd>{person.name}</dd>
            {person.email ? (
              <>
                <dt>{t("settings.email")}</dt>
                <dd>{person.email}</dd>
              </>
            ) : null}
          </dl>
          <div className="action-row">
            <Link className="btn" to="/profile">
              <IconUserCircle size={16} aria-hidden />
              {t("settings.profile")}
            </Link>
            {person.me_url ? (
              <a className="btn" href={person.me_url} target="_blank" rel="noopener noreferrer">
                <IconExternalLink size={16} aria-hidden />
                {t("settings.me")}
              </a>
            ) : null}
            <button type="button" className="btn ghost" onClick={() => void signOut()}>
              <IconLogout size={16} aria-hidden />
              {t("menu.logout")}
            </button>
          </div>
          {person.me_url ? <small className="muted">{t("settings.me.help")}</small> : null}
        </Section>
      </div>
    </section>
  );
}
