import { Link } from "react-router";

import { useMailAccounts, useMailFolders, useMailMessages, useMe } from "../../../api/queries";
import { Icon } from "../../../frame/Icon";
import { useI18n } from "../../../i18n";
import { useErrorText } from "../../../lib/errors";
import { Moment } from "../../../frame/formats";
import { List, ListRow } from "../../../frame/lists";
import { accountName, displayName, folderName } from "../../mail/mailText";
import { WidgetBody, WidgetHead, WidgetNote, useWidgetTitle, type WidgetProps } from "../parts";

/**
 * The newest messages of one folder, read as the person through work-bff like the *Post* area
 * (and sharing its cache). Opening a message does not happen here: a click goes to *Post*.
 */
export function MailWidget({ widget, titleId, editing, tools }: WidgetProps<"mail">) {
  const { t } = useI18n();
  const errorText = useErrorText();
  const me = useMe();
  const enabled = Boolean(me.data?.mail.enabled);
  const accounts = useMailAccounts(enabled);
  const all = accounts.data?.items ?? [];
  const account = widget.account_id ? all.find((a) => a.id === widget.account_id) : all[0];
  const folders = useMailFolders(account?.id);
  const folderList = folders.data?.items ?? [];
  const folder = widget.folder_id
    ? folderList.find((f) => f.id === widget.folder_id)
    : (folderList.find((f) => f.role === "inbox") ?? folderList.find((f) => f.selectable));
  const messages = useMailMessages(account?.id, folder?.id, {
    page: 0,
    unread: widget.unread_only,
    q: "",
  });

  let fallback: string | undefined;
  if (folder) {
    fallback = `${t("widget.mail")} · ${folderName(t, folder)}`;
    if (account && all.length > 1) fallback += ` (${accountName(account)})`;
  }
  const title = useWidgetTitle(widget, fallback);
  const unread = folder?.unread ?? 0;
  const items = (messages.data?.items ?? []).slice(0, widget.limit);

  let body;
  if (!enabled) {
    body = <WidgetNote>{t("dash.mail.off")}</WidgetNote>;
  } else if (accounts.isError) {
    body = <WidgetNote>{errorText(accounts.error)}</WidgetNote>;
  } else if (accounts.isSuccess && all.length === 0) {
    body = (
      <WidgetNote>
        {t("dash.mail.noAccount")} <Link to="/connections">{t("dash.mail.setup")}</Link>
      </WidgetNote>
    );
  } else if (accounts.isSuccess && !account) {
    body = <WidgetNote>{t("dash.unavailable")}</WidgetNote>;
  } else if (folders.isError) {
    body = <WidgetNote>{errorText(folders.error)}</WidgetNote>;
  } else if (folders.isSuccess && !folder) {
    body = <WidgetNote>{t("dash.unavailable")}</WidgetNote>;
  } else if (messages.isError) {
    body = <WidgetNote>{errorText(messages.error)}</WidgetNote>;
  } else if (messages.isSuccess && items.length === 0) {
    body = <WidgetNote>{widget.unread_only ? t("dash.mail.emptyUnread") : t("dash.mail.empty")}</WidgetNote>;
  } else {
    body = (
      <List label={title} density="compact">
        {items.map((m) => (
          <ListRow
            key={m.id}
            linked
            symbol={m.unread ? "mail" : "mail-open"}
            className={m.unread ? "mail-item unread" : "mail-item"}
            primary={
              <Link to={`/mail/${account?.id ?? ""}/${folder?.id ?? ""}/${m.id}`} className="pk-list-link">
                {m.unread ? <span className="pk-sr-only">{t("mail.unread")} </span> : null}
                {displayName(m.sender) || t("mail.unknownSender")}
              </Link>
            }
            meta={m.subject || t("mail.noSubject")}
            trail={
              <>
                {m.has_attachments ? <Icon name="paperclip" size="sm" label={t("mail.attachment")} /> : null}
                <Moment value={m.date} show="list" />
              </>
            }
          />
        ))}
      </List>
    );
  }

  return (
    <>
      <WidgetHead
        widget={widget}
        titleId={titleId}
        title={title}
        meta={unread > 0 ? t("mail.folder.unread", { n: String(unread) }) : null}
        tools={tools}
        action={
          account && folder ? (
            <Link className="pk-btn" data-pk-variant="ghost" data-pk-size="sm" to={`/mail/${account.id}/${folder.id}`}>
              {t("dash.open")}
            </Link>
          ) : null
        }
      />
      <WidgetBody editing={editing}>{body}</WidgetBody>
    </>
  );
}
