// Writing a mail. "Senden …" first shows a confirmation card (concept §7.4): sending is a write
// with an effect outside the workplace, so the person sees recipients and effect once more.

import { IconSend, IconShieldCheck, IconSparkles, IconTrash, IconX } from "@tabler/icons-react";
import { useState, type FormEvent } from "react";

import { api } from "../../api/client";
import { mailPath, useMe, useModels } from "../../api/queries";
import type { MailAccount, MailAssistResult, MailSendInput, MailSendResult } from "../../api/types";
import { useI18n } from "../../i18n";
import { useErrorText } from "../../lib/errors";
import { domainOf, isExternal, parseAddresses } from "./mailText";

export interface ComposeDraft {
  mode: "new" | "reply" | "replyAll";
  to: string;
  cc: string;
  bcc: string;
  subject: string;
  body: string;
  /** The quoted original below an answer. */
  quote?: string;
  replyTo: { folder_id: string; message_id: string } | null;
  /** Opened through "Antwort entwerfen": the draft panel starts open. */
  assist?: boolean;
}

interface Props {
  account: MailAccount;
  draft: ComposeDraft;
  onClose: () => void;
  onSent: (result: MailSendResult, draft: ComposeDraft) => void;
}

export function Compose({ account, draft, onClose, onSent }: Props) {
  const { t, locale } = useI18n();
  const errorText = useErrorText();
  const me = useMe();
  const models = useModels();
  const partner = me.data?.partner_name ?? "papaia";
  const canAssist = (models.data?.models.length ?? 0) > 0;
  const [values, setValues] = useState(draft);
  const [showCc, setShowCc] = useState(Boolean(draft.cc || draft.bcc));
  const [confirming, setConfirming] = useState<MailSendInput | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [hint, setHint] = useState("");
  const [drafting, setDrafting] = useState(false);
  const [assistOpen, setAssistOpen] = useState(Boolean(draft.assist));

  const set = (patch: Partial<ComposeDraft>) => setValues((old) => ({ ...old, ...patch }));
  const dirty =
    values.to !== draft.to ||
    values.cc !== draft.cc ||
    values.bcc !== draft.bcc ||
    values.subject !== draft.subject ||
    values.body !== draft.body;

  const discard = () => {
    if (dirty && !window.confirm(t("mail.compose.discardConfirm"))) return;
    onClose();
  };

  const prepare = (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    const to = parseAddresses(values.to);
    const cc = parseAddresses(values.cc);
    const bcc = parseAddresses(values.bcc);
    const invalid = [...to.invalid, ...cc.invalid, ...bcc.invalid];
    if (invalid.length) {
      setError(t("mail.compose.invalid", { list: invalid.join(", ") }));
      return;
    }
    if (!to.valid.length) {
      setError(t("mail.compose.noRecipient"));
      return;
    }
    setConfirming({
      to: to.valid,
      cc: cc.valid,
      bcc: bcc.valid,
      subject: values.subject.replace(/[\r\n]+/g, " ").trim(),
      body: values.body,
      reply_to: values.replyTo,
    });
  };

  const send = async () => {
    if (!confirming) return;
    setSending(true);
    setError(null);
    try {
      const result = await api<MailSendResult>(`${mailPath(account.id)}/send`, { method: "POST", body: confirming });
      onSent(result, values);
    } catch (err) {
      setError(errorText(err));
      setConfirming(null);
    } finally {
      setSending(false);
    }
  };

  const createDraft = async () => {
    if (!values.replyTo) return;
    setDrafting(true);
    setError(null);
    try {
      const result = await api<MailAssistResult>(
        `${mailPath(account.id, values.replyTo.folder_id, values.replyTo.message_id)}/assist`,
        { method: "POST", body: { task: "reply", hint: hint.trim(), locale } },
      );
      set({ body: values.quote ? `${result.text}\n\n${values.quote}` : result.text });
    } catch (err) {
      setError(errorText(err));
    } finally {
      setDrafting(false);
    }
  };

  if (!account.capabilities.send) {
    return (
      <div className="mail-compose">
        <p className="alert error" role="alert">
          <span>{t("mail.compose.readOnly")}</span>
          <button type="button" className="icon-btn sm" aria-label={t("mail.compose.discard")} onClick={onClose}>
            <IconX size={16} aria-hidden />
          </button>
        </p>
      </div>
    );
  }

  if (confirming) {
    const recipients = [...confirming.to, ...confirming.cc, ...confirming.bcc];
    const external = recipients.filter((r) => isExternal(r, account.address));
    const row = (label: string, list: string[]) =>
      list.length ? (
        <>
          <dt>{label}</dt>
          <dd>
            {list.map((address, index) => (
              <span key={address}>
                {address}
                {isExternal(address, account.address) ? <span className="tag warn">{t("mail.external")}</span> : null}
                {index < list.length - 1 ? ", " : ""}
              </span>
            ))}
          </dd>
        </>
      ) : null;
    return (
      <section className="mail-compose">
        <div className="mail-confirm" role="group" aria-labelledby="mail-confirm-title">
          <h2 id="mail-confirm-title">
            <IconShieldCheck size={18} aria-hidden />
            {t("mail.confirm.title")}
          </h2>
          <dl>
            <dt>{t("mail.confirm.account")}</dt>
            <dd>{account.address}</dd>
            {row(t("mail.to"), confirming.to)}
            {row(t("mail.cc"), confirming.cc)}
            {row(t("mail.bcc"), confirming.bcc)}
            <dt>{t("mail.subject")}</dt>
            <dd>{confirming.subject || t("mail.noSubject")}</dd>
            <dt>{t("mail.confirm.effect")}</dt>
            <dd>
              {t("mail.confirm.effectText", { n: String(recipients.length) })}
              {external.length ? (
                <>
                  {" "}
                  <b>
                    {t("mail.confirm.external", {
                      n: String(external.length),
                      domain: domainOf(account.address),
                    })}
                  </b>
                </>
              ) : null}
            </dd>
          </dl>
          {error ? (
            <p className="alert error" role="alert">
              <span>{error}</span>
            </p>
          ) : null}
          <div className="action-row">
            <button type="button" className="btn primary" disabled={sending} onClick={() => void send()}>
              <IconSend size={16} aria-hidden />
              {sending ? t("mail.sending") : t("mail.confirm.send")}
            </button>
            <button type="button" className="btn" disabled={sending} onClick={() => setConfirming(null)}>
              {t("mail.confirm.edit")}
            </button>
          </div>
        </div>
      </section>
    );
  }

  return (
    <form className="mail-compose" onSubmit={prepare} aria-labelledby="mail-compose-title">
      <h2 id="mail-compose-title">{draft.replyTo ? t("mail.compose.reply") : t("mail.compose.new")}</h2>
      <p className="muted small">
        {t("mail.compose.from")}: {account.sender_name ? `${account.sender_name} <${account.address}>` : account.address}
      </p>

      {draft.replyTo && canAssist ? (
        assistOpen ? (
          <div className="mail-assist">
            <h3>
              <IconSparkles size={16} aria-hidden />
              {t("mail.assist.title", { partner })}
              <small className="muted"> · {t("mail.assist.only")}</small>
            </h3>
            <label className="field wide">
              <span>{t("mail.assist.hint")}</span>
              <input
                className="input"
                value={hint}
                maxLength={2000}
                placeholder={t("mail.assist.hintPlaceholder")}
                onChange={(event) => setHint(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault();
                    void createDraft();
                  }
                }}
              />
            </label>
            <div className="action-row">
              <button type="button" className="btn" disabled={drafting} onClick={() => void createDraft()}>
                <IconSparkles size={16} aria-hidden />
                {drafting
                  ? t("mail.assist.working", { partner })
                  : values.body.trim() !== (values.quote ?? "").trim()
                    ? t("mail.assist.again")
                    : t("mail.assist.create")}
              </button>
            </div>
            <small className="muted">{t("mail.assist.note", { partner })}</small>
          </div>
        ) : (
          <button type="button" className="btn ghost" onClick={() => setAssistOpen(true)}>
            <IconSparkles size={16} aria-hidden />
            {t("mail.draftReply")}
          </button>
        )
      ) : null}

      <label className="field wide">
        <span>{t("mail.to")}</span>
        <input
          className="input"
          value={values.to}
          autoFocus={!draft.replyTo}
          autoComplete="email"
          onChange={(event) => set({ to: event.target.value })}
        />
        <small>{t("mail.compose.toHelp")}</small>
      </label>
      {showCc ? (
        <>
          <label className="field wide">
            <span>{t("mail.cc")}</span>
            <input className="input" value={values.cc} onChange={(event) => set({ cc: event.target.value })} />
          </label>
          <label className="field wide">
            <span>{t("mail.bcc")}</span>
            <input className="input" value={values.bcc} onChange={(event) => set({ bcc: event.target.value })} />
          </label>
        </>
      ) : (
        <button type="button" className="btn ghost xs mail-cc-toggle" onClick={() => setShowCc(true)}>
          {t("mail.compose.showCc")}
        </button>
      )}
      <label className="field wide">
        <span>{t("mail.subject")}</span>
        <input
          className="input"
          value={values.subject}
          maxLength={998}
          onChange={(event) => set({ subject: event.target.value })}
        />
      </label>
      <label className="field wide mail-compose-body">
        <span>{t("mail.compose.body")}</span>
        <textarea
          rows={14}
          value={values.body}
          autoFocus={Boolean(draft.replyTo) && !draft.assist}
          onChange={(event) => set({ body: event.target.value })}
          onFocus={(event) => {
            // An answer starts above the quote.
            if (draft.replyTo && event.target.value === draft.body) event.target.setSelectionRange(0, 0);
          }}
        />
      </label>
      {error ? (
        <p className="alert error" role="alert">
          <span>{error}</span>
        </p>
      ) : null}
      <div className="action-row">
        <button type="submit" className="btn primary">
          <IconSend size={16} aria-hidden />
          {t("mail.compose.send")}
        </button>
        <button type="button" className="btn ghost" onClick={discard}>
          <IconTrash size={16} aria-hidden />
          {t("mail.compose.discard")}
        </button>
      </div>
    </form>
  );
}
