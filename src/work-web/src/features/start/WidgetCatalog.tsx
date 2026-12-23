import type { CatalogWidgetInfo, WidgetType } from "../../api/types";
import { Button, Notice } from "../../frame/controls";
import { Dialog } from "../../frame/dialog";
import { List, ListRow } from "../../frame/lists";
import { useI18n } from "../../i18n";
import { MAX_WIDGETS } from "./grid";
import { KIND_ORDER, KINDS } from "./kinds";

export function WidgetCatalog({
  mail,
  full,
  offered = [],
  onAdd,
  onAddOffered,
  onClose,
}: {
  /** The mail module is on. */
  mail: boolean;
  /** The page holds as many widgets as it may. */
  full: boolean;
  /** The catalogue widgets the person has. */
  offered?: CatalogWidgetInfo[];
  onAdd: (type: WidgetType) => void;
  onAddOffered?: (info: CatalogWidgetInfo) => void;
  onClose: () => void;
}) {
  const { t, locale } = useI18n();
  const types = KIND_ORDER.filter((type) => mail || !KINDS[type].mail);

  return (
    <Dialog id="work-catalog" title={t("dash.catalog.title")} onCancel={onClose}>
      {full ? (
        <Notice tone="error" role="status">
          {t("dash.full", { n: String(MAX_WIDGETS) })}
        </Notice>
      ) : null}
      <List label={t("dash.catalog.title")}>
        {types.map((type) => {
          const kind = KINDS[type];
          return (
            <ListRow
              key={type}
              symbol={kind.icon}
              primary={t(kind.title)}
              meta={t(kind.description)}
              trail={
              <Button
                icon="plus"
                size="sm"
                disabled={full}
                aria-label={`${t("dash.catalog.add")}: ${t(kind.title)}`}
                onClick={() => onAdd(type)}
              >
                {t("dash.catalog.add")}
              </Button>
              }
            />
          );
        })}
        {offered.map((info) => (
          <ListRow
            key={`${info.entry}/${info.widget_id}`}
            symbol={KINDS.catalog.icon}
            primary={info.title[locale]}
            meta={t(KINDS.catalog.description)}
            trail={
              <Button
                icon="plus"
                size="sm"
                disabled={full}
                aria-label={`${t("dash.catalog.add")}: ${info.title[locale]}`}
                onClick={() => onAddOffered?.(info)}
              >
                {t("dash.catalog.add")}
              </Button>
            }
          />
        ))}
      </List>
      <div className="pk-dialog-actions">
        <Button onClick={onClose}>{t("dash.close")}</Button>
      </div>
    </Dialog>
  );
}
