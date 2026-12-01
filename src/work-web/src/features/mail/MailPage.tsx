// The mail module (concept §10.3): folders, message list and reading pane, the layout people
// know from desktop mail clients, and beside them the conversation with the partner, who sees
// the open folder and mail with every question (like the conversation of an analysis).
// Narrower screens move the folders into a select and show fewer panes at a time.

import {
  IconAlertOctagon,
  IconArchive,
  IconFileText,
  IconFolder,
  IconInbox,
  IconMail,
  IconPencilPlus,
  IconSend,
  IconSettings,
  IconTrash,
} from "@tabler/icons-react";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState, type CSSProperties } from "react";
import { Link, Navigate, NavLink, useNavigate, useParams } from "react-router";

import {
  keys,
  useMailAccounts,
  useMailConversation,
  useMailFolders,
  useMailMessage,
  useMe,
  useModels,
  type MailFilter,
} from "../../api/queries";
import type { FolderRole, MailAccount, MailFolder, MailMessage, MailSendResult } from "../../api/types";
import { useI18n } from "../../i18n";
import { useErrorText } from "../../lib/errors";
import {
  ChatLauncher,
  ChatPanelHead,
  ChatResizeHandle,
  mediaMatches,
  useChatPanel,
  useChatWidth,
} from "../chat/ChatPanel";
import { ConversationView } from "../chat/ConversationView";
import { CodeRenderersProvider, type CodeRenderers } from "../chat/Markdown";
import { ConversationModelSelect } from "../chat/ModelSelect";
import { useIsRunning } from "../chat/turns";
import { Compose, type ComposeDraft } from "./Compose";
import { MailDraftCard } from "./MailDraftCard";
import {
  accountName,
  folderName,
  parseMailDraft,
  quoteBody,
  replyRecipients,
  replySubject,
  type MailDraft,
} from "./mailText";
import { MessageList } from "./MessageList";
import { Reader } from "./Reader";

const WIDE = "(min-width: 1440px)";
const TWO_PANES = "(min-width: 1100px)";

const ROLE_ICONS: Record<FolderRole, typeof IconInbox> = {
  inbox: IconInbox,
  drafts: IconFileText,
  sent: IconSend,
  archive: IconArchive,
  junk: IconAlertOctagon,
  trash: IconTrash,
};

function Centered({ title, text, children }: { title: string; text: string; children?: React.ReactNode }) {
  return (
    <section className="page" aria-labelledby="mail-title">
      <div className="page-inner narrow mail-empty">
        <IconMail size={32} aria-hidden />
        <h1 id="mail-title" className="page-title">
          {title}
        </h1>
        <p className="lead">{text}</p>
        {children}
      </div>
    </section>
  );
}

function FolderList({
  account,
  folders,
  folderId,
  onNavigate,
}: {
  account: MailAccount;
  folders: MailFolder[];
  folderId: string | undefined;
  onNavigate: () => void;
}) {
  const { t } = useI18n();
  return (
    <ul className="mail-folder-list">
      {folders.map((folder) => {
        const Icon = folder.role ? ROLE_ICONS[folder.role] : IconFolder;
        const name = folderName(t, folder);
        const content = (
          <>
            <Icon size={16} aria-hidden />
            <span className="ellipsis">{name}</span>
            {folder.unread ? (
              <span className="count" title={t("mail.folder.unread", { n: String(folder.unread) })}>
                {folder.unread}
                <span className="sr-only"> {t("mail.unread")}</span>
              </span>
            ) : null}
          </>
        );
        return (
          <li key={folder.id} style={{ paddingLeft: `${Math.min(folder.depth, 6) * 0.75}rem` }}>
            {folder.selectable ? (
              <NavLink
                to={`/mail/${account.id}/${folder.id}`}
                className={folder.id === folderId ? "nav-item active" : "nav-item"}
                aria-current={folder.id === folderId ? "page" : undefined}
                onClick={onNavigate}
              >
                {content}
              </NavLink>
            ) : (
              <span className="nav-item muted">{content}</span>
            )}
          </li>
        );
      })}
    </ul>
  );
}

