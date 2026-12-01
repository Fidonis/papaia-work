import { useQueryClient } from "@tanstack/react-query";
import { IconCircleCheck, IconExternalLink, IconLogout, IconRefresh } from "@tabler/icons-react";
import { useEffect, type ReactNode } from "react";

import { signOut } from "../../api/client";
import { keys, useMe, useProfile } from "../../api/queries";
import type { Profile } from "../../api/types";
import { useI18n } from "../../i18n";
import { initials, issuerHost, languageName } from "../../lib/person";
import { formatDateTime } from "../analysis/format";

function Section({ id, title, lead, children }: { id: string; title: string; lead?: string; children: ReactNode }) {
  return (
    <section className="card settings-section" aria-labelledby={id}>
      <h2 id={id}>{title}</h2>
      {lead ? <p className="muted">{lead}</p> : null}
      {children}
    </section>
  );
}

/** One line of a description list; left out when there is nothing to show. */
function Row({ label, children }: { label: string; children: ReactNode }) {
  if (children === null || children === undefined || children === "") return null;
  return (
    <>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </>
  );
}

function Verified({ value }: { value: boolean | null }) {
  const { t } = useI18n();
  if (value === null) return null;
  return value ? (
    <span className="tag verified">
      <IconCircleCheck size={12} aria-hidden />
      {t("profile.verified")}
    </span>
  ) : (
    <span className="tag warn">{t("profile.unverified")}</span>
  );
}

function ProfileView({ profile }: { profile: Profile }) {
  const { t, locale } = useI18n();
  const when = (iso: string | null) => (iso ? formatDateTime(locale, iso) : null);
  const idp = issuerHost(profile.issuer);
  const dev = profile.source === "dev";

  return (
    <>
      <p className="lead">{dev ? t("profile.lead.dev") : t("profile.lead", { idp })}</p>
      {profile.fresh ? null : (
        <p className="status error" role="status">
          {t("profile.stale")}
        </p>
      )}

      <section className="card profile-head" aria-label={t("profile.title")}>
        <span className="avatar profile-avatar" aria-hidden>
          {initials(profile.name)}
        </span>
        <div className="profile-who">
          <b className="profile-name">{profile.name}</b>
          {profile.username ? <span className="muted">{profile.username}</span> : null}
          {profile.email ? (
            <span className="profile-mail">
              {profile.email} <Verified value={profile.email_verified} />
            </span>
          ) : null}
        </div>
      </section>

      <Section id="p-person" title={t("profile.person")} lead={dev ? undefined : t("profile.person.lead")}>
        <dl className="account profile-list">
          <Row label={t("profile.givenName")}>{profile.given_name}</Row>
          <Row label={t("profile.familyName")}>{profile.family_name}</Row>
          <Row label={t("profile.username")}>{profile.username}</Row>
          <Row label={t("profile.email")}>
            {profile.email ? (
              <>
                {profile.email} <Verified value={profile.email_verified} />
              </>
            ) : null}
          </Row>
          <Row label={t("profile.phone")}>
            {profile.phone_number ? (
              <>
                {profile.phone_number} <Verified value={profile.phone_number_verified} />
              </>
            ) : null}
          </Row>
          <Row label={t("profile.locale")}>{languageName(profile.locale, locale)}</Row>
          <Row label={t("profile.zoneinfo")}>{profile.zoneinfo}</Row>
          <Row label={t("profile.updated")}>{when(profile.updated_at)}</Row>
        </dl>
      </Section>

      <Section id="p-access" title={t("profile.access")} lead={t("profile.access.lead")}>
        {profile.roles.length ? (
          <ul className="tag-list" aria-label={t("profile.roles")}>
            {profile.roles.map((role) => (
              <li key={role} className={role === profile.work_role ? "tag verified" : "tag subtle"}>
                {role}
              </li>
            ))}
          </ul>
        ) : (
          <p className="muted">{t("profile.roles.none")}</p>
        )}
        <small className="muted">{t("profile.workRole", { role: profile.work_role })}</small>
        {profile.groups.length ? (
          <>
            <h3 className="profile-sub">{t("profile.groups")}</h3>
            <ul className="tag-list" aria-label={t("profile.groups")}>
              {profile.groups.map((group) => (
                <li key={group} className="tag subtle">
                  {group}
                </li>
              ))}
            </ul>
          </>
        ) : null}
      </Section>

      <Section id="p-session" title={t("profile.session")}>
        <dl className="account profile-list">
          <Row label={t("profile.idp")}>
            {dev ? (
              t("profile.idp.dev")
            ) : (
              <span title={profile.issuer ?? undefined}>{idp}</span>
            )}
          </Row>
          <Row label={t("profile.signedInAt")}>{when(profile.signed_in_at)}</Row>
          <Row label={t("profile.sessionStarted")}>{when(profile.session_started_at)}</Row>
          <Row label={t("profile.sessionEnds")}>{when(profile.session_expires_at)}</Row>
          <Row label={t("profile.sub")}>
            <code>{profile.sub}</code>
          </Row>
        </dl>
        <div className="action-row">
          {profile.account_url ? (
            <a className="btn" href={profile.account_url} target="_blank" rel="noopener noreferrer">
              <IconExternalLink size={16} aria-hidden />
              {t("profile.manage")}
            </a>
          ) : null}
          <button type="button" className="btn ghost" onClick={() => void signOut()}>
            <IconLogout size={16} aria-hidden />
            {t("menu.logout")}
          </button>
        </div>
        {profile.account_url ? <small className="muted">{t("profile.manage.help", { idp })}</small> : null}
      </Section>
    </>
  );
}

export function ProfilePage() {
  const { t } = useI18n();
  const me = useMe();
  const profile = useProfile();
  const queryClient = useQueryClient();

  useEffect(() => {
    document.title = `${t("profile.title")} · ${t("app.name")} ${t("app.area")}`;
  }, [t]);

  // A name or address changed at the identity provider: the menu and the greeting follow.
  const fresh = profile.data?.fresh ? profile.data : null;
  const known = me.data;
  useEffect(() => {
    if (!fresh || !known) return;
    if (fresh.name !== known.name || (fresh.email ?? "") !== known.email) {
      void queryClient.invalidateQueries({ queryKey: keys.me });
    }
  }, [fresh, known, queryClient]);

  return (
    <section className="page" aria-labelledby="profile-title">
      <div className="page-inner narrow">
        <h1 id="profile-title" className="page-title">
          {t("profile.title")}
        </h1>
        {profile.isPending ? <p className="muted">{t("app.loading")}</p> : null}
        {profile.isError ? (
          <div className="action-row">
            <p className="status error" role="status">
              {t("profile.error")}
            </p>
            <button type="button" className="btn" onClick={() => void profile.refetch()}>
              <IconRefresh size={16} aria-hidden />
              {t("app.retry")}
            </button>
          </div>
        ) : null}
        {profile.data ? <ProfileView profile={profile.data} /> : null}
      </div>
    </section>
  );
}
