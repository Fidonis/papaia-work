import type { ReactNode } from "react";
import { Link } from "react-router";

import { useMe } from "../../../api/queries";
import { Icon, type SymbolName } from "../../../frame/Icon";
import { useI18n } from "../../../i18n";
import { WidgetBody, WidgetHead, useStartPage, useWidgetTitle, type WidgetProps } from "../parts";

/**
 * A module tile of the kit (`li.pk-tile`): the symbol, the name with the one link or button that
 * covers the tile, the arrow and the purpose below. `newTab` adds the kit's hint and its symbol.
 */
function Tile({
  icon,
  text,
  newTab = false,
  children,
}: {
  icon: SymbolName;
  text: string;
  newTab?: boolean;
  /** The tile's link or button (`.pk-tile-link`) with the name as its text. */
  children: ReactNode;
}) {
  return (
    <li className="pk-tile" data-pk-state="open">
      <span className="pk-tile-symbol">
        <Icon name={icon} />
      </span>
      <h3 className="pk-tile-name">{children}</h3>
      <span className="pk-tile-go">
        <Icon name={newTab ? "external-link" : "go"} />
      </span>
      <p className="pk-tile-purpose">{text}</p>
    </li>
  );
}

/**
 * The areas of the workplace the person may use. Later the core's services document adds the
 * suite's services, filtered by the person's roles (concept §8.2).
 */
export function ServicesWidget({ widget, titleId, editing, tools }: WidgetProps<"services">) {
  const { t } = useI18n();
  const me = useMe();
  const start = useStartPage();
  const title = useWidgetTitle(widget);
  const partner = me.data?.partner_name ?? "papaia";

  return (
    <>
      <WidgetHead widget={widget} titleId={titleId} title={title} tools={tools} />
      <WidgetBody editing={editing}>
        <ul className="pk-tiles">
          <Tile icon="message-square-plus" text={t("svc.chat.desc", { partner })}>
            <button type="button" className="pk-tile-link" onClick={start.focusComposer}>
              {t("svc.chat")}
            </button>
          </Tile>
          <Tile icon="chart-column" text={t("svc.analyses.desc")}>
            <Link className="pk-tile-link" to="/analyses">
              {t("svc.analyses")}
            </Link>
          </Tile>
          {me.data?.mail.enabled ? (
            <Tile icon="mail" text={t("svc.mail.desc")}>
              <Link className="pk-tile-link" to="/mail">
                {t("svc.mail")}
              </Link>
            </Tile>
          ) : null}
          <Tile icon="settings" text={t("svc.settings.desc")}>
            <Link className="pk-tile-link" to="/settings">
              {t("svc.settings")}
            </Link>
          </Tile>
          {me.data?.me_url ? (
            <Tile icon="me" text={t("svc.me.desc")} newTab>
              <a className="pk-tile-link" href={me.data.me_url} target="_blank" rel="noopener noreferrer">
                {t("svc.me")} <span className="pk-tile-hint">{t("tile.newTab")}</span>
              </a>
            </Tile>
          ) : null}
        </ul>
      </WidgetBody>
    </>
  );
}
