import { useEffect } from "react";
import { useRoutes, type RouteObject } from "react-router";

import { ApiError } from "./api/client";
import { useFrame, useMe } from "./api/queries";
import type { Me, MePages } from "./api/types";
import { PresetAdminPage } from "./features/admin/PresetAdminPage";
import { PresetsAdminPage } from "./features/admin/PresetsAdminPage";
import { ServerAdminPage } from "./features/admin/ServerAdminPage";
import { TelemetryAdminPage } from "./features/admin/TelemetryAdminPage";
import { ToolsAdminPage } from "./features/admin/ToolsAdminPage";
import { AnalysesPage } from "./features/analysis/AnalysesPage";
import { AnalysisPage } from "./features/analysis/AnalysisPage";
import { ChatPage } from "./features/chat/ChatPage";
import { AnalysisDeletePage, AnalysisRenamePage } from "./features/analysis/AnalysisPages";
import { ConversationsPage, DeletePage, RenamePage } from "./features/chat/ConversationPages";
import { TurnProvider } from "./features/chat/turns";
import { DebugNotices } from "./features/debug/DebugNotices";
import { HelpPage } from "./features/help/HelpPage";
import { MailPage } from "./features/mail/MailPage";
import { OwnPresetEditPage } from "./features/presets/OwnPresetEditPage";
import { OwnPresetsPage } from "./features/presets/OwnPresetsPage";
import { PresetPage } from "./features/presets/PresetPage";
import { ProfilePage } from "./features/profile/ProfilePage";
import { ProjectNewPage } from "./features/projects/ProjectNewPage";
import { ProjectPage } from "./features/projects/ProjectPage";
import { ProjectsPage } from "./features/projects/ProjectsPage";
import { ConnectionsPage } from "./features/settings/ConnectionsPage";
import { SettingsPage } from "./features/settings/SettingsPage";
import { StartPage } from "./features/start/StartPage";
import { ConnectedPage } from "./features/tools/ConnectedPage";
import { updateShell } from "./frame/bridge";
import { Button } from "./frame/controls";
import { DEFAULT_TIME_ZONE, TimeZoneProvider } from "./frame/formats";
import { FrameBridge } from "./frame/FrameBridge";
import { NotFound } from "./frame/parts";
import { Loading, StateLine, StatePage, useStateTitle } from "./frame/states";
import { ToastProvider } from "./frame/toasts";
import { useI18n } from "./i18n";

/** A page that papaia Me took over: the browser goes there, as work-bff's 308 sends it. */
export function LeaveFor({ href }: { href: string }) {
  useEffect(() => {
    window.location.replace(href);
  }, [href]);
  return <Loading />;
}

/**
 * The pages of the workplace: the same paths as work-bff's route table (`frame/pages.py`,
 * `ui/pages.yaml`). Pages of the administration need the role, those of mail the module and that
 * of the telemetry a receiver; without, they are not found, as work-bff answers them. With papaia Me (`mePages`) the
 * settings and the profile are Me's pages.
 */
export function appRoutes({
  admin,
  mail,
  telemetry = false,
  mePages = null,
}: {
  admin: boolean;
  mail: boolean;
  telemetry?: boolean;
  mePages?: MePages | null;
}): RouteObject[] {
  const allowed = (when: boolean, element: React.ReactNode) => (when ? element : <NotFound />);
  return [
    { index: true, element: <StartPage /> },
    { path: "c", element: <ConversationsPage /> },
    { path: "c/:id", element: <ChatPage /> },
    { path: "c/:id/rename", element: <RenamePage /> },
    { path: "c/:id/delete", element: <DeletePage /> },
    { path: "analyses", element: <AnalysesPage /> },
    { path: "analyses/:id", element: <AnalysisPage /> },
    { path: "analyses/:id/rename", element: <AnalysisRenamePage /> },
    { path: "analyses/:id/delete", element: <AnalysisDeletePage /> },
    { path: "mail/:accountId?/:folderId?/:messageId?", element: allowed(mail, <MailPage />) },
    { path: "settings", element: mePages ? <LeaveFor href={mePages.settings} /> : <SettingsPage /> },
    { path: "connections", element: <ConnectionsPage /> },
    { path: "profile", element: mePages ? <LeaveFor href={mePages.profile} /> : <ProfilePage /> },
    // "Anbindungen freischalten", at the place of the kit's administration map; work-bff answers
    // the old paths /verwaltung/werkzeuge… with 308.
    { path: "admin/integrations", element: allowed(admin, <ToolsAdminPage />) },
    { path: "admin/integrations/:id", element: allowed(admin, <ServerAdminPage />) },
    // The person's own presets, and a preset's own address, which other modules link to.
    { path: "presets", element: <OwnPresetsPage /> },
    { path: "presets/new", element: <OwnPresetEditPage /> },
    { path: "presets/:id", element: <PresetPage /> },
    { path: "presets/:id/edit", element: <OwnPresetEditPage /> },
    { path: "projects", element: <ProjectsPage /> },
    { path: "projects/new", element: <ProjectNewPage /> },
    { path: "projects/:id", element: <ProjectPage /> },
    { path: "admin/presets", element: allowed(admin, <PresetsAdminPage />) },
    { path: "admin/presets/:id", element: allowed(admin, <PresetAdminPage />) },
    { path: "admin/telemetry", element: allowed(telemetry, <TelemetryAdminPage />) },
    { path: "help", element: <HelpPage /> },
    { path: "verbindung", element: <ConnectedPage /> },
    // The kit's specimen page: work-bff writes it, the front end only some of its sections
    // (frame/SpecimenParts.tsx, mounted by main.tsx instead of the pages).
    { path: "_kit/specimen", element: null },
    { path: "*", element: <NotFound /> },
  ];
}

function Pages({ me }: { me: Me }) {
  return useRoutes(
    appRoutes({
      admin: Boolean(me.admin),
      mail: me.mail.enabled,
      telemetry: Boolean(me.telemetry),
      mePages: me.me_pages ?? null,
    }),
  );
}

/** The state "Kein Zugang" of a person without the workplace's role; its title in the h1. */
function NoAccess({ correlationId }: { correlationId: string | null }) {
  const title = useStateTitle()("no_access");
  useEffect(() => updateShell({ title, focus: false }), [title]);
  return <StatePage kind="no_access" correlationId={correlationId} />;
}

/** Dates and times below in the installation's time zone, as the frame's route table says it. */
function InstallationZone({ children }: { children: React.ReactNode }) {
  const frame = useFrame();
  return <TimeZoneProvider value={frame.data?.time_zone ?? DEFAULT_TIME_ZONE}>{children}</TimeZoneProvider>;
}

/** The content of every page; the kit's frame around it comes from work-bff. */
export function App() {
  const { t } = useI18n();
  const me = useMe();

  // work-bff wrote the loading state into the mount point already: no second delay.
  if (me.isPending) return <Loading delay={0} onRetry={() => void me.refetch()} />;
  if (me.isError) {
    if (me.error instanceof ApiError && me.error.status === 403) {
      return <NoAccess correlationId={me.error.envelope.correlationId || null} />;
    }
    return (
      <StateLine
        kind="stopped"
        action={
          <Button size="sm" onClick={() => void me.refetch()}>
            {t("app.retry")}
          </Button>
        }
      />
    );
  }

  return (
    <InstallationZone>
      <ToastProvider>
        <TurnProvider>
          <FrameBridge>
            <DebugNotices />
            <Pages me={me.data} />
          </FrameBridge>
        </TurnProvider>
      </ToastProvider>
    </InstallationZone>
  );
}
