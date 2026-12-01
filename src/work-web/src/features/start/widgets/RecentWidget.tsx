import { IconMessage } from "@tabler/icons-react";
import { Link } from "react-router";

import { useConversations } from "../../../api/queries";
import { useI18n } from "../../../i18n";
import { formatListDate } from "../../mail/mailText";
import { WidgetBody, WidgetHead, WidgetNote, useWidgetTitle, type WidgetProps } from "../parts";

export function RecentWidget({ widget, titleId, editing, tools }: WidgetProps<"recent">) {
  const { t, locale } = useI18n();
  const conversations = useConversations();
  const title = useWidgetTitle(widget);
  const items = (conversations.data?.items ?? []).slice(0, widget.limit);

  return (
    <>
      <WidgetHead widget={widget} titleId={titleId} title={title} tools={tools} />
      <WidgetBody editing={editing}>
        {conversations.isError ? <WidgetNote>{t("dash.loadFailedPart")}</WidgetNote> : null}
        {conversations.isSuccess && items.length === 0 ? <WidgetNote>{t("nav.empty")}</WidgetNote> : null}
        <ul className="widget-list">
          {items.map((c) => (
            <li key={c.id}>
              <Link to={`/c/${c.id}`} className="widget-row">
                <IconMessage size={15} aria-hidden className="muted" />
                <span className="ellipsis">{c.title || t("nav.untitled")}</span>
                <time dateTime={c.updated_at}>{formatListDate(locale, c.updated_at)}</time>
              </Link>
            </li>
          ))}
        </ul>
      </WidgetBody>
    </>
  );
}
