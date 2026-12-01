// Signing in at a server's provider (concept W2 §11.3). The provider's pages open in a window
// of their own; work-bff receives the code, and the window reports back through /verbindung.

import { api } from "../../api/client";

export const CONNECT_MESSAGE = "papaia-mcp";

export interface ConnectResult {
  /** `connected`, `closed` (the window was closed) or the envelope code of the failure. */
  result: string;
  server: string;
  /** The correlation id of a failure. */
  ref?: string | null;
}

/** Opens the sign-in and resolves when the window reports the result (or was closed). */
export async function connectServer(serverId: string): Promise<ConnectResult> {
  // Opened before the request, while the click still counts as the person's own action, so a
  // popup blocker lets it through.
  const popup = window.open("about:blank", "papaia-connect", "popup,width=560,height=720");
  let url: string;
  try {
    ({ url } = await api<{ url: string }>(`/api/v1/mcp/servers/${serverId}/connect`, { method: "POST" }));
  } catch (error) {
    popup?.close();
    throw error;
  }
  if (!popup) {
    window.location.assign(url);
    return new Promise(() => undefined);
  }
  popup.location.href = url;
  return new Promise((resolve) => {
    const done = (result: ConnectResult) => {
      window.removeEventListener("message", onMessage);
      window.clearInterval(watch);
      resolve(result);
    };
    const onMessage = (event: MessageEvent) => {
      const data = event.data as { type?: string; result?: string; server?: string; ref?: string } | null;
      if (event.origin !== window.location.origin || data?.type !== CONNECT_MESSAGE) return;
      done({
        result: String(data.result ?? ""),
        server: String(data.server ?? serverId),
        ref: typeof data.ref === "string" ? data.ref : null,
      });
    };
    window.addEventListener("message", onMessage);
    const watch = window.setInterval(() => {
      if (popup.closed) done({ result: "closed", server: serverId });
    }, 800);
  });
}
