// "Werkzeuge und Anmeldungen" on the page "Konten und Anmeldungen" (concept W2 §10.5): the
// person's own defaults for new conversations, the providers they connected, and their personal
// keys.

import { useQueryClient } from "@tanstack/react-query";
import { IconKey, IconPlug, IconTrash } from "@tabler/icons-react";
import { useState, type FormEvent } from "react";

import { api } from "../../api/client";
import { keys, useConnections, useMcpServers } from "../../api/queries";
import type { McpServer } from "../../api/types";
import { useI18n } from "../../i18n";
import { connectServer } from "../tools/connect";
import { STATE_KEYS } from "../tools/ToolsMenu";

function KeyForm({ server, onSaved }: { server: McpServer; onSaved: () => void }) {
  const { t } = useI18n();
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!value.trim()) return;
    setBusy(true);
    try {
      await api(`/api/v1/mcp/servers/${server.id}/key`, { method: "PUT", body: { key: value.trim() } });
      setValue("");
      onSaved();
    } finally {
      setBusy(false);
    }
  };
  return (
    <form className="tool-key" onSubmit={submit}>
      <label className="field">
        <span>{t("toolSettings.key", { server: server.title })}</span>
        <input
          className="input"
          type="password"
          autoComplete="off"
          value={value}
          onChange={(event) => setValue(event.target.value)}
        />
      </label>
      <button type="submit" className="btn sm" disabled={busy || !value.trim()}>
        <IconKey size={14} aria-hidden />
        {t("toolSettings.saveKey")}
      </button>
    </form>
  );
}

export function ToolSettings({ credentials }: { credentials: boolean }) {
  const { t, locale } = useI18n();
  const queryClient = useQueryClient();
  const servers = useMcpServers();
  const connections = useConnections(credentials);
  const [notice, setNotice] = useState<string | null>(null);

  const refresh = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: keys.mcpServers }),
      queryClient.invalidateQueries({ queryKey: keys.connections }),
    ]);
  };
  const setDefault = async (server: McpServer, value: string) => {
    const on = value === "on" ? true : value === "off" ? false : null;
    await api("/api/v1/me/mcp-defaults", { method: "PUT", body: { items: { [server.id]: on } } });
    await refresh();
  };
  const disconnect = async (serverId: string) => {
    await api(`/api/v1/mcp/servers/${serverId}/connection`, { method: "DELETE" });
    await refresh();
  };
  const deleteKey = async (serverId: string) => {
    await api(`/api/v1/mcp/servers/${serverId}/key`, { method: "DELETE" });
    await refresh();
  };
  const connect = async (server: McpServer) => {
    setNotice(null);
    const { result } = await connectServer(server.id);
    await refresh();
    if (result !== "connected" && result !== "closed") setNotice(t("tools.connectFailed"));
  };

  const list = servers.data?.items ?? [];
  if (!list.length) return <p className="muted">{t("toolSettings.none")}</p>;
  const date = new Intl.DateTimeFormat(locale, { dateStyle: "medium" });

  return (
    <div className="tool-settings">
      <table className="tool-defaults">
        <caption className="sr-only">{t("toolSettings.defaults")}</caption>
        <thead>
          <tr>
            <th scope="col">{t("toolSettings.server")}</th>
            <th scope="col">{t("toolSettings.state")}</th>
            <th scope="col">{t("toolSettings.default")}</th>
          </tr>
        </thead>
        <tbody>
          {list.map((server) => (
            <tr key={server.id}>
              <th scope="row">
                {server.title}
                {server.external ? <span className="tag warn">{t("tools.external")}</span> : null}
              </th>
              <td>
                {t(STATE_KEYS[server.state])}
                {server.state === "sign_in" && server.mode === "oauth" && credentials ? (
                  <button type="button" className="btn xs" onClick={() => void connect(server)}>
                    <IconPlug size={12} aria-hidden />
                    {t("tools.connect")}
                  </button>
                ) : null}
              </td>
              <td>
                <select
                  aria-label={t("toolSettings.defaultFor", { server: server.title })}
                  value={server.personal_default === null ? "admin" : server.personal_default ? "on" : "off"}
                  onChange={(event) => void setDefault(server, event.target.value)}
                  disabled={server.state === "request" || server.state === "requested"}
                >
                  <option value="admin">
                    {server.default_on ? t("toolSettings.asSetOn") : t("toolSettings.asSetOff")}
                  </option>
                  <option value="on">{t("toolSettings.on")}</option>
                  <option value="off">{t("toolSettings.off")}</option>
                </select>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {notice ? <p className="alert error">{notice}</p> : null}

      {credentials ? (
        <>
          <h3>{t("toolSettings.connections")}</h3>
          {connections.data?.length ? (
            <ul className="tool-connections">
              {connections.data.map((connection) => (
                <li key={connection.server_id}>
                  <span>
                    <b>{connection.title}</b>
                    <small>
                      {connection.kind === "key" ? t("toolSettings.personalKey") : t("toolSettings.signedIn")}
                      {" · "}
                      {t("toolSettings.since", { date: date.format(new Date(connection.connected_at)) })}
                      {connection.last_used_at
                        ? ` · ${t("toolSettings.lastUsed", { date: date.format(new Date(connection.last_used_at)) })}`
                        : ""}
                    </small>
                  </span>
                  <button
                    type="button"
                    className="btn ghost sm danger"
                    onClick={() =>
                      void (connection.kind === "key" ? deleteKey(connection.server_id) : disconnect(connection.server_id))
                    }
                  >
                    <IconTrash size={14} aria-hidden />
                    {connection.kind === "key" ? t("toolSettings.deleteKey") : t("toolSettings.disconnect")}
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted">{t("toolSettings.noConnections")}</p>
          )}
          {list
            .filter((server) => server.mode === "key" && server.key_scope === "personal")
            .map((server) => (
              <KeyForm key={server.id} server={server} onSaved={() => void refresh()} />
            ))}
        </>
      ) : null}
    </div>
  );
}
