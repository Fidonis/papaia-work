import type { ReactNode } from "react";

import { ApiError } from "../../../api/client";
import { useCatalogWidgetData, useCatalogWidgets } from "../../../api/queries";
import type { CatalogWidgetData, CatalogWidgetInfo, WidgetLink } from "../../../api/types";
import { Moment, Num } from "../../../frame/formats";
import { List, ListRow } from "../../../frame/lists";
import { useI18n } from "../../../i18n";
import { catalogWidget } from "../catalog";
import { WidgetBody, WidgetHead, WidgetNote, useWidgetTitle, type WidgetProps } from "../parts";

/** A link to a target of the catalogue, which says when it opens a new tab. */
function ModuleLink({
  link,
  className,
  button = false,
  children,
}: {
  link: WidgetLink;
  className: string;
  button?: boolean;
  children: ReactNode;
}) {
  const { t } = useI18n();
  return (
    <a
      className={className}
      data-pk-variant={button ? "ghost" : undefined}
      data-pk-size={button ? "sm" : undefined}
      href={link.href}
      target={link.new_tab ? "_blank" : undefined}
      rel="noopener noreferrer"
    >
      {children}
      {link.new_tab ? <span className="pk-sr-only"> {t("tile.newTab")}</span> : null}
    </a>
  );
}

/**
 * A widget an entry of the platform catalogue declares. work-bff reads its data as the person and
 * decides on every request whether they may see it. The texts are the module's: they are shown as
 * plain text, and the only links are those work-bff built from the catalogue's targets.
 */
export function CatalogWidget({ widget, titleId, editing, tools }: WidgetProps<"catalog">) {
  const { t, locale } = useI18n();
  const list = useCatalogWidgets();
  const info = catalogWidget(list.data, widget);
  const data = useCatalogWidgetData(info);
  const title = useWidgetTitle(widget, info?.title[locale]);
  const gone = (list.isSuccess && !info) || (data.error instanceof ApiError && data.error.status === 404);
  // A failed request keeps the earlier answer in the cache; it is not shown any more.
  const failed = list.isError || data.isError;

  return (
    <>
      <WidgetHead
        widget={widget}
        titleId={titleId}
        title={title}
        tools={tools}
        action={
          info?.link && !gone ? (
            <ModuleLink link={info.link} className="pk-btn" button>
              {t("dash.open")}
            </ModuleLink>
          ) : null
        }
      />
      <WidgetBody editing={editing}>
        {gone ? (
          <WidgetNote>{t("dash.unavailable")}</WidgetNote>
        ) : failed ? (
          <WidgetNote>{t("dash.loadFailedPart")}</WidgetNote>
        ) : info && data.data ? (
          <Content info={info} data={data.data} label={title} />
        ) : null}
      </WidgetBody>
    </>
  );
}

function Content({ info, data, label }: { info: CatalogWidgetInfo; data: CatalogWidgetData; label: string }) {
  const { t } = useI18n();
  if (data.state === "error") return <WidgetNote>{t("dash.module.unreachable")}</WidgetNote>;
  if (info.content_type === "count") {
    return (
      <p className="widget-count">
        <Num value={data.count ?? 0} />
      </p>
    );
  }
  if (data.items.length === 0) return <WidgetNote>{t("dash.module.empty")}</WidgetNote>;
  return (
    <List label={label} density="compact">
      {data.items.map((item, i) => (
        <ListRow
          key={`${i}-${item.title}`}
          linked={Boolean(item.link)}
          primary={
            item.link ? (
              <ModuleLink link={item.link} className="pk-list-link">
                {item.title}
              </ModuleLink>
            ) : (
              item.title
            )
          }
          trail={item.time ? <Moment value={item.time} show="list" /> : null}
        />
      ))}
    </List>
  );
}
