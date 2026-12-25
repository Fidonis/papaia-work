// "Werkzeuge und Anmeldungen" on the page "Konten und Anmeldungen" (concept W2 §10.5): the
// person's own defaults for new conversations, the providers they connected, and their personal
// keys.

import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { api } from "../../api/client";
import { keys, useConnections, useMcpServers, useSaveSettings, useSettings } from "../../api/queries";
import type { McpServer } from "../../api/types";
import { Badge, Button, Check, Field, Notice } from "../../frame/controls";
import { useFormats } from "../../frame/formats";
import { List, ListRow, TableScroll } from "../../frame/lists";
import { EmptyState } from "../../frame/states";
import { useI18n } from "../../i18n";
import { serverTitle } from "../tools/builtin";
import { connectServer } from "../tools/connect";
import { stateKey } from "../tools/ToolsMenu";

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
      <Field label={t("toolSettings.key", { server: server.title })}>
        {(control) => (
          <input
            {...control}
            type="password"
            autoComplete="off"
            value={value}
            onChange={(event) => setValue(event.target.value)}
          />
        )}
      </Field>
      <Button icon="key" size="sm" type="submit" disabled={busy || !value.trim()}>
        {t("toolSettings.saveKey")}
      </Button>
    </form>
  );
}

export function ToolSettings({ credentials }: { credentials: boolean }) {
  const { t } = useI18n();
  const formats = useFormats();
  const queryClient = useQueryClient();
  const servers = useMcpServers();
  const connections = useConnections(credentials);
  const settings = useSettings();
  const saveSettings = useSaveSettings();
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
  if (!list.length)
    return (
      <EmptyState icon="plug" compact>
        {t("toolSettings.none")}
      </EmptyState>
    );

  return (
    <div className="tool-settings">
      {list.some((server) => server.auto_pick) ? (
        <Check
          role="switch"
          label={t("toolSettings.auto")}
          hint={t("toolSettings.auto.help")}
          checked={settings.auto_tools}
          onChange={(event) => void saveSettings({ auto_tools: event.target.checked })}
        />
      ) : null}
      <TableScroll label={t("toolSettings.defaults")}>
        <table className="pk-table">
          <caption className="pk-sr-only">{t("toolSettings.defaults")}</caption>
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
                  {serverTitle(server, t)}
                  {server.external ? <Badge tone="warning">{t("tools.external")}</Badge> : null}
                </th>
                <td>
                  {t(stateKey(server))}
                  {server.state === "sign_in" && server.mode === "oauth" && credentials ? (
                    <Button icon="plug" size="sm" onClick={() => void connect(server)}>
                      {t("tools.connect")}
                    </Button>
                  ) : null}
                </td>
                <td>
                  {server.new_off ? <p className="muted">{t("toolSettings.newOff")}</p> : null}
                  <select
                    aria-label={t("toolSettings.defaultFor", { server: serverTitle(server, t) })}
                    value={server.personal_default === null ? "admin" : server.personal_default ? "on" : "off"}
                    onChange={(event) => void setDefault(server, event.target.value)}
                    disabled={server.new_off || server.state === "request" || server.state === "requested"}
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
      </TableScroll>
      {notice ? <Notice tone="error">{notice}</Notice> : null}

      {credentials ? (
        <>
          <h3>{t("toolSettings.connections")}</h3>
          {connections.data?.length ? (
            <List label={t("toolSettings.connections")}>
              {connections.data.map((connection) => (
                <ListRow
                  key={connection.server_id}
                  symbol={connection.kind === "key" ? "key" : "plug"}
                  primary={connection.title}
                  meta={
                    <>
                      {connection.kind === "key" ? t("toolSettings.personalKey") : t("toolSettings.signedIn")}
                      {" · "}
                      {t("toolSettings.since", { date: formats.date(connection.connected_at) })}
                      {connection.last_used_at
                        ? ` · ${t("toolSettings.lastUsed", { date: formats.date(connection.last_used_at) })}`
                        : ""}
                    </>
                  }
                  trail={
                    <Button
                      icon="trash-2"
                      variant="danger"
                      size="sm"
                      onClick={() =>
                        void (connection.kind === "key" ? deleteKey(connection.server_id) : disconnect(connection.server_id))
                      }
                    >
                      {connection.kind === "key" ? t("toolSettings.deleteKey") : t("toolSettings.disconnect")}
                    </Button>
                  }
                />
              ))}
            </List>
          ) : (
            <EmptyState icon="plug" compact>
              {t("toolSettings.noConnections")}
            </EmptyState>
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
