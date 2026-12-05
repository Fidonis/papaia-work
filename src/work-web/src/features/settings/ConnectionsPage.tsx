import { useEffect, useState } from "react";
import { useSearchParams } from "react-router";

import { useMe } from "../../api/queries";
import { useI18n, type Locale, type MessageKey } from "../../i18n";
import { failureParts, redirectFailure } from "../../lib/errors";
import { MailAccounts } from "./MailAccounts";
import { Section } from "./Section";
import { ToolSettings } from "./ToolSettings";

/** Back from the sign-in at Microsoft: `connected`, or the envelope code and its reference. */
function oauthStatus(
  t: (key: MessageKey) => string,
  locale: Locale,
  result: string,
  ref: string | null,
): { ok: boolean; text: string } {
  if (result === "connected") return { ok: true, text: t("settings.mail.oauth.connected") };
  return { ok: false, text: failureParts(redirectFailure(result, ref), locale, t).join(" ") };
}

/**
 * The person's mailboxes and sign-ins at tools. They are set up here also where papaia Me is
 * installed: papaia Me lists and removes mailboxes, but servers, passwords and sign-ins at a
 * provider are entered in the workplace.
 */
export function ConnectionsPage() {
  const { t, locale } = useI18n();
  const me = useMe();
  const [params, setParams] = useSearchParams();
  const mailResult = params.get("mail");
  const mailRef = params.get("ref");
  // Back from the sign-in at Microsoft: /connections?mail=connected, or the code and reference.
  const [mailNotice] = useState(() => (mailResult ? oauthStatus(t, locale, mailResult, mailRef) : null));

  useEffect(() => {
    if (!mailResult) return;
    setParams({}, { replace: true });
    document.getElementById("mail")?.scrollIntoView({ block: "start" });
  }, [mailResult, setParams]);

  if (!me.data) return null;
  const person = me.data;

  return (
    <section className="page">
      <div className="page-inner narrow">
        <p className="pk-lead">{t("connections.lead")}</p>
        {person.mail.enabled ? (
          <MailAccounts mail={person.mail} personName={person.name} initialNotice={mailNotice} />
        ) : null}
        {person.mcp ? (
          <Section id="tools" title={t("toolSettings.title")} lead={t("toolSettings.lead")}>
            <ToolSettings credentials={person.mcp.credentials} />
          </Section>
        ) : null}
        {!person.mail.enabled && !person.mcp ? <p className="muted">{t("connections.none")}</p> : null}
      </div>
    </section>
  );
}
