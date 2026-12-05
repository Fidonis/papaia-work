// Where work-bff sends the sign-in window after the provider (concept W2 §11.3). Opened as a
// window of the workplace, it reports the result to it and closes; opened on its own, it says
// what happened.

import { useEffect } from "react";
import { Link, useSearchParams } from "react-router";

import { useFrameTitle } from "../../frame/FrameBridge";
import { Icon } from "../../frame/Icon";
import { useI18n } from "../../i18n";
import { ErrorText, redirectFailure } from "../../lib/errors";
import { CONNECT_MESSAGE } from "./connect";

export function ConnectedPage() {
  const { t } = useI18n();
  const [params] = useSearchParams();
  const result = params.get("result") ?? "";
  const server = params.get("server") ?? "";
  const ref = params.get("ref") ?? "";
  const connected = result === "connected";
  useFrameTitle(connected ? t("connected.title") : t("connected.failedTitle"));

  useEffect(() => {
    const opener = window.opener as Window | null;
    if (!opener) return;
    opener.postMessage({ type: CONNECT_MESSAGE, result, server, ref }, window.location.origin);
    window.close();
  }, [result, server, ref]);

  return (
    <div className="splash">
      {connected ? <Icon name="circle-check" size="lg" /> : <Icon name="unplug" size="lg" />}

      <p>{connected ? t("connected.text") : <ErrorText failure={redirectFailure(result, ref)} />}</p>
      <Link className="pk-btn" data-pk-variant="secondary" to="/connections#tools">
        {t("connected.toSettings")}
      </Link>
    </div>
  );
}
