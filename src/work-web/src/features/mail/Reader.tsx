import {
  IconArrowBackUp,
  IconArrowBackUpDouble,
  IconArrowLeft,
  IconDownload,
  IconInfoCircle,
  IconListDetails,
  IconMail,
  IconMailOpened,
  IconMessages,
  IconPaperclip,
  IconSparkles,
} from "@tabler/icons-react";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { api } from "../../api/client";
import { keys, mailPath, useMailMessage, useMe, useModels } from "../../api/queries";
import type { MailAccount, MailAddress, MailAssistResult, MailMessage, MailPage } from "../../api/types";
import { useI18n } from "../../i18n";
import { useErrorText } from "../../lib/errors";
import { Markdown } from "../chat/Markdown";
import type { ComposeDraft } from "./Compose";
import {
  displayName,
  formatAddress,
  formatDateTime,
  formatSize,
  initials,
  isExternal,
  linkify,
  quoteBody,
  replyRecipients,
  replySubject,
} from "./mailText";

/** Plain text with http(s) links; the link shows its address, so it cannot pretend to be another. */
export function MailBody({ text }: { text: string }) {
  return (
    <div className="mail-body">
      {linkify(text).map((segment, index) =>
        segment.kind === "link" ? (
          <a key={index} href={segment.text} target="_blank" rel="noopener noreferrer nofollow">
            {segment.text}
          </a>
        ) : (
          <span key={index}>{segment.text}</span>
        ),
      )}
    </div>
  );
}

function AddressList({ label, items, account }: { label: string; items: MailAddress[]; account: MailAccount }) {
  const { t } = useI18n();
  if (!items.length) return null;
  return (
    <div className="mail-addresses">
      <span className="muted">{label}:</span>{" "}
      {items.map((address, index) => (
        <span key={`${address.email}-${index}`}>
          <span title={address.email}>{displayName(address)}</span>
          {address.email && isExternal(address.email, account.address) ? (
            <span className="tag warn">{t("mail.external")}</span>
          ) : null}
          {index < items.length - 1 ? ", " : ""}
        </span>
      ))}
    </div>
  );
}

interface Props {
  account: MailAccount;
  folderId: string;
  messageId: string;
  onBack: () => void;
  onCompose: (draft: ComposeDraft) => void;
  /** Opens the conversation beside the mailbox. */
  onTalk: () => void;
}