export function MailPage() {
  const { t, locale } = useI18n();
  const errorText = useErrorText();
  const me = useMe();
  const enabled = Boolean(me.data?.mail.enabled);
  const accounts = useMailAccounts(enabled);
  const { accountId, folderId, messageId } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [filterState, setFilterState] = useState<MailFilter & { folder?: string }>({ page: 0, unread: false, q: "" });
  const [compose, setCompose] = useState<ComposeDraft | null>(null);
  const [composeKey, setComposeKey] = useState(0);
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);
  // The conversation starts open where there is room for it.
  const [talking, setTalking] = useChatPanel("mail", WIDE);

  const account = accounts.data?.items.find((a) => a.id === accountId);
  const folders = useMailFolders(account?.id);
  const models = useModels();
  const canTalk = (models.data?.models.length ?? 0) > 0;
  const conversation = useMailConversation(canTalk ? account?.id : undefined);
  const conversationId = conversation.data?.conversation_id;
  const conversationBusy = useIsRunning(conversationId ?? "");
  const openMessage = useMailMessage(account?.id, folderId, messageId);
  const partner = me.data?.partner_name ?? "papaia";

  useEffect(() => {
    document.title = `${t("mail.title")} · ${t("app.name")} ${t("app.area")}`;
  }, [t]);

  // A different folder starts with a fresh filter.
  const filter: MailFilter =
    filterState.folder === folderId ? filterState : { page: 0, unread: false, q: "" };
  const setFilter = (next: MailFilter) => setFilterState({ ...next, folder: folderId });

  if (!me.data) return null;
  if (!enabled) return <Centered title={t("mail.off.title")} text={t("mail.off.text")} />;
  if (accounts.isPending) return <Centered title={t("mail.title")} text={t("mail.list.loading")} />;
  if (accounts.isError) {
    return (
      <Centered title={t("mail.title")} text={errorText(accounts.error)}>
        <button type="button" className="btn" onClick={() => void accounts.refetch()}>
          {t("app.retry")}
        </button>
      </Centered>
    );
  }
  const items = accounts.data.items;
  if (!items.length) {
    return (
      <Centered title={t("mail.empty.title")} text={t("mail.empty.text")}>
        <Link className="btn primary" to="/settings#s-mail">
          <IconSettings size={16} aria-hidden />
          {t("mail.empty.action")}
        </Link>
      </Centered>
    );
  }
  if (!account) return <Navigate to={`/mail/${items[0]?.id ?? ""}`} replace />;

  const folderItems = folders.data?.items ?? [];
  if (!folderId && folderItems.length) {
    const inbox = folderItems.find((f) => f.role === "inbox") ?? folderItems.find((f) => f.selectable);
    if (inbox) return <Navigate to={`/mail/${account.id}/${inbox.id}`} replace />;
  }
  const folder = folderItems.find((f) => f.id === folderId);
  const showReader = Boolean(messageId || compose);

  const openCompose = (draft: ComposeDraft) => {
    setNotice(null);
    setCompose(draft);
    setComposeKey((n) => n + 1);
    // Where the conversation takes the reading pane's place, the editor needs it back.
    if (!mediaMatches(TWO_PANES)) setTalking(false, false);
  };

  const onSent = (result: MailSendResult, draft: ComposeDraft) => {
    const time = new Date(result.sent_at).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" });
    setNotice(
      result.refused.length
        ? { ok: false, text: t("mail.sentRefused", { time, list: result.refused.join(", ") }) }
        : { ok: true, text: t("mail.sent", { time, n: String(result.recipients) }) },
    );
    setCompose(null);
    void queryClient.invalidateQueries({ queryKey: keys.mailMessages(account.id) });
    void queryClient.invalidateQueries({ queryKey: keys.mailFolders(account.id) });
    if (draft.replyTo) {
      void queryClient.invalidateQueries({
        queryKey: keys.mailMessage(account.id, draft.replyTo.folder_id, draft.replyTo.message_id),
      });
    }
  };

  const closeReader = () => {
    setCompose(null);
    if (messageId && folderId) navigate(`/mail/${account.id}/${folderId}`);
  };

  return (
    <MailLayout
      account={account}
      talking={talking && canTalk}
      showReader={showReader}
      onTalk={setTalking}
      openCompose={openCompose}
      folderId={folderId}
      messageId={messageId}
      folderLabel={folder ? folderName(t, folder) : ""}
      conversationId={conversationId}
      conversationBusy={conversationBusy}
      partner={partner}
      openMessage={openMessage.data}
      canTalk={canTalk}
    >
      <h1 id="mail-title" className="sr-only">
        {t("mail.title")}
      </h1>
      <aside className="mail-folders" aria-label={t("mail.folders")}>
        <button
          type="button"
          className="btn primary mail-new"
          disabled={!account.capabilities.send}
          title={account.capabilities.send ? undefined : t("mail.compose.readOnly")}
          onClick={() => openCompose({ mode: "new", to: "", cc: "", bcc: "", subject: "", body: "", replyTo: null })}
        >
          <IconPencilPlus size={16} aria-hidden />
          {t("mail.new")}
        </button>
        {items.length > 1 ? (
          <label className="field wide">
            <span>{t("mail.account")}</span>
            <select
              value={account.id}
              onChange={(event) => {
                setCompose(null);
                navigate(`/mail/${event.target.value}`);
              }}
            >
              {items.map((a) => (
                <option key={a.id} value={a.id}>
                  {accountName(a)}
                </option>
              ))}
            </select>
          </label>
        ) : (
          <p className="mail-account ellipsis" title={account.address}>
            {accountName(account)}
          </p>
        )}
        {folders.isError ? (
          <p className="alert error" role="alert">
            <span>{errorText(folders.error)}</span>
          </p>
        ) : (
          <FolderList account={account} folders={folderItems} folderId={folderId} onNavigate={() => setCompose(null)} />
        )}
      </aside>

      <MessageList
        key={`${account.id}/${folderId ?? ""}`}
        account={account}
        folders={folderItems}
        folder={folder}
        folderId={folderId}
        messageId={messageId}
        filter={filter}
        onFilter={setFilter}
        onPick={() => setCompose(null)}
        onCompose={() => openCompose({ mode: "new", to: "", cc: "", bcc: "", subject: "", body: "", replyTo: null })}
      />

      <div className="mail-reader">
        {notice ? (
          <p className={notice.ok ? "alert ok" : "alert error"} role="status">
            <span>{notice.text}</span>
          </p>
        ) : null}
        {compose ? (
          <Compose
            key={composeKey}
            account={account}
            draft={compose}
            onClose={() => setCompose(null)}
            onSent={onSent}
          />
        ) : messageId && folderId ? (
          <Reader
            key={`${account.id}/${folderId}/${messageId}`}
            account={account}
            folderId={folderId}
            messageId={messageId}
            onBack={closeReader}
            onCompose={openCompose}
            onTalk={() => setTalking(true)}
          />
        ) : (
          <div className="mail-placeholder">
            <IconMail size={28} aria-hidden />
            <p className="muted">{t("mail.reader.empty")}</p>
          </div>
        )}
      </div>
    </MailLayout>
  );
}

