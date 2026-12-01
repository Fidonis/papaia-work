// Mail accounts of the person. Configured in the workplace for now; they move to papaia Me
// once its responsibilities are settled (concept §6.2, D11).

import { useQueryClient } from "@tanstack/react-query";
import { IconCloud, IconMail, IconPencil, IconPlugConnected, IconPlus, IconTrash } from "@tabler/icons-react";
import { useState, type FormEvent } from "react";

import { api } from "../../api/client";
import { keys, useMailAccounts } from "../../api/queries";
import type { MailAccount, MailAccountInput, MailInfo, MailSecurity, MailServerInput } from "../../api/types";
import { useI18n, type MessageKey } from "../../i18n";
import { useErrorText } from "../../lib/errors";
import { domainOf } from "../mail/mailText";

type Kind = "imap" | "pop3";

const DEFAULT_PORTS: Record<Kind | "smtp", Record<MailSecurity, number>> = {
  imap: { ssl: 993, starttls: 143, none: 143 },
  pop3: { ssl: 995, starttls: 110, none: 110 },
  smtp: { ssl: 465, starttls: 587, none: 25 },
};

interface ServerForm {
  host: string;
  port: string;
  security: MailSecurity;
  username: string;
  password: string;
}

interface Form {
  kind: Kind;
  label: string;
  address: string;
  sender_name: string;
  incoming: ServerForm;
  send: boolean;
  outgoing: ServerForm;
  outgoing_same_login: boolean;
  save_sent: boolean;
}

function emptyForm(kind: Kind, senderName: string): Form {
  return {
    kind,
    label: "",
    address: "",
    sender_name: senderName,
    incoming: { host: "", port: String(DEFAULT_PORTS[kind].ssl), security: "ssl", username: "", password: "" },
    send: true,
    outgoing: { host: "", port: String(DEFAULT_PORTS.smtp.starttls), security: "starttls", username: "", password: "" },
    outgoing_same_login: true,
    save_sent: kind === "imap",
  };
}

function formOf(account: MailAccount): Form {
  const kind = account.kind === "pop3" ? "pop3" : "imap";
  const base = emptyForm(kind, account.sender_name);
  const server = (value: MailAccount["incoming"], fallback: ServerForm): ServerForm =>
    value ? { ...value, port: String(value.port), password: "" } : fallback;
  return {
    ...base,
    label: account.label,
    address: account.address,
    incoming: server(account.incoming, base.incoming),
    send: account.outgoing !== null,
    outgoing: server(account.outgoing, base.outgoing),
    outgoing_same_login: account.outgoing_same_login,
    save_sent: account.save_sent,
  };
}

function toInput(form: Form): MailAccountInput {
  const server = (value: ServerForm): MailServerInput => ({
    host: value.host.trim(),
    port: Number(value.port),
    security: value.security,
    username: value.username.trim(),
    password: value.password,
  });
  return {
    kind: form.kind,
    label: form.label.trim(),
    address: form.address.trim(),
    sender_name: form.sender_name.trim(),
    incoming: server(form.incoming),
    outgoing: form.send ? server(form.outgoing) : null,
    outgoing_same_login: form.outgoing_same_login,
    save_sent: form.kind === "imap" && form.save_sent,
  };
}

