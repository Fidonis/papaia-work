import type { WidgetType } from "../../api/types";
import { Icon } from "../../frame/Icon";
import { useI18n } from "../../i18n";
import { MAX_WIDGETS } from "./grid";
import { KIND_ORDER, KINDS } from "./kinds";
import { Modal } from "./Modal";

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
    <Modal title={t("dash.catalog.title")} onClose={onClose}>
      {full ? (
        <p className="alert error" role="status">
          <span>{t("dash.full", { n: String(MAX_WIDGETS) })}</span>
        </p>
      ) : null}
      <ul className="catalog">
        {types.map((type) => {
          const kind = KINDS[type];
          return (
            <li key={type}>
              <span className="catalog-icon">
                <Icon name={kind.icon} />
              </span>
              <span className="catalog-text">
                <b>{t(kind.title)}</b>
                <small>{t(kind.description)}</small>
              </span>
              <button
                type="button"
                className="btn xs"
                disabled={full}
                aria-label={`${t("dash.catalog.add")}: ${t(kind.title)}`}
                onClick={() => onAdd(type)}
              >
                <Icon name="plus" size="sm" />
                {t("dash.catalog.add")}
              </button>
            </li>
          );
        })}
      </ul>
    </Modal>
  );
}
