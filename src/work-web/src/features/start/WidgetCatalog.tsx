import type { WidgetType } from "../../api/types";
import { Button, Notice } from "../../frame/controls";
import { Dialog } from "../../frame/dialog";
import { List, ListRow } from "../../frame/lists";
import { useI18n } from "../../i18n";
import { MAX_WIDGETS } from "./grid";
import { KIND_ORDER, KINDS } from "./kinds";

export function WidgetCatalog({
  mail,
  full,
  onAdd,
  onClose,
}: {
  /** The mail module is on. */
  mail: boolean;
  /** The page holds as many widgets as it may. */
  full: boolean;
  onAdd: (type: WidgetType) => void;
  onClose: () => void;
}) {
  const { t } = useI18n();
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
      </List>
      <div className="pk-dialog-actions">
        <Button onClick={onClose}>{t("dash.close")}</Button>
      </div>
    </Dialog>
  );
}
