import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { api } from "../../api/client";
import { keys, mailPath, useMailMessage, useMe, useModels } from "../../api/queries";
import type { MailAccount, MailAddress, MailAssistResult, MailMessage, MailPage } from "../../api/types";
import { Badge, Button, Notice } from "../../frame/controls";
import { Moment, useFormats } from "../../frame/formats";
import { Icon } from "../../frame/Icon";
import { useI18n } from "../../i18n";
import { highestClass } from "../../lib/dataClasses";
import { failureOf, useErrorText } from "../../lib/errors";
import { ErrorMessage, Loading } from "../../frame/states";
import { Markdown } from "../chat/Markdown";
import type { ComposeDraft } from "./Compose";
import {
  displayName,
  formatAddress,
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
            <Badge tone="warning">{t("mail.external")}</Badge>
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
  const formats = useFormats();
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
  // The class of the assistant's requests: what the person types and the mail (named with a
  // refusal by class; work-bff decides it the same way).
  const assistClass = highestClass([models.data?.text_class, models.data?.mail_class]);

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
    return <Loading />;
  }
  if (message.isError) {
    return (
      <div className="mail-read">
        <Button icon="arrow-left" variant="ghost" className="mail-back" onClick={onBack}>
          {t("mail.reader.back")}
        </Button>
        <ErrorMessage failure={failureOf(message.error)} onRetry={() => void message.refetch()} />
      </div>
    );
  }
  const mail: MailMessage = message.data;
  const path = mailPath(account.id, folderId, messageId);

  const reply = (all: boolean, drafted?: string) => {
    const { to, cc } = replyRecipients(mail, account.address, all);
    const quote = quoteBody(mail, t, formats);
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
      setError(errorText(err, assistClass));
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
      setError(errorText(err, assistClass));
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
      <Button icon="arrow-left" variant="ghost" className="mail-back" onClick={onBack}>
        {t("mail.reader.back")}
      </Button>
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
            {external ? <Badge tone="warning">{t("mail.external")}</Badge> : null}
          </div>
          <div className="muted small">
            {sender?.email && sender.name ? `${sender.email} · ` : ""}
            <Moment value={mail.date} />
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
            <Button icon="undo-2" onClick={() => reply(false)}>
              {t("mail.reply")}
            </Button>
            <Button icon="reply-all" onClick={() => reply(true)}>
              {t("mail.replyAll")}
            </Button>
            {canAssist && !mail.too_large ? (
              <Button icon="sparkles" disabled={busy} onClick={() => void draftReply()}>
                {t("mail.draftReply")}
              </Button>
            ) : null}
          </>
        ) : null}
        {canAssist && !mail.too_large ? (
          <Button icon="list" variant="ghost" disabled={busy} onClick={() => void summarize()}>
            {t("mail.summarize")}
          </Button>
        ) : null}
        {canAssist ? (
          <Button icon="messages-square" variant="ghost" onClick={onTalk}>
            {t("mail.conv.talk", { partner })}
          </Button>
        ) : null}
        <Button variant="ghost" onClick={() => void toggleUnread()}>
          {mail.unread ? <Icon name="mail-open" size="sm" /> : <Icon name="mail" size="sm" />}
          {mail.unread ? t("mail.markRead") : t("mail.markUnread")}
        </Button>
      </div>

      {error ? <Notice tone="error">{error}</Notice> : null}
      {busy ? (
        <p className="muted" role="status">
          {t("mail.assist.working", { partner })}
        </p>
      ) : null}
      {summary ? (
        <section className="mail-assist" aria-label={t("mail.summary.title", { partner })}>
          <h3>
            <Icon name="sparkles" size="sm" />
            {t("mail.summary.title", { partner })}
            <small className="muted"> · {t("mail.assist.only")}</small>
          </h3>
          <Markdown text={summary.text} />
        </section>
      ) : null}

      {mail.too_large ? (
        <Notice tone="info">{t("mail.body.tooLarge")}</Notice>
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
            <Icon name="paperclip" size="sm" />
            {t("mail.attachments")}
          </h3>
          <ul>
            {mail.attachments.map((file) => (
              <li key={file.id}>
                <a
                  className="pk-btn"
                  data-pk-variant="ghost"
                  href={`${path}/attachments/${file.id}`}
                  download={file.name}
                  aria-label={t("mail.download", { name: file.name })}
                >
                  <Icon name="download" size="sm" />
                  <span className="ellipsis">{file.name}</span>
                  <small className="muted">{file.size === null || file.size === undefined ? "" : formats.size(file.size)}</small>
                </a>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </article>
  );
}
