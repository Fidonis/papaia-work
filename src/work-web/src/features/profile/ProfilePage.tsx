import { useQueryClient } from "@tanstack/react-query";
import { useEffect, type ReactNode } from "react";

import { keys, useMe, useProfile } from "../../api/queries";
import type { Profile } from "../../api/types";
import { Badge, Button } from "../../frame/controls";
import { Icon } from "../../frame/Icon";
import { List, ListRow } from "../../frame/lists";
import { SignOutForm } from "../../frame/parts";
import { EmptyState } from "../../frame/states";
import { useI18n } from "../../i18n";
import { initials, issuerHost, languageName } from "../../lib/person";
import { useFormats } from "../../frame/formats";

function Section({ id, title, lead, children }: { id: string; title: string; lead?: string; children: ReactNode }) {
  return (
    <section className="pk-card" aria-labelledby={id}>
      <div className="pk-card-head">
        <h2 id={id}>{title}</h2>
      </div>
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
    <Badge tone="success" icon="circle-check">
      {t("profile.verified")}
    </Badge>
  ) : (
    <Badge tone="warning">{t("profile.unverified")}</Badge>
  );
}

function ProfileView({ profile }: { profile: Profile }) {
  const { t, locale } = useI18n();
  const formats = useFormats();
  const when = (iso: string | null) => (iso ? formats.dateTime(iso) : null);
  const idp = issuerHost(profile.issuer);
  const dev = profile.source === "dev";

  return (
    <>
      <p className="pk-lead">{dev ? t("profile.lead.dev") : t("profile.lead", { idp })}</p>
      {profile.fresh ? null : (
        <p className="status error" role="status">
          {t("profile.stale")}
        </p>
      )}

      <section className="pk-card profile-head" aria-label={t("profile.title")}>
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
          <List label={t("profile.roles")} density="compact">
            {profile.roles.map((role) => (
              <ListRow key={role} primary={<Badge tone={role === profile.work_role ? "success" : "neutral"}>{role}</Badge>} />
            ))}
          </List>
        ) : (
          <EmptyState compact>{t("profile.roles.none")}</EmptyState>
        )}
        <small className="muted">{t("profile.workRole", { role: profile.work_role })}</small>
        {profile.groups.length ? (
          <>
            <h3 className="profile-sub">{t("profile.groups")}</h3>
            <List label={t("profile.groups")} density="compact">
              {profile.groups.map((group) => (
                <ListRow key={group} primary={<Badge>{group}</Badge>} />
              ))}
            </List>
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
        <div className="pk-cluster">
          {profile.account_url ? (
            <a className="pk-btn" data-pk-variant="secondary" href={profile.account_url} target="_blank" rel="noopener noreferrer">
              <Icon name="external-link" size="sm" />
              {t("profile.manage")}
            </a>
          ) : null}
          <SignOutForm />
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
    <section className="page">
      <div className="page-inner narrow">
        {profile.isPending ? <p className="muted">{t("app.loading")}</p> : null}
        {profile.isError ? (
          <div className="pk-cluster">
            <p className="status error" role="status">
              {t("profile.error")}
            </p>
            <Button icon="refresh-cw" onClick={() => void profile.refetch()}>
              {t("app.retry")}
            </Button>
          </div>
        ) : null}
        {profile.data ? <ProfileView profile={profile.data} /> : null}
      </div>
    </section>
  );
}
