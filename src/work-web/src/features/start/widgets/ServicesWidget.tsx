import type { ReactNode } from "react";
import { Link } from "react-router";

import { useMe } from "../../../api/queries";
import { Icon } from "../../../frame/Icon";
import { useI18n } from "../../../i18n";
import { WidgetBody, WidgetHead, useStartPage, useWidgetTitle, type WidgetProps } from "../parts";

function Tile({ icon, title, text }: { icon: ReactNode; title: string; text: string }) {
  return (
    <>
      <span className="tile-icon">{icon}</span>
      <span className="tile-text">
        <b>{title}</b>
        <small>{text}</small>
      </span>
    </>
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
        <ul className="tiles">
          <li>
            <button type="button" className="tile" onClick={start.focusComposer}>
              <Tile
                icon={<Icon name="message-square-plus" />}
                title={t("svc.chat")}
                text={t("svc.chat.desc", { partner })}
              />
            </button>
          </li>
          <li>
            <Link className="tile" to="/analyses">
              <Tile icon={<Icon name="chart-column" />} title={t("svc.analyses")} text={t("svc.analyses.desc")} />
            </Link>
          </li>
          {me.data?.mail.enabled ? (
            <li>
              <Link className="tile" to="/mail">
                <Tile icon={<Icon name="mail" />} title={t("svc.mail")} text={t("svc.mail.desc")} />
              </Link>
            </li>
          ) : null}
          <li>
            <Link className="tile" to="/settings">
              <Tile icon={<Icon name="settings" />} title={t("svc.settings")} text={t("svc.settings.desc")} />
            </Link>
          </li>
          {me.data?.me_url ? (
            <li>
              <a className="tile" href={me.data.me_url} target="_blank" rel="noopener noreferrer">
                <Tile icon={<Icon name="me" />} title={t("svc.me")} text={t("svc.me.desc")} />
                <Icon name="external-link" size="sm" className="tile-out" />
              </a>
            </li>
          ) : null}
        </ul>
      </WidgetBody>
    </>
  );
}
