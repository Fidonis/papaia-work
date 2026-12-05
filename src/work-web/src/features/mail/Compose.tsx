// Writing a mail. "Senden …" first shows a confirmation card (concept §7.4): sending is a write
// with an effect outside the workplace, so the person sees recipients and effect once more.

import { useState, type FormEvent } from "react";

import { api } from "../../api/client";
import { mailPath, useMe, useModels } from "../../api/queries";
import type { MailAccount, MailAssistResult, MailSendInput, MailSendResult } from "../../api/types";
import { Badge, Button, Field, IconButton, Notice } from "../../frame/controls";
import { DiscardDialog } from "../../frame/dialog";
import { Icon } from "../../frame/Icon";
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

  // Unsaved changes: pattern 2's question before they go.
  const [discarding, setDiscarding] = useState(false);
  const discard = () => (dirty ? setDiscarding(true) : onClose());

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
        <Notice tone="error" action={<IconButton label={t("mail.compose.discard")} icon="close" onClick={onClose} />}>
          {t("mail.compose.readOnly")}
        </Notice>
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
                {isExternal(address, account.address) ? <Badge tone="warning">{t("mail.external")}</Badge> : null}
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
            <Icon name="shield-check" />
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
          {error ? <Notice tone="error">{error}</Notice> : null}
          <div className="pk-form-actions">
            <Button icon="send" variant="primary" disabled={sending} onClick={() => void send()}>
              {sending ? t("mail.sending") : t("mail.confirm.send")}
            </Button>
            <Button disabled={sending} onClick={() => setConfirming(null)}>
              {t("mail.confirm.edit")}
            </Button>
          </div>
        </div>
      </section>
    );
  }

  return (
    <form className="pk-stack mail-compose" onSubmit={prepare} aria-labelledby="mail-compose-title">
      <h2 id="mail-compose-title">{draft.replyTo ? t("mail.compose.reply") : t("mail.compose.new")}</h2>
      <p className="muted small">
        {t("mail.compose.from")}: {account.sender_name ? `${account.sender_name} <${account.address}>` : account.address}
      </p>

      {draft.replyTo && canAssist ? (
        assistOpen ? (
          <div className="mail-assist">
            <h3>
              <Icon name="sparkles" size="sm" />
              {t("mail.assist.title", { partner })}
              <small className="muted"> · {t("mail.assist.only")}</small>
            </h3>
            <Field label={t("mail.assist.hint")}>
              {(control) => (
                <input
                  {...control}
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
              )}
            </Field>
            <div className="pk-cluster">
              <Button icon="sparkles" disabled={drafting} onClick={() => void createDraft()}>
                {drafting
                  ? t("mail.assist.working", { partner })
                  : values.body.trim() !== (values.quote ?? "").trim()
                    ? t("mail.assist.again")
                    : t("mail.assist.create")}
              </Button>
            </div>
            <small className="muted">{t("mail.assist.note", { partner })}</small>
          </div>
        ) : (
          <Button icon="sparkles" variant="ghost" onClick={() => setAssistOpen(true)}>
            {t("mail.draftReply")}
          </Button>
        )
      ) : null}

      <Field label={t("mail.to")} hint={t("mail.compose.toHelp")}>
        {(control) => (
          <input
            {...control}
            value={values.to}
            autoFocus={!draft.replyTo}
            autoComplete="email"
            onChange={(event) => set({ to: event.target.value })}
          />
        )}
      </Field>
      {showCc ? (
        <>
          <Field label={t("mail.cc")}>
            {(control) => <input {...control} value={values.cc} onChange={(event) => set({ cc: event.target.value })} />}
          </Field>
          <Field label={t("mail.bcc")}>
            {(control) => <input {...control} value={values.bcc} onChange={(event) => set({ bcc: event.target.value })} />}
          </Field>
        </>
      ) : (
        <Button variant="ghost" size="sm" className="mail-cc-toggle" onClick={() => setShowCc(true)}>
          {t("mail.compose.showCc")}
        </Button>
      )}
      <Field label={t("mail.subject")}>
        {(control) => (
          <input
            {...control}
            value={values.subject}
            maxLength={998}
            onChange={(event) => set({ subject: event.target.value })}
          />
        )}
      </Field>
      <Field label={t("mail.compose.body")} className="mail-compose-body">
        {(control) => (
          <textarea
            {...control}
            rows={14}
            value={values.body}
            autoFocus={Boolean(draft.replyTo) && !draft.assist}
            onChange={(event) => set({ body: event.target.value })}
            onFocus={(event) => {
              // An answer starts above the quote.
              if (draft.replyTo && event.target.value === draft.body) event.target.setSelectionRange(0, 0);
            }}
          />
        )}
      </Field>
      {error ? <Notice tone="error">{error}</Notice> : null}
      <div className="pk-form-actions">
        <Button icon="send" variant="primary" type="submit">
          {t("mail.compose.send")}
        </Button>
        <Button icon="trash-2" variant="ghost" onClick={discard}>
          {t("mail.compose.discard")}
        </Button>
      </div>
      {discarding ? <DiscardDialog id="work-mail-discard" onKeep={() => setDiscarding(false)} onDiscard={onClose} /> : null}
    </form>
  );
}