function ServerFields({
  id,
  legend,
  value,
  protocol,
  plaintext,
  editing,
  credentials,
  onChange,
}: {
  id: string;
  legend: string;
  value: ServerForm;
  protocol: Kind | "smtp";
  plaintext: boolean;
  editing: boolean;
  credentials: boolean;
  onChange: (value: ServerForm) => void;
}) {
  const { t } = useI18n();
  const changeSecurity = (security: MailSecurity) => {
    const defaults = DEFAULT_PORTS[protocol];
    // A port the person left at the default follows the encryption.
    const port = Object.values(defaults).map(String).includes(value.port) ? String(defaults[security]) : value.port;
    onChange({ ...value, security, port });
  };
  return (
    <fieldset className="mail-server">
      <legend>{legend}</legend>
      <div className="mail-server-grid">
        <label className="field wide">
          <span>{t("settings.mail.host")}</span>
          <input
            id={`${id}-host`}
            className="input"
            required
            value={value.host}
            autoComplete="off"
            spellCheck={false}
            placeholder={protocol === "smtp" ? "smtp.example.org" : `${protocol === "pop3" ? "pop" : "imap"}.example.org`}
            onChange={(event) => onChange({ ...value, host: event.target.value })}
          />
        </label>
        <label className="field">
          <span>{t("settings.mail.port")}</span>
          <input
            className="input"
            required
            inputMode="numeric"
            pattern="[0-9]{1,5}"
            value={value.port}
            onChange={(event) => onChange({ ...value, port: event.target.value })}
          />
        </label>
        <label className="field">
          <span>{t("settings.mail.security")}</span>
          <select value={value.security} onChange={(event) => changeSecurity(event.target.value as MailSecurity)}>
            <option value="ssl">{t("settings.mail.security.ssl")}</option>
            <option value="starttls">{t("settings.mail.security.starttls")}</option>
            {plaintext || value.security === "none" ? (
              <option value="none">{t("settings.mail.security.none")}</option>
            ) : null}
          </select>
        </label>
      </div>
      {credentials ? (
        <div className="mail-server-grid two">
          <label className="field wide">
            <span>{t("settings.mail.username")}</span>
            <input
              className="input"
              value={value.username}
              autoComplete="off"
              spellCheck={false}
              onChange={(event) => onChange({ ...value, username: event.target.value })}
            />
            <small>{t("settings.mail.usernameHelp")}</small>
          </label>
          <label className="field wide">
            <span>{t("settings.mail.password")}</span>
            <input
              className="input"
              type="password"
              value={value.password}
              required={!editing && protocol !== "smtp"}
              autoComplete="new-password"
              onChange={(event) => onChange({ ...value, password: event.target.value })}
            />
            {editing ? <small>{t("settings.mail.passwordKeep")}</small> : null}
          </label>
        </div>
      ) : null}
    </fieldset>
  );
}

