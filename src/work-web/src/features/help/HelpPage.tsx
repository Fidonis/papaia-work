// /help: where things are in the workplace, linked from the frame's account menu.

import { Link } from "react-router";

import { useMcpServers, useMe } from "../../api/queries";
import { useI18n, type MessageKey } from "../../i18n";
import { CALCULATION_ID, FILES_ID } from "../tools/builtin";

const SECTIONS: { id: string; title: MessageKey; text: MessageKey; to?: string; mail?: boolean; search?: boolean; calculation?: boolean; files?: boolean }[] = [
  { id: "help-conversations", title: "help.conversations", text: "help.conversations.text", to: "/c" },
  { id: "help-analyses", title: "help.analyses", text: "help.analyses.text", to: "/analyses" },
  { id: "help-mail", title: "help.mail", text: "help.mail.text", to: "/mail", mail: true },
  { id: "help-websearch", title: "help.websearch", text: "help.websearch.text", search: true },
  { id: "help-calculation", title: "help.calculation", text: "help.calculation.text", calculation: true },
  { id: "help-filesearch", title: "help.fileSearch", text: "help.fileSearch.text", files: true },
  { id: "help-account", title: "help.account", text: "help.account.text" },
];

export function HelpPage() {
  const { t } = useI18n();
  const me = useMe();
  const partner = me.data?.partner_name ?? "papaia";
  const mail = Boolean(me.data?.mail.enabled);
  const servers = useMcpServers(Boolean(me.data?.mcp));
  const search = Boolean(servers.data?.items.some((server) => server.web_search));
  const calculation = Boolean(servers.data?.items.some((server) => server.id === CALCULATION_ID));
  const files = Boolean(servers.data?.items.some((server) => server.id === FILES_ID));
  const shown = SECTIONS.filter(
    (section) =>
      (mail || !section.mail) &&
      (search || !section.search) &&
      (calculation || !section.calculation) &&
      (files || !section.files),
  );
  return (
    <section className="page">
      <div className="page-inner narrow">
        <p className="pk-lead">{t("help.lead", { partner })}</p>
        {shown.map((section) => (
          <section key={section.id} className="pk-card" aria-labelledby={section.id}>
            <div className="pk-card-head">
              <h2 id={section.id}>{section.to ? <Link to={section.to}>{t(section.title)}</Link> : t(section.title)}</h2>
            </div>
            <p>{t(section.text, { partner })}</p>
          </section>
        ))}
      </div>
    </section>
  );
}
