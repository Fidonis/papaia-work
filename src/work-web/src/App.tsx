import { IconLock, IconPlugOff } from "@tabler/icons-react";
import { useEffect } from "react";
import { Route, Routes } from "react-router";

import { ApiError } from "./api/client";
import { useMe } from "./api/queries";
import { ServerAdminPage } from "./features/admin/ServerAdminPage";
import { ToolsAdminPage } from "./features/admin/ToolsAdminPage";
import { AnalysesPage } from "./features/analysis/AnalysesPage";
import { AnalysisPage } from "./features/analysis/AnalysisPage";
import { ChatPage } from "./features/chat/ChatPage";
import { MailPage } from "./features/mail/MailPage";
import { StartPage } from "./features/start/StartPage";
import { TurnProvider } from "./features/chat/turns";
import { ProfilePage } from "./features/profile/ProfilePage";
import { SettingsPage } from "./features/settings/SettingsPage";
import { ConnectedPage } from "./features/tools/ConnectedPage";
import { useI18n } from "./i18n";
import { Logo, Shell } from "./layout/Shell";
import { applyTheme } from "./lib/theme";

function Splash({ children }: { children: React.ReactNode }) {
  return (
    <div className="splash">
      <div className="brand">
        <Logo />
        <span>papaia</span>
      </div>
      {children}
    </div>
  );
}

export function App() {
  const { t, applyChoice } = useI18n();
  const me = useMe();

  // Language and colour scheme are stored with the person, so they follow them across devices.
  const locale = me.data?.settings.locale;
  const theme = me.data?.settings.theme;
  useEffect(() => {
    if (locale) applyChoice(locale);
  }, [locale, applyChoice]);
  useEffect(() => {
    if (theme) applyTheme(theme);
  }, [theme]);

  if (me.isPending) {
    return (
      <Splash>
        <p className="muted">{t("app.loading")}</p>
      </Splash>
    );
  }
  if (me.isError) {
    const noRole = me.error instanceof ApiError && me.error.status === 403;
    return (
      <Splash>
        {noRole ? <IconLock size={28} aria-hidden /> : <IconPlugOff size={28} aria-hidden />}
        <h1>{noRole ? t("app.noAccess.title") : t("app.error")}</h1>
        {noRole ? <p>{t("app.noAccess.text")}</p> : null}
        <button type="button" className="btn" onClick={() => void me.refetch()}>
          {t("app.retry")}
        </button>
      </Splash>
    );
  }

  return (
    <TurnProvider>
      <Routes>
        <Route path="verbindung" element={<ConnectedPage />} />
        <Route element={<Shell me={me.data} />}>
          <Route index element={<StartPage />} />
          <Route path="c/:id" element={<ChatPage />} />
          <Route path="analyses" element={<AnalysesPage />} />
          <Route path="analyses/:id" element={<AnalysisPage />} />
          <Route path="mail/:accountId?/:folderId?/:messageId?" element={<MailPage />} />
          <Route path="profile" element={<ProfilePage />} />
          <Route path="settings" element={<SettingsPage />} />
          <Route path="verwaltung/werkzeuge" element={<ToolsAdminPage />} />
          <Route path="verwaltung/werkzeuge/:id" element={<ServerAdminPage />} />
          <Route path="*" element={<StartPage />} />
        </Route>
      </Routes>
    </TurnProvider>
  );
}
