// Where work-bff sends the sign-in window after the provider (concept W2 §11.3). Opened as a
// window of the workplace, it reports the result to it and closes; opened on its own, it says
// what happened.

import { IconCircleCheck, IconPlugOff } from "@tabler/icons-react";
import { useEffect } from "react";
import { Link, useSearchParams } from "react-router";

import { useI18n } from "../../i18n";
import { toolErrorText } from "../chat/ToolLines";
import { CONNECT_MESSAGE } from "./connect";

export function ConnectedPage() {
  const { t } = useI18n();
  const [params] = useSearchParams();
  const result = params.get("result") ?? "";
  const server = params.get("server") ?? "";
  const connected = result === "connected";

  useEffect(() => {
    const opener = window.opener as Window | null;
    if (!opener) return;
    opener.postMessage({ type: CONNECT_MESSAGE, result, server }, window.location.origin);
    window.close();
  }, [result, server]);

  return (
    <div className="splash">
      {connected ? <IconCircleCheck size={28} aria-hidden /> : <IconPlugOff size={28} aria-hidden />}
      <h1>{connected ? t("connected.title") : t("connected.failedTitle")}</h1>
      <p>{connected ? t("connected.text") : toolErrorText(t, result)}</p>
      <Link className="btn" to="/settings#tools">
        {t("connected.toSettings")}
      </Link>
    </div>
  );
}