export function Reader({ account, folderId, messageId, onBack, onCompose, onTalk }: Props) {
  const { t, locale } = useI18n();
  const errorText = useErrorText();
  const me = useMe();
  const models = useModels();
  const queryClient = useQueryClient();
  const message = useMailMessage(account.id, folderId, messageId);
  const [summary, setSummary] = useState<MailAssistResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const partner = me.data?.partner_name ?? "papaia";
  const canAssist = (models.data?.models.length ?? 0) > 0;

  // Reading marks the mail as read on the server; the list and the folder counts follow.
  const loadedId = message.data?.id;
  useEffect(() => {
    if (!loadedId) return;
    let wasUnread = false;
    queryClient.setQueriesData<MailPage>({ queryKey: keys.mailMessages(account.id, folderId) }, (page) => {
      if (!page) return page;
      return {
        ...page,
        items: page.items.map((item) => {
          if (item.id !== loadedId) return item;
          wasUnread ||= item.unread;
          return { ...item, unread: false };
        }),
      };
    });
    if (wasUnread) void queryClient.invalidateQueries({ queryKey: keys.mailFolders(account.id) });
  }, [loadedId, account.id, folderId, queryClient]);

  if (message.isPending) {
    return <p className="muted mail-reader-note">{t("mail.reader.loading")}</p>;
  }
  if (message.isError) {
    return (
      <div className="mail-read">
        <button type="button" className="btn ghost mail-back" onClick={onBack}>
          <IconArrowLeft size={16} aria-hidden />
          {t("mail.reader.back")}
        </button>
        <p className="alert error" role="alert">
          <span>{errorText(message.error)}</span>
        </p>
      </div>
    );
  }
  const mail: MailMessage = message.data;
  const path = mailPath(account.id, folderId, messageId);

  const reply = (all: boolean, drafted?: string) => {
    const { to, cc } = replyRecipients(mail, account.address, all);
    const quote = quoteBody(mail, t, locale);
    onCompose({
      mode: all ? "replyAll" : "reply",
      to: to.join(", "),
      cc: cc.join(", "),
      bcc: "",
      subject: replySubject(mail.subject, t("mail.compose.replyPrefix")),
      body: drafted ? `${drafted}\n\n${quote}` : `\n\n${quote}`,
      quote,
      replyTo: { folder_id: folderId, message_id: messageId },
      assist: drafted !== undefined,
    });
  };

  // "Antwort entwerfen" asks for the draft first and opens the reply with it.
  const draftReply = async () => {
    setBusy(true);
    setError(null);
    try {
      const result = await api<MailAssistResult>(`${path}/assist`, {
        method: "POST",
        body: { task: "reply", locale },
      });
      reply(false, result.text);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const summarize = async () => {
    setBusy(true);
    setError(null);
    try {
      setSummary(
        await api<MailAssistResult>(`${path}/assist`, { method: "POST", body: { task: "summary", locale } }),
      );
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const toggleUnread = async () => {
    const unread = !mail.unread;
    try {
      await api(path, { method: "PATCH", body: { unread } });
    } catch (err) {
      setError(errorText(err));
      return;
    }
    queryClient.setQueryData<MailMessage>(keys.mailMessage(account.id, folderId, messageId), (old) =>
      old ? { ...old, unread } : old,
    );
    queryClient.setQueriesData<MailPage>({ queryKey: keys.mailMessages(account.id, folderId) }, (page) =>
      page ? { ...page, items: page.items.map((i) => (i.id === messageId ? { ...i, unread } : i)) } : page,
    );
    void queryClient.invalidateQueries({ queryKey: keys.mailFolders(account.id) });
  };

  const sender = mail.sender;
  const external = sender?.email ? isExternal(sender.email, account.address) : false;

  return (
    <article className="mail-read" aria-labelledby="mail-subject">
      <button type="button" className="btn ghost mail-back" onClick={onBack}>
        <IconArrowLeft size={16} aria-hidden />
        {t("mail.reader.back")}
      </button>
      <h2 id="mail-subject" className="mail-subject">
        {mail.subject || t("mail.noSubject")}
      </h2>
      <div className="mail-head">
        <span className="avatar mail-avatar" aria-hidden>
          {initials(sender)}
        </span>
        <div className="mail-head-text">
          <div>
            <b>{displayName(sender) || t("mail.unknownSender")}</b>{" "}
            {external ? <span className="tag warn">{t("mail.external")}</span> : null}
          </div>
          <div className="muted small">
            {sender?.email && sender.name ? `${sender.email} · ` : ""}
            {mail.date ? formatDateTime(locale, mail.date) : ""}
          </div>
          <AddressList label={t("mail.to")} items={mail.to} account={account} />
          <AddressList label={t("mail.cc")} items={mail.cc} account={account} />
          {mail.reply_to.length ? (
            <div className="mail-addresses muted small">
              Reply-To: {mail.reply_to.map((a) => formatAddress(a)).join(", ")}
            </div>
          ) : null}
        </div>
      </div>

      <div className="mail-actions" role="toolbar" aria-label={t("mail.title")}>
        {account.capabilities.send ? (
          <>
            <button type="button" className="btn" onClick={() => reply(false)}>
              <IconArrowBackUp size={16} aria-hidden />
              {t("mail.reply")}
            </button>
            <button type="button" className="btn" onClick={() => reply(true)}>
              <IconArrowBackUpDouble size={16} aria-hidden />
              {t("mail.replyAll")}
            </button>
            {canAssist && !mail.too_large ? (
              <button type="button" className="btn" disabled={busy} onClick={() => void draftReply()}>
                <IconSparkles size={16} aria-hidden />
                {t("mail.draftReply")}
              </button>
            ) : null}
          </>
        ) : null}
        {canAssist && !mail.too_large ? (
          <button type="button" className="btn ghost" disabled={busy} onClick={() => void summarize()}>
            <IconListDetails size={16} aria-hidden />
            {t("mail.summarize")}
          </button>
        ) : null}
        {canAssist ? (
          <button type="button" className="btn ghost" onClick={onTalk}>
            <IconMessages size={16} aria-hidden />
            {t("mail.conv.talk", { partner })}
          </button>
        ) : null}
        <button type="button" className="btn ghost" onClick={() => void toggleUnread()}>
          {mail.unread ? <IconMailOpened size={16} aria-hidden /> : <IconMail size={16} aria-hidden />}
          {mail.unread ? t("mail.markRead") : t("mail.markUnread")}
        </button>
      </div>

      {error ? (
        <p className="alert error" role="alert">
          <span>{error}</span>
        </p>
      ) : null}
      {busy ? (
        <p className="muted" role="status">
          {t("mail.assist.working", { partner })}
        </p>
      ) : null}
      {summary ? (
        <section className="mail-assist" aria-label={t("mail.summary.title", { partner })}>
          <h3>
            <IconSparkles size={16} aria-hidden />
            {t("mail.summary.title", { partner })}
            <small className="muted"> · {t("mail.assist.only")}</small>
          </h3>
          <Markdown text={summary.text} />
        </section>
      ) : null}

      {mail.too_large ? (
        <p className="alert info">
          <IconInfoCircle size={16} aria-hidden />
          <span>{t("mail.body.tooLarge")}</span>
        </p>
      ) : mail.body ? (
        <MailBody text={mail.body} />
      ) : (
        <p className="muted">{t("mail.body.empty")}</p>
      )}
      {mail.body_source === "html" ? <p className="muted small">{t("mail.body.html")}</p> : null}
      {mail.truncated ? <p className="muted small">{t("mail.body.truncated")}</p> : null}

      {mail.attachments.length ? (
        <section className="mail-attachments" aria-labelledby="mail-attachments">
          <h3 id="mail-attachments">
            <IconPaperclip size={16} aria-hidden />
            {t("mail.attachments")}
          </h3>
          <ul>
            {mail.attachments.map((file) => (
              <li key={file.id}>
                <a
                  className="btn ghost"
                  href={`${path}/attachments/${file.id}`}
                  download={file.name}
                  aria-label={t("mail.download", { name: file.name })}
                >
                  <IconDownload size={16} aria-hidden />
                  <span className="ellipsis">{file.name}</span>
                  <small className="muted">{formatSize(locale, file.size)}</small>
                </a>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </article>
  );
}
