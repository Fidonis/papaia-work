import { Link } from "react-router";

import { useConversations } from "../../../api/queries";
import { useI18n } from "../../../i18n";
import { Moment } from "../../../frame/formats";
import { List, ListRow } from "../../../frame/lists";
import { WidgetBody, WidgetHead, WidgetNote, useWidgetTitle, type WidgetProps } from "../parts";

export function RecentWidget({ widget, titleId, editing, tools }: WidgetProps<"recent">) {
  const { t } = useI18n();
  const conversations = useConversations();
  const title = useWidgetTitle(widget);
  const items = (conversations.data?.items ?? []).slice(0, widget.limit);

  return (
    <>
      <WidgetHead widget={widget} titleId={titleId} title={title} tools={tools} />
      <WidgetBody editing={editing}>
        {conversations.isError ? <WidgetNote>{t("dash.loadFailedPart")}</WidgetNote> : null}
        {conversations.isSuccess && items.length === 0 ? <WidgetNote>{t("nav.empty")}</WidgetNote> : null}
        <List label={title} density="compact">
          {items.map((c) => (
            <ListRow
              key={c.id}
              linked
              symbol="chat"
              primary={
                <Link to={`/c/${c.id}`} className="pk-list-link">
                  {c.title || t("nav.untitled")}
                </Link>
              }
              trail={<Moment value={c.updated_at} show="list" />}
            />
          ))}
        </List>
      </WidgetBody>
    </>
  );
}
