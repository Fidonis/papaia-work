import { useEffect } from "react";
import { useRoutes, type RouteObject } from "react-router";

import { ApiError } from "./api/client";
import { useMe } from "./api/queries";
import type { MePages } from "./api/types";
import { ServerAdminPage } from "./features/admin/ServerAdminPage";
import { ToolsAdminPage } from "./features/admin/ToolsAdminPage";
import { AnalysesPage } from "./features/analysis/AnalysesPage";
import { AnalysisPage } from "./features/analysis/AnalysisPage";
import { ChatPage } from "./features/chat/ChatPage";
import { ConversationsPage, DeletePage, RenamePage } from "./features/chat/ConversationPages";
import { TurnProvider } from "./features/chat/turns";
import { HelpPage } from "./features/help/HelpPage";
import { MailPage } from "./features/mail/MailPage";
import { ProfilePage } from "./features/profile/ProfilePage";
import { ConnectionsPage } from "./features/settings/ConnectionsPage";
import { SettingsPage } from "./features/settings/SettingsPage";
import { StartPage } from "./features/start/StartPage";
import { ConnectedPage } from "./features/tools/ConnectedPage";
import { Button, Notice } from "./frame/controls";
import { FrameBridge } from "./frame/FrameBridge";
import { Loading, NotFound } from "./frame/parts";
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
 * `ui/pages.yaml`). Pages of the administration need the role and those of mail the module;
 * without, they are not found, as work-bff answers them. With papaia Me (`mePages`) the
 * settings and the profile are Me's pages.
 */
export function appRoutes({
  admin,
  mail,
  mePages = null,
}: {
  admin: boolean;
  mail: boolean;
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
    { path: "mail/:accountId?/:folderId?/:messageId?", element: allowed(mail, <MailPage />) },
    { path: "settings", element: mePages ? <LeaveFor href={mePages.settings} /> : <SettingsPage /> },
    { path: "connections", element: <ConnectionsPage /> },
    { path: "profile", element: mePages ? <LeaveFor href={mePages.profile} /> : <ProfilePage /> },
    // "Anbindungen freischalten", at the place of the kit's administration map; work-bff answers
    // the old paths /verwaltung/werkzeuge… with 308.
    { path: "admin/integrations", element: allowed(admin, <ToolsAdminPage />) },
    { path: "admin/integrations/:id", element: allowed(admin, <ServerAdminPage />) },
    { path: "help", element: <HelpPage /> },
    { path: "verbindung", element: <ConnectedPage /> },
    // The kit's specimen page: work-bff writes it, the front end only some of its sections
    // (frame/SpecimenParts.tsx, mounted by main.tsx instead of the pages).
    { path: "_kit/specimen", element: null },
    { path: "*", element: <NotFound /> },
  ];
}

function Pages({ admin, mail, mePages }: { admin: boolean; mail: boolean; mePages: MePages | null }) {
  return useRoutes(appRoutes({ admin, mail, mePages }));
}

/** The content of every page; the kit's frame around it comes from work-bff. */
export function App() {
  const { t } = useI18n();
  const me = useMe();

  if (me.isPending) return <Loading />;
  if (me.isError) {
    const noRole = me.error instanceof ApiError && me.error.status === 403;
    return (
      <Notice
        tone="error"
        action={
          <Button size="sm" onClick={() => void me.refetch()}>
            {t("app.retry")}
          </Button>
        }
      >
        {noRole ? t("app.noAccess.text") : t("app.error")}
      </Notice>
    );
  }

  return (
    <TurnProvider>
      <FrameBridge>
        <Pages admin={Boolean(me.data.admin)} mail={me.data.mail.enabled} mePages={me.data.me_pages ?? null} />
      </FrameBridge>
    </TurnProvider>
  );
}