interface LayoutProps {
  account: MailAccount;
  talking: boolean;
  showReader: boolean;
  onTalk: (open: boolean) => void;
  openCompose: (draft: ComposeDraft) => void;
  folderId: string | undefined;
  messageId: string | undefined;
  folderLabel: string;
  conversationId: string | undefined;
  conversationBusy: boolean;
  partner: string;
  openMessage: MailMessage | undefined;
  canTalk: boolean;
  children: React.ReactNode;
}

/** The panes of the mail area and the conversation beside them. */
function MailLayout({
  account,
  talking,
  showReader,
  onTalk,
  openCompose,
  folderId,
  messageId,
  folderLabel,
  conversationId,
  conversationBusy,
  partner,
  openMessage,
  canTalk,
  children,
}: LayoutProps) {
  const { t, locale } = useI18n();
  const chatWidth = useChatWidth("mail", 384);

  // A draft of the model becomes the editor's content; a reply threads to the open mail.
  const takeDraft = (draft: MailDraft) => {
    if (draft.reply && openMessage && folderId && messageId) {
      const quote = quoteBody(openMessage, t, locale);
      const fallback = replyRecipients(openMessage, account.address, false);
      openCompose({
        mode: "reply",
        to: (draft.to.length ? draft.to : fallback.to).join(", "),
        cc: draft.cc.join(", "),
        bcc: "",
        subject: draft.subject || replySubject(openMessage.subject, t("mail.compose.replyPrefix")),
        body: `${draft.body}\n\n${quote}`,
        quote,
        replyTo: { folder_id: folderId, message_id: messageId },
        assist: true,
      });
      return;
    }
    openCompose({
      mode: "new",
      to: draft.to.join(", "),
      cc: draft.cc.join(", "),
      bcc: "",
      subject: draft.subject,
      body: draft.body,
      replyTo: null,
    });
  };

  const canReply = Boolean(openMessage && messageId);
  const renderers = useMemo<CodeRenderers>(
    () => ({
      "papaia-mail": (text) => {
        const draft = parseMailDraft(text);
        return draft ? <MailDraftCard draft={draft} canReply={canReply} onUse={takeDraft} /> : null;
      },
    }),
    // takeDraft reads the open mail; it changes with it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [canReply, openMessage, folderId, messageId, account.address, locale],
  );

  const extra = useMemo(
    () => ({ mail: { folder_id: folderId ?? null, folder_name: folderLabel, message_id: messageId ?? null } }),
    [folderId, folderLabel, messageId],
  );

  const suggestions = messageId
    ? [t("mail.conv.suggest.open.1"), t("mail.conv.suggest.open.2"), t("mail.conv.suggest.open.3")]
    : [t("mail.conv.suggest.1"), t("mail.conv.suggest.2"), t("mail.conv.suggest.3")];

  return (
    <section
      className="mail"
      data-view={showReader ? "reader" : "list"}
      data-conv={talking ? "open" : "closed"}
      aria-labelledby="mail-title"
      style={{ "--chat-w": `${chatWidth.width}px` } as CSSProperties}
    >
      {children}
      {canTalk && !talking ? (
        <ChatLauncher controls="mail-conv" busy={conversationBusy} onOpen={() => onTalk(true)} />
      ) : null}
      {talking ? (
        <section className="mail-conv" id="mail-conv" aria-labelledby="mail-conv-title">
          <ChatResizeHandle size={chatWidth} />
          <ChatPanelHead id="mail-conv-title" onClose={() => onTalk(false)}>
            {conversationId ? (
              <ConversationModelSelect conversationId={conversationId} disabled={conversationBusy} />
            ) : null}
          </ChatPanelHead>
          <p className="chat-panel-note muted">
            {messageId ? t("mail.conv.seesMessage", { partner }) : t("mail.conv.seesFolder", { partner })}
          </p>
          {conversationId ? (
            <CodeRenderersProvider value={renderers}>
              <ConversationView
                conversationId={conversationId}
                compact
                tools
                extra={extra}
                empty={<p className="muted">{t("mail.conv.empty", { partner })}</p>}
                suggestions={suggestions}
              />
            </CodeRenderersProvider>
          ) : (
            <p className="muted chat-panel-note">{t("mail.list.loading")}</p>
          )}
        </section>
      ) : null}
    </section>
  );
}