function AccountForm({
  initial,
  accountId,
  mail,
  onDone,
  onCancel,
}: {
  initial: Form;
  accountId: string | null;
  mail: MailInfo;
  onDone: (account: MailAccount) => void;
  onCancel: () => void;
}) {
  const { t } = useI18n();
  const errorText = useErrorText();
  const [form, setForm] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const editing = accountId !== null;
  const kindLabel = t(`settings.mail.kind.${form.kind}` as MessageKey);

  const set = (patch: Partial<Form>) => setForm((old) => ({ ...old, ...patch }));

  // Suggest the usual server names once the address is known.
  const suggest = () => {
    const domain = domainOf(form.address);
    if (!domain) return;
    setForm((old) => ({
      ...old,
      incoming: old.incoming.host
        ? old.incoming
        : { ...old.incoming, host: `${old.kind === "pop3" ? "pop" : "imap"}.${domain}` },
      outgoing: old.outgoing.host ? old.outgoing : { ...old.outgoing, host: `smtp.${domain}` },
    }));
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const body = toInput(form);
      const saved = editing
        ? await api<MailAccount>(`/api/v1/mail/accounts/${accountId}`, { method: "PUT", body })
        : await api<MailAccount>("/api/v1/mail/accounts", { method: "POST", body });
      onDone(saved);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="mail-account-form" onSubmit={(event) => void submit(event)} aria-busy={busy}>
      <h3>{editing ? t("settings.mail.titleEdit") : t("settings.mail.titleNew", { kind: kindLabel })}</h3>
      <div className="mail-server-grid two">
        <label className="field wide">
          <span>{t("settings.mail.address")}</span>
          <input
            className="input"
            type="email"
            required
            autoComplete="email"
            value={form.address}
            onChange={(event) => set({ address: event.target.value })}
            onBlur={suggest}
          />
        </label>
        <label className="field wide">
          <span>{t("settings.mail.senderName")}</span>
          <input className="input" value={form.sender_name} maxLength={200} onChange={(event) => set({ sender_name: event.target.value })} />
        </label>
        <label className="field wide">
          <span>{t("settings.mail.label")}</span>
          <input
            className="input"
            value={form.label}
            maxLength={200}
            placeholder={t("settings.mail.labelPlaceholder")}
            onChange={(event) => set({ label: event.target.value })}
          />
        </label>
      </div>

      <ServerFields
        id="incoming"
        legend={t("settings.mail.incoming", { kind: kindLabel })}
        value={form.incoming}
        protocol={form.kind}
        plaintext={mail.plaintext}
        editing={editing}
        credentials
        onChange={(incoming) => set({ incoming })}
      />
      {form.kind === "pop3" ? <p className="muted small">{t("settings.mail.pop3Note")}</p> : null}

      <label className="switch-row">
        <span>
          <b>{t("settings.mail.send")}</b>
          <small>{t("settings.mail.send.help")}</small>
        </span>
        <input type="checkbox" role="switch" checked={form.send} onChange={(event) => set({ send: event.target.checked })} />
        <i className="switch" aria-hidden />
      </label>
      {form.send ? (
        <>
          <ServerFields
            id="outgoing"
            legend={t("settings.mail.outgoing")}
            value={form.outgoing}
            protocol="smtp"
            plaintext={mail.plaintext}
            editing={editing}
            credentials={!form.outgoing_same_login}
            onChange={(outgoing) => set({ outgoing })}
          />
          <label className="switch-row">
            <span>
              <b>{t("settings.mail.sameLogin")}</b>
            </span>
            <input
              type="checkbox"
              role="switch"
              checked={form.outgoing_same_login}
              onChange={(event) => set({ outgoing_same_login: event.target.checked })}
            />
            <i className="switch" aria-hidden />
          </label>
          {form.kind === "imap" ? (
            <label className="switch-row">
              <span>
                <b>{t("settings.mail.saveSent")}</b>
                <small>{t("settings.mail.saveSent.help")}</small>
              </span>
              <input
                type="checkbox"
                role="switch"
                checked={form.save_sent}
                onChange={(event) => set({ save_sent: event.target.checked })}
              />
              <i className="switch" aria-hidden />
            </label>
          ) : null}
        </>
      ) : null}

      {error ? (
        <p className="alert error" role="alert">
          <span>{error}</span>
        </p>
      ) : null}
      <div className="row-end">
        <button type="button" className="btn ghost" disabled={busy} onClick={onCancel}>
          {t("settings.mail.cancel")}
        </button>
        <button type="submit" className="btn primary" disabled={busy}>
          {busy ? t("settings.mail.checking") : t("settings.mail.save")}
        </button>
      </div>
    </form>
  );
}

export interface Notice {
  ok: boolean;
  text: string;
}

