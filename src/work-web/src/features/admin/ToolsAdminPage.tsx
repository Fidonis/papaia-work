// Verwaltung > Anbindungen freischalten (concept W2 §8.4, D35): the MCP servers of the directory and those added
// by hand, their approval state and health, adding an external server, requests from people.

import { panelRowActionsLabel } from "@papaia/kit";
import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";

import { api } from "../../api/client";
import { keys, useAccessRequests, useAdminServers, useMe } from "../../api/queries";
import type { AdminServer, AdminTool } from "../../api/types";
import { Badge, Button, Field, Notice, type Tone } from "../../frame/controls";
import { Moment } from "../../frame/formats";
import { Icon, SPRITE } from "../../frame/Icon";
import { List, ListRow, TableScroll } from "../../frame/lists";
import { ActionsMenu, NoAccessPage } from "../../frame/parts";
import { EmptyState, ErrorMessage, Skeleton } from "../../frame/states";
import { useI18n, type MessageKey } from "../../i18n";
import { failureOf, useErrorText } from "../../lib/errors";

export const SERVER_STATE_KEYS: Record<AdminServer["state"], MessageKey> = {
  new: "admin.state.new",
  approved: "admin.state.approved",
  paused: "admin.state.paused",
  review: "admin.state.review",
  removed: "admin.state.removed",
};

/**
 * The badge tone of a server's or a tool's state: approved or offered, waiting for a look
 * (paused, under review, changed, removed, gone), or neither.
 */
export function stateTone(state: AdminServer["state"] | AdminTool["state"]): Tone | "neutral" {
  switch (state) {
    case "approved":
    case "offered":
      return "success";
    case "paused":
    case "review":
    case "changed":
    case "removed":
    case "gone":
      return "error";
    default:
      return "neutral";
  }
}

export const HEALTH_KEYS: Record<AdminServer["health"], MessageKey> = {
  unknown: "admin.health.unknown",
  reachable: "admin.health.reachable",
  unreachable: "admin.health.unreachable",
  auth_error: "admin.health.auth_error",
};

function AddServer({ external }: { external: boolean }) {
  const { t } = useI18n();
  const errorText = useErrorText();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [url, setUrl] = useState("");
  const [title, setTitle] = useState("");
  const [error, setError] = useState<string | null>(null);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    try {
      const server = await api<AdminServer>("/api/v1/admin/mcp/servers", {
        method: "POST",
        body: { url: url.trim(), title: title.trim() },
      });
      await queryClient.invalidateQueries({ queryKey: keys.adminServers });
      void navigate(`/admin/integrations/${server.id}`);
    } catch (caught) {
      setError(errorText(caught));
    }
  };
  return (
    <form className="pk-card" onSubmit={submit}>
      <div className="pk-card-head">
        <h2>{t("admin.add.title")}</h2>
      </div>
      <p className="muted">{external ? t("admin.add.lead") : t("admin.add.leadInternal")}</p>
      <div className="admin-add-row">
        <Field label={t("admin.add.url")} required>
          {(control) => (
            <input
              {...control}
              type="url"
              placeholder="https://mcp.example.org/mcp"
              value={url}
              onChange={(event) => setUrl(event.target.value)}
            />
          )}
        </Field>
        <Field label={t("admin.add.name")} required>
          {(control) => <input {...control} value={title} onChange={(event) => setTitle(event.target.value)} />}
        </Field>
        <Button icon="plus" variant="primary" type="submit" disabled={!url.trim() || !title.trim()}>
          {t("admin.add.submit")}
        </Button>
      </div>
      {error ? <Notice tone="error">{error}</Notice> : null}
    </form>
  );
}

