// Verwaltung > Werkzeuge (concept W2 §8.4): the MCP servers of the directory and those added
// by hand, their approval state and health, adding an external server, requests from people.

import { useQueryClient } from "@tanstack/react-query";
import { IconPlus, IconServer2 } from "@tabler/icons-react";
import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";

import { ApiError, api } from "../../api/client";
import { keys, useAccessRequests, useAdminServers, useMe } from "../../api/queries";
import type { AdminServer } from "../../api/types";
import { useI18n, type MessageKey } from "../../i18n";
import { toolErrorText } from "../chat/ToolLines";

export const SERVER_STATE_KEYS: Record<AdminServer["state"], MessageKey> = {
  new: "admin.state.new",
  approved: "admin.state.approved",
  paused: "admin.state.paused",
  review: "admin.state.review",
  removed: "admin.state.removed",
};

export const HEALTH_KEYS: Record<AdminServer["health"], MessageKey> = {
  unknown: "admin.health.unknown",
  reachable: "admin.health.reachable",
  unreachable: "admin.health.unreachable",
  auth_error: "admin.health.auth_error",
};

function AddServer({ external }: { external: boolean }) {
  const { t } = useI18n();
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
      void navigate(`/verwaltung/werkzeuge/${server.id}`);
    } catch (caught) {
      setError(caught instanceof ApiError ? toolErrorText(t, caught.detail) : t("tools.error.unknown"));
    }
  };
  return (
    <form className="card admin-add" onSubmit={submit}>
      <h2>{t("admin.add.title")}</h2>
      <p className="muted">{external ? t("admin.add.lead") : t("admin.add.leadInternal")}</p>
      <div className="admin-add-row">
        <label className="field">
          <span>{t("admin.add.url")}</span>
          <input
            className="input"
            type="url"
            required
            placeholder="https://mcp.example.org/mcp"
            value={url}
            onChange={(event) => setUrl(event.target.value)}
          />
        </label>
        <label className="field">
          <span>{t("admin.add.name")}</span>
          <input className="input" required value={title} onChange={(event) => setTitle(event.target.value)} />
        </label>
        <button type="submit" className="btn primary" disabled={!url.trim() || !title.trim()}>
          <IconPlus size={16} aria-hidden />
          {t("admin.add.submit")}
        </button>
      </div>
      {error ? <p className="alert error">{error}</p> : null}
    </form>
  );
}

function Requests() {
  const { t, locale } = useI18n();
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
  const date = new Intl.DateTimeFormat(locale, { dateStyle: "medium" });
  return (
    <section className="card" aria-labelledby="admin-requests">
      <h2 id="admin-requests">{t("admin.requests.title")}</h2>
      <ul className="admin-requests">
        {requests.data.map((request) => (
          <li key={request.id}>
            <span>
              <b>{request.name || request.sub}</b> · {request.server_title}
              <small>
                {date.format(new Date(request.created_at))}
                {request.reason ? ` · ${request.reason}` : ""}
              </small>
            </span>
            <button type="button" className="btn sm" onClick={() => void decide(request.id, "decline")}>
              {t("admin.requests.decline")}
            </button>
            <button type="button" className="btn sm primary" onClick={() => void decide(request.id, "grant")}>
              {t("admin.requests.grant")}
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

export function ToolsAdminPage() {
  const { t } = useI18n();
  const me = useMe();
  const servers = useAdminServers();

  useEffect(() => {
    document.title = `${t("admin.title")} · ${t("app.name")} ${t("app.area")}`;
  }, [t]);

  if (!me.data?.admin) {
    return (
      <section className="page">
        <div className="page-inner narrow">
          <p className="muted">{t("admin.noAccess")}</p>
        </div>
      </section>
    );
  }

  const items = servers.data?.items ?? [];
  return (
    <section className="page" aria-labelledby="admin-title">
      <div className="page-inner">
        <h1 id="admin-title" className="page-title">
          {t("admin.title")}
        </h1>
        <p className="lead">{t("admin.lead")}</p>
        {servers.data && !servers.data.credentials ? (
          <p className="alert info">{t("admin.noCredentials")}</p>
        ) : null}
        <Requests />
        <div className="card">
          {items.length ? (
            <table className="admin-servers">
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
                      <Link to={`/verwaltung/werkzeuge/${server.id}`}>
                        <IconServer2 size={14} aria-hidden /> {server.title}
                      </Link>
                      {!server.internal ? <span className="tag warn">{t("tools.external")}</span> : null}
                      <small className="mono">{server.url}</small>
                    </th>
                    <td>{server.origin}</td>
                    <td>{t(`admin.mode.${server.mode}` as MessageKey)}</td>
                    <td>
                      <span className={`tag state-${server.state}`}>{t(SERVER_STATE_KEYS[server.state])}</span>
                    </td>
                    <td>{t(HEALTH_KEYS[server.health])}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="muted">{servers.isPending ? t("app.loading") : t("admin.empty")}</p>
          )}
        </div>
        <AddServer external={Boolean(servers.data?.allow_external)} />
      </div>
    </section>
  );
}