export function MailAccounts({
  mail,
  personName,
  initialNotice,
}: {
  mail: MailInfo;
  personName: string;
  /** The result of the sign-in at Microsoft, when the page was opened by its redirect. */
  initialNotice: Notice | null;
}) {
  const { t } = useI18n();
  const errorText = useErrorText();
  const queryClient = useQueryClient();
  const accounts = useMailAccounts(mail.enabled);
  const [editing, setEditing] = useState<{ form: Form; id: string | null } | null>(null);
  const [connecting, setConnecting] = useState(false);
  const [notice, setNotice] = useState<Notice | null>(initialNotice);
  const report = (ok: boolean, text: string) => setNotice({ ok, text });

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: keys.mailAccounts });
    void queryClient.invalidateQueries({ queryKey: ["mail-folders"] });
    void queryClient.invalidateQueries({ queryKey: ["mail-messages"] });
  };

  const connectOutlook = async () => {
    setConnecting(true);
    try {
      const { url } = await api<{ url: string }>("/api/v1/mail/oauth/microsoft", { method: "POST" });
      window.location.assign(url);
    } catch (err) {
      setConnecting(false);
      report(false, errorText(err));
    }
  };

  const remove = async (account: MailAccount) => {
    if (!window.confirm(t("settings.mail.removeConfirm", { name: account.label || account.address }))) return;
    try {
      await api(`/api/v1/mail/accounts/${account.id}`, { method: "DELETE" });
      refresh();
      report(true, t("settings.mail.removed"));
    } catch (err) {
      report(false, errorText(err));
    }
  };

  const list = accounts.data?.items ?? [];

  return (
    <section className="card settings-section" aria-labelledby="s-mail" id="mail">
      <h2 id="s-mail">{t("settings.mail")}</h2>
      <p className="muted">{t("settings.mail.lead")}</p>
      <p className={notice?.ok === false ? "status error" : "status"} role="status" aria-live="polite">
        {notice?.text ?? ""}
      </p>
      {accounts.isError ? (
        <p className="alert error" role="alert">
          <span>{errorText(accounts.error)}</span>
        </p>
      ) : null}
      {accounts.isSuccess && !list.length && !editing ? <p className="muted">{t("settings.mail.empty")}</p> : null}
      {list.length ? (
        <ul className="mail-account-list">
          {list.map((account) => (
            <li key={account.id}>
              {account.kind === "outlook" ? <IconCloud size={18} aria-hidden /> : <IconMail size={18} aria-hidden />}
              <span className="mail-account-name">
                <b className="ellipsis">{account.label || account.address}</b>
                <small className="muted ellipsis">
                  {account.label ? `${account.address} · ` : ""}
                  {t(`settings.mail.kind.${account.kind}` as MessageKey)}
                  {account.incoming ? ` · ${account.incoming.host}` : ""}
                </small>
              </span>
              {!account.capabilities.send ? <span className="tag subtle">{t("settings.mail.readOnly")}</span> : null}
              {account.kind === "outlook" ? (
                <button type="button" className="btn ghost xs" disabled={connecting} onClick={() => void connectOutlook()}>
                  <IconPlugConnected size={14} aria-hidden />
                  {t("settings.mail.reconnect")}
                </button>
              ) : (
                <button
                  type="button"
                  className="btn ghost xs"
                  onClick={() => {
                    setNotice(null);
                    setEditing({ form: formOf(account), id: account.id });
                  }}
                >
                  <IconPencil size={14} aria-hidden />
                  {t("settings.mail.edit")}
                </button>
              )}
              <button
                type="button"
                className="icon-btn xs"
                aria-label={`${t("settings.mail.remove")}: ${account.label || account.address}`}
                title={t("settings.mail.remove")}
                onClick={() => void remove(account)}
              >
                <IconTrash size={14} aria-hidden />
              </button>
            </li>
          ))}
        </ul>
      ) : null}

      {editing ? (
        <AccountForm
          key={editing.id ?? editing.form.kind}
          initial={editing.form}
          accountId={editing.id}
          mail={mail}
          onCancel={() => setEditing(null)}
          onDone={() => {
            setEditing(null);
            refresh();
            report(true, t("settings.mail.saved"));
          }}
        />
      ) : (
        <div className="action-row">
          <button
            type="button"
            className="btn"
            onClick={() => {
              setNotice(null);
              setEditing({ form: emptyForm("imap", personName), id: null });
            }}
          >
            <IconPlus size={16} aria-hidden />
            {t("settings.mail.addImap")}
          </button>
          <button
            type="button"
            className="btn"
            onClick={() => {
              setNotice(null);
              setEditing({ form: emptyForm("pop3", personName), id: null });
            }}
          >
            <IconPlus size={16} aria-hidden />
            {t("settings.mail.addPop3")}
          </button>
          {mail.outlook ? (
            <button type="button" className="btn" disabled={connecting} onClick={() => void connectOutlook()}>
              <IconCloud size={16} aria-hidden />
              {t("settings.mail.connectOutlook")}
            </button>
          ) : null}
        </div>
      )}
      {mail.outlook && !editing ? <small className="muted">{t("settings.mail.outlookNote")}</small> : null}
    </section>
  );
}