function Requests() {
  const { t , locale } = useI18n();
  const queryClient = useQueryClient();
  const requests = useAccessRequests();
  if (!requests.data?.length) return null;
  const decide = async (id: string, decision: "grant" | "decline") => {
    await api(`/api/v1/admin/mcp/requests/${id}`, { method: "POST", body: { decision } });
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: keys.adminRequests }),
      queryClient.invalidateQueries({ queryKey: keys.adminServers }),
    ]);
  };
  return (
    <section className="pk-card" aria-labelledby="admin-requests">
      <div className="pk-card-head">
        <h2 id="admin-requests">{t("admin.requests.title")}</h2>
      </div>
      <List label={t("admin.requests.title")}>
        {requests.data.map((request) => {
          const who = request.name || request.sub;
          return (
            <ListRow
              key={request.id}
              symbol="me"
              primary={
                <>
                  <b>{who}</b> · {request.server_title}
                </>
              }
              meta={
                <>
                  <Moment value={request.created_at} show="date" />
                  {request.reason ? ` · ${request.reason}` : ""}
                </>
              }
              trail={
                <>
                  <Button variant="primary" size="sm" onClick={() => void decide(request.id, "grant")}>
                    {t("admin.requests.grant")}
                  </Button>
                  <ActionsMenu
                    label={panelRowActionsLabel(`${who} · ${request.server_title}`, locale)}
                    sprite={SPRITE}
                    size="sm"
                    items={[
                      {
                        label: t("admin.requests.decline"),
                        href: "",
                        onSelect: () => void decide(request.id, "decline"),
                      },
                    ]}
                  />
                </>
              }
            />
          );
        })}
      </List>
    </section>
  );
}

export function ToolsAdminPage() {
  const { t } = useI18n();
  const me = useMe();
  const servers = useAdminServers();

  if (!me.data?.admin) return <NoAccessPage />;

  const items = servers.data?.items ?? [];
  return (
    <section className="page">
      <div className="page-inner">
        <p className="pk-lead">{t("admin.lead")}</p>
        <div className="pk-cluster preset-actions">
          <Link to="/admin/presets" className="pk-btn" data-pk-variant="secondary" data-pk-size="sm">
            {t("presets.manage")}
          </Link>
          {me.data.telemetry ? (
            <Link to="/admin/telemetry" className="pk-btn" data-pk-variant="secondary" data-pk-size="sm">
              {t("telemetry.manage")}
            </Link>
          ) : null}
        </div>
        {servers.data && !servers.data.credentials ? (
          <Notice tone="info">{t("admin.noCredentials")}</Notice>
        ) : null}
        <Requests />
        {servers.isPending ? (
          <Skeleton lines={3} />
        ) : servers.isError ? (
          <ErrorMessage failure={failureOf(servers.error)} onRetry={() => void servers.refetch()} />
        ) : items.length ? (
          <TableScroll label={t("admin.title")}>
            <table className="pk-table">
              <thead>
                <tr>
                  <th scope="col">{t("admin.col.server")}</th>
                  <th scope="col">{t("admin.col.origin")}</th>
                  <th scope="col">{t("admin.col.mode")}</th>
                  <th scope="col">{t("admin.col.state")}</th>
                  <th scope="col">{t("admin.col.health")}</th>
                </tr>
              </thead>
              <tbody>
                {items.map((server) => (
                  <tr key={server.id}>
                    <th scope="row">
                      <Link to={`/admin/integrations/${server.id}`}>
                        <Icon name="server" size="sm" /> {server.title}
                      </Link>
                      {!server.internal ? <Badge tone="warning">{t("tools.external")}</Badge> : null}
                      <small className="mono">{server.url}</small>
                    </th>
                    <td>{server.origin}</td>
                    <td>{t(`admin.mode.${server.mode}` as MessageKey)}</td>
                    <td>
                      <Badge tone={stateTone(server.state)}>{t(SERVER_STATE_KEYS[server.state])}</Badge>
                      {server.catalogue?.blocked ? (
                        <Badge tone="warning">{t(`admin.blocked.${server.catalogue.blocked}` as MessageKey)}</Badge>
                      ) : null}
                    </td>
                    <td>{t(HEALTH_KEYS[server.health])}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableScroll>
        ) : (
          <EmptyState icon="server">{t("admin.empty")}</EmptyState>
        )}
        <AddServer external={Boolean(servers.data?.allow_external)} />
      </div>
    </section>
  );
}
