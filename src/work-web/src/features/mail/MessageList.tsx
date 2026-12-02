import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { NavLink, useNavigate } from "react-router";

import { keys, useMailMessages, type MailFilter } from "../../api/queries";
import type { MailAccount, MailFolder } from "../../api/types";
import { Button, Field, IconButton } from "../../frame/controls";
import { Moment, useFormats } from "../../frame/formats";
import { Icon } from "../../frame/Icon";
import { List, ListRow } from "../../frame/lists";
import { EmptyState, ErrorMessage, Skeleton } from "../../frame/states";
import { useI18n } from "../../i18n";
import { failureOf } from "../../lib/errors";
import { displayName, folderName } from "./mailText";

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
  const { t } = useI18n();
  const formats = useFormats();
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
          <IconButton
            label={t("mail.refresh")}
            icon="refresh-cw"
            title={t("mail.refresh")}
            onClick={refresh}
          />
          <IconButton
            label={t("mail.new")}
            icon="square-pen"
            className="mail-new-narrow"
            title={t("mail.new")}
            disabled={!account.capabilities.send}
            onClick={onCompose}
          />
        </div>
        {folders.length > 1 ? (
          <Field label={t("mail.folders")} className="mail-folder-select">
            {(control) => (
              <select
                {...control}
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
            )}
          </Field>
        ) : null}
        <div className="mail-tools">
          {account.capabilities.search ? (
            <form className="mail-search" role="search" onSubmit={submit}>
              <label className="pk-sr-only" htmlFor="mail-search">
                {t("mail.search")}
              </label>
              <Icon name="search" size="sm" />
              <input
                id="mail-search"
                type="search"
                value={search}
                maxLength={200}
                placeholder={t("mail.search.placeholder")}
                onChange={(event) => setSearch(event.target.value)}
              />
              {filter.q ? (
                <IconButton
                  label={t("mail.search.clear")}
                  icon="close"
                  onClick={() => {
                    setSearch("");
                    onFilter({ ...filter, q: "", page: 0 });
                  }}
                />
              ) : null}
            </form>
          ) : null}
          <label>
            <input
              type="checkbox"
              checked={filter.unread}
              onChange={(event) => onFilter({ ...filter, unread: event.target.checked, page: 0 })}
            />
            {t("mail.unreadOnly")}
          </label>
        </div>
      </header>

      {messages.isError ? <ErrorMessage failure={failureOf(messages.error)} onRetry={() => void messages.refetch()} /> : null}
      {messages.isPending && folderId ? <Skeleton lines={4} /> : null}
      {page && !page.items.length ? (
        <EmptyState icon="inbox" compact>
          {filter.q || filter.unread ? t("mail.list.emptyFilter") : t("mail.list.empty")}
        </EmptyState>
      ) : null}

      <List label={t("mail.list.label")} density="compact">
        {page?.items.map((item) => {
          const sender = displayName(item.sender) || t("mail.unknownSender");
          const active = item.id === messageId;
          return (
            <ListRow
              key={item.id}
              linked
              className={["mail-item", item.unread ? "unread" : "", active ? "active" : ""].join(" ").trim()}
              primary={
                <NavLink
                  to={`/mail/${account.id}/${folderId ?? ""}/${item.id}`}
                  className="pk-list-link"
                  aria-current={active ? "true" : undefined}
                  onClick={onPick}
                >
                  {sender}
                  {item.unread ? <span className="pk-sr-only"> {t("mail.unread")}</span> : null}
                </NavLink>
              }
              meta={
                <>
                  {item.subject || t("mail.noSubject")}
                  {item.preview ? ` · ${item.preview}` : ""}
                </>
              }
              trail={
                <>
                  <Moment value={item.date} show="list" />
                  {item.answered ? <Icon name="undo-2" size="sm" label={t("mail.answered")} /> : null}
                  {item.flagged ? <Icon name="flag" size="sm" label={t("mail.flagged")} /> : null}
                  {item.has_attachments ? <Icon name="paperclip" size="sm" label={t("mail.attachment")} /> : null}
                </>
              }
            />
          );
        })}
      </List>

      {page && (page.page > 0 || page.has_more) ? (
        <nav className="pk-pager" aria-label={t("table.pages")}>
          <p data-pk-range="">
            {page.total !== null
              ? t("table.range", { from: formats.number(first), to: formats.number(last), total: formats.number(page.total) })
              : t("mail.list.rangeOpen", { from: formats.number(first), to: formats.number(last) })}
          </p>
          <Button
            variant="ghost"
            disabled={page.page === 0}
            onClick={() => onFilter({ ...filter, page: Math.max(0, filter.page - 1) })}
          >
            {t("table.previous")}
          </Button>
          <Button variant="ghost" disabled={!page.has_more} onClick={() => onFilter({ ...filter, page: filter.page + 1 })}>
            {t("table.next")}
          </Button>
        </nav>
      ) : null}
      {page && page.total === null && filter.q ? <p>{t("mail.list.firstHits")}</p> : null}
    </section>
  );
}
