import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link } from "react-router";

import { ApiError, api } from "../../api/client";
import { keys, useMe, useModelName, useModels, useSaveSettings } from "../../api/queries";
import type { PersonalSettings } from "../../api/types";
import { Button, Check, Field } from "../../frame/controls";
import { ConfirmDialog } from "../../frame/dialog";
import { Icon } from "../../frame/Icon";
import { SignOutForm } from "../../frame/parts";
import { useI18n, type MessageKey } from "../../i18n";
import { useErrorText } from "../../lib/errors";
import { MemoryLink } from "../chat/MemoryChoice";
import { RetentionNote } from "../chat/Retention";
import { Section } from "./Section";

const NOTE_MAX = 2000;

/** A setting that is on or off: the kit's check box, announced as a switch. */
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
  return <Check role="switch" label={label} hint={help} checked={checked} onChange={(e) => onChange(e.target.checked)} />;
}

/**
 * The workplace's own settings, only where papaia Me is not installed (with papaia Me the
 * route leaves for Me's page of the workplace). Mailboxes and tool sign-ins are on the page
 * Konten und Anmeldungen (`/connections`) in both cases.
 */
export function SettingsPage() {
  const { t } = useI18n();
  const errorText = useErrorText();
  const me = useMe();
  const models = useModels();
  const nameOf = useModelName();
  const save = useSaveSettings();
  const queryClient = useQueryClient();
  const [status, setStatus] = useState<{ ok: boolean; text: string } | null>(null);
  // The removal the dialog asks about: its address, question and button.
  const [asking, setAsking] = useState<{ path: string; question: MessageKey; label: MessageKey } | null>(null);

  const settings = me.data?.settings;
  const partner = me.data?.partner_name ?? "papaia";
  const [about, setAbout] = useState(settings?.about_me ?? "");
  const [style, setStyle] = useState(settings?.answer_style ?? "");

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

  const removeAll = async (path: string) => {
    setAsking(null);
    try {
      const { deleted } = await api<{ deleted: number }>(path, { method: "DELETE" });
      // Nothing deleted stays in the pages of /c or in a result of its search.
      queryClient.removeQueries({ queryKey: keys.conversationPages });
      queryClient.removeQueries({ queryKey: keys.conversationSearch });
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
    <section className="page">
      <div className="page-inner narrow">
        <p className="pk-lead">{t("settings.lead")}</p>
        <p className={status?.ok === false ? "status error" : "status"} role="status" aria-live="polite">
          {status?.text ?? ""}
        </p>

        <Section id="s-conversation" title={t("settings.conversation")}>
          {list.length >= 2 ? (
            <Field label={t("settings.model")} hint={t("settings.model.help")}>
              {(control) => (
                <select
                  {...control}
                  value={settings.default_model && list.includes(settings.default_model) ? settings.default_model : ""}
                  onChange={(e) => void change({ default_model: e.target.value || null })}
                >
                  <option value="">{t("settings.model.org", { model: nameOf(orgDefault) })}</option>
                  {list.map((model) => (
                    <option key={model} value={model}>
                      {nameOf(model)}
                    </option>
                  ))}
                </select>
              )}
            </Field>
          ) : list.length === 1 ? (
            <p className="muted">{t("settings.model.single", { model: nameOf(list[0] ?? "") })}</p>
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
          {person.memory ? (
            <p className="muted">
              {t("settings.notes.memory")} <MemoryLink />
            </p>
          ) : null}
          <Switch
            label={t("settings.notes.enabled")}
            checked={settings.notes_enabled}
            onChange={(notes_enabled) => void change({ notes_enabled })}
          />
          <form className="pk-stack" onSubmit={(event) => void saveNotes(event)}>
            <Field
              label={t("settings.aboutMe", { partner })}
              hint={t("settings.chars", { n: String(about.length), max: String(NOTE_MAX) })}
            >
              {(control) => (
                <textarea
                  {...control}
                  rows={3}
                  maxLength={NOTE_MAX}
                  value={about}
                  placeholder={t("settings.aboutMe.placeholder")}
                  onChange={(e) => setAbout(e.target.value)}
                />
              )}
            </Field>
            <Field
              label={t("settings.answerStyle", { partner })}
              hint={t("settings.chars", { n: String(style.length), max: String(NOTE_MAX) })}
            >
              {(control) => (
                <textarea
                  {...control}
                  rows={3}
                  maxLength={NOTE_MAX}
                  value={style}
                  placeholder={t("settings.answerStyle.placeholder")}
                  onChange={(e) => setStyle(e.target.value)}
                />
              )}
            </Field>
            <div className="pk-form-actions">
              <Button variant="primary" type="submit" disabled={!notesDirty}>
                {t("settings.save")}
              </Button>
            </div>
          </form>
        </Section>

        {person.mail.enabled || person.mcp ? (
          <Section id="s-connections" title={t("settings.connections")} lead={t("settings.connections.lead")}>
            <div className="pk-cluster">
              <Link className="pk-btn" data-pk-variant="secondary" to="/connections">
                {t("settings.connections.open")}
              </Link>
            </div>
          </Section>
        ) : null}

        <Section id="s-data" title={t("settings.data")} lead={t("settings.data.lead")}>
          <RetentionNote />
          <div className="pk-cluster">
            <a className="pk-btn" data-pk-variant="secondary" href="/api/v1/me/export" download>
              <Icon name="download" size="sm" />
              {t("settings.export")}
            </a>
            <small className="muted">{t("settings.export.help")}</small>
          </div>
          <div className="pk-cluster">
            <Button
              icon="trash-2"
              variant="danger"
              onClick={() => setAsking({ path: "/api/v1/conversations", question: "settings.deleteConversations.confirm", label: "settings.deleteConversations" })}
            >
              {t("settings.deleteConversations")}
            </Button>
            <Button
              icon="trash-2"
              variant="danger"
              onClick={() => setAsking({ path: "/api/v1/analyses", question: "settings.deleteAnalyses.confirm", label: "settings.deleteAnalyses" })}
            >
              {t("settings.deleteAnalyses")}
            </Button>
            {person.mail.enabled ? (
              <Button
                icon="trash-2"
                variant="danger"
                onClick={() => setAsking({ path: "/api/v1/mail/accounts", question: "settings.deleteMail.confirm", label: "settings.deleteMail" })}
              >
                {t("settings.deleteMail")}
              </Button>
            ) : null}
          </div>
          {asking ? (
            <ConfirmDialog
              id="work-remove-all"
              title={t(asking.question)}
              confirm={t(asking.label)}
              onCancel={() => setAsking(null)}
              onConfirm={() => void removeAll(asking.path)}
            />
          ) : null}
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
          <div className="pk-cluster">
            <Link className="pk-btn" data-pk-variant="secondary" to="/profile">
              <Icon name="me" size="sm" />
              {t("settings.profile")}
            </Link>
            {person.me_url ? (
              <a className="pk-btn" data-pk-variant="secondary" href={person.me_url} target="_blank" rel="noopener noreferrer">
                <Icon name="external-link" size="sm" />
                {t("settings.me")}
              </a>
            ) : null}
            <SignOutForm />
          </div>
          {person.me_url ? <small className="muted">{t("settings.me.help")}</small> : null}
        </Section>
      </div>
    </section>
  );
}
