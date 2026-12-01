import {
  IconArrowBackUp,
  IconChevronLeft,
  IconChevronRight,
  IconFlag,
  IconPaperclip,
  IconPencilPlus,
  IconRefresh,
  IconSearch,
  IconX,
} from "@tabler/icons-react";
import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { NavLink, useNavigate } from "react-router";

import { keys, useMailMessages, type MailFilter } from "../../api/queries";
import type { MailAccount, MailFolder } from "../../api/types";
import { useI18n } from "../../i18n";
import { useErrorText } from "../../lib/errors";
import { displayName, folderName, formatListDate } from "./mailText";

interface Props {
  account: MailAccount;
  folders: MailFolder[];
  folder: MailFolder | undefined;
  folderId: string | undefined;
  messageId: string | undefined;
  filter: MailFilter;
  onFilter: (filter: MailFilter) => void;
  onPick: () => void;
  onCompose: () => void;
}

export function MessageList({ account, folders, folder, folderId, messageId, filter, onFilter, onPick, onCompose }: Props) {
  const { t, locale } = useI18n();
  const errorText = useErrorText();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const messages = useMailMessages(account.id, folderId, filter);
  const [search, setSearch] = useState(filter.q);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    onFilter({ ...filter, q: search.trim(), page: 0 });
  };

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: keys.mailMessages(account.id, folderId) });
    void queryClient.invalidateQueries({ queryKey: keys.mailFolders(account.id) });
  };

  const page = messages.data;
  const first = page && page.items.length ? page.page * page.page_size + 1 : 0;
  const last = page ? page.page * page.page_size + page.items.length : 0;
  const title = folder ? folderName(t, folder) : t("mail.title");

  return (
    <section className="mail-list" aria-labelledby="mail-list-title" aria-busy={messages.isFetching}>
      <header className="mail-list-head">
        <div className="mail-list-title">
          <h2 id="mail-list-title" className="ellipsis">
            {title}
          </h2>
          <button
            type="button"
            className="icon-btn sm"
            aria-label={t("mail.refresh")}
            title={t("mail.refresh")}
            onClick={refresh}
          >
            <IconRefresh size={16} aria-hidden />
          </button>
          <button
            type="button"
            className="icon-btn sm mail-new-narrow"
            aria-label={t("mail.new")}
            title={t("mail.new")}
            disabled={!account.capabilities.send}
            onClick={onCompose}
          >
            <IconPencilPlus size={16} aria-hidden />
          </button>
        </div>
        {folders.length > 1 ? (
          <label className="field wide mail-folder-select">
            <span>{t("mail.folders")}</span>
            <select
              value={folderId ?? ""}
              onChange={(event) => {
                onPick();
                navigate(`/mail/${account.id}/${event.target.value}`);
              }}
            >
              {folders.map((f) => (
                <option key={f.id} value={f.id} disabled={!f.selectable}>
                  {"  ".repeat(Math.min(f.depth, 6))}
                  {folderName(t, f)}
                  {f.unread ? ` (${f.unread})` : ""}
                </option>
              ))}
            </select>
          </label>
        ) : null}
        <div className="mail-tools">
          {account.capabilities.search ? (
            <form className="mail-search" role="search" onSubmit={submit}>
              <label className="sr-only" htmlFor="mail-search">
                {t("mail.search")}
              </label>
              <IconSearch size={16} aria-hidden />
              <input
                id="mail-search"
                type="search"
                value={search}
                maxLength={200}
                placeholder={t("mail.search.placeholder")}
                onChange={(event) => setSearch(event.target.value)}
              />
              {filter.q ? (
                <button
                  type="button"
                  className="icon-btn xs"
                  aria-label={t("mail.search.clear")}
                  onClick={() => {
                    setSearch("");
                    onFilter({ ...filter, q: "", page: 0 });
                  }}
                >
                  <IconX size={14} aria-hidden />
                </button>
              ) : null}
            </form>
          ) : null}
          <label className="check">
            <input
              type="checkbox"
              checked={filter.unread}
              onChange={(event) => onFilter({ ...filter, unread: event.target.checked, page: 0 })}
            />
            {t("mail.unreadOnly")}
          </label>
        </div>
      </header>

      {messages.isError ? (
        <p className="alert error" role="alert">
          <span>{errorText(messages.error)}</span>
          <button type="button" className="btn xs" onClick={() => void messages.refetch()}>
            {t("app.retry")}
          </button>
        </p>
      ) : null}
      {messages.isPending && folderId ? <p className="muted mail-list-note">{t("mail.list.loading")}</p> : null}
      {page && !page.items.length ? (
        <p className="muted mail-list-note">
          {filter.q || filter.unread ? t("mail.list.emptyFilter") : t("mail.list.empty")}
        </p>
      ) : null}

      <ul className="mail-items" aria-label={t("mail.list.label")}>
        {page?.items.map((item) => {
          const sender = displayName(item.sender) || t("mail.unknownSender");
          const active = item.id === messageId;
          return (
            <li key={item.id}>
              <NavLink
                to={`/mail/${account.id}/${folderId ?? ""}/${item.id}`}
                className={["mail-item", item.unread ? "unread" : "", active ? "active" : ""].join(" ").trim()}
                aria-current={active ? "true" : undefined}
                onClick={onPick}
              >
                <span className="mail-item-row">
                  <b className="ellipsis">{sender}</b>
                  <small>{formatListDate(locale, item.date)}</small>
                </span>
                <span className="mail-item-row">
                  <span className="ellipsis mail-item-subject">{item.subject || t("mail.noSubject")}</span>
                  <span className="mail-item-icons">
                    {item.answered ? <IconArrowBackUp size={14} aria-label={t("mail.answered")} /> : null}
                    {item.flagged ? <IconFlag size={14} aria-label={t("mail.flagged")} /> : null}
                    {item.has_attachments ? <IconPaperclip size={14} aria-label={t("mail.attachment")} /> : null}
                  </span>
                </span>
                {item.preview ? <span className="ellipsis mail-item-preview">{item.preview}</span> : null}
                {item.unread ? <span className="sr-only">{t("mail.unread")}</span> : null}
              </NavLink>
            </li>
          );
        })}
      </ul>

      {page && (page.page > 0 || page.has_more) ? (
        <footer className="mail-pager">
          <span className="muted">
            {page.total !== null
              ? t("mail.list.range", { from: String(first), to: String(last), total: String(page.total) })
              : t("mail.list.rangeOpen", { from: String(first), to: String(last) })}
          </span>
          <button
            type="button"
            className="icon-btn sm"
            aria-label={t("mail.list.newer")}
            title={t("mail.list.newer")}
            disabled={page.page === 0}
            onClick={() => onFilter({ ...filter, page: Math.max(0, filter.page - 1) })}
          >
            <IconChevronLeft size={16} aria-hidden />
          </button>
          <button
            type="button"
            className="icon-btn sm"
            aria-label={t("mail.list.older")}
            title={t("mail.list.older")}
            disabled={!page.has_more}
            onClick={() => onFilter({ ...filter, page: filter.page + 1 })}
          >
            <IconChevronRight size={16} aria-hidden />
          </button>
        </footer>
      ) : null}
      {page && page.total === null && filter.q ? <p className="muted mail-list-note">{t("mail.list.firstHits")}</p> : null}
    </section>
  );
}
