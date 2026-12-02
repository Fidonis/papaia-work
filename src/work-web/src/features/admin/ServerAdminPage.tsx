// One MCP server in Verwaltung > Anbindungen freischalten (concept W2 §8.2, §8.3, §11.1): its approval, the
// sign-in at an external provider, and the tools as the server last listed them.

import { useQueryClient } from "@tanstack/react-query";
import { IconArrowLeft, IconChevronDown } from "@tabler/icons-react";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { api } from "../../api/client";
import { keys, useAdminServer, useMe } from "../../api/queries";
import type { AdminServer, AdminTool, McpMode } from "../../api/types";
import { useFrameTitle } from "../../frame/FrameBridge";
import { useI18n, type MessageKey } from "../../i18n";
import { ErrorText, redirectFailure, useErrorText } from "../../lib/errors";
import { connectServer, type ConnectResult } from "../tools/connect";
import { HEALTH_KEYS, SERVER_STATE_KEYS } from "./ToolsAdminPage";

const DATA_CLASSES = [
  "public",
  "internal",
  "partner_contact",
  "personal",
  "employee",
  "confidential",
  "special",
  "professional_secret",
];
const MODES: McpMode[] = ["forward", "exchange", "oauth", "key", "none"];

type Patch = Partial<{
  title: string;
  description: string;
  mode: McpMode;
  audience: string;
  max_class: string;
  access: AdminServer["access"];
  roles: string[];
  default_on: boolean;
  instructions_mode: AdminServer["instructions_mode"];
  instructions_text: string;
  identity_headers: boolean;
  key_header: string;
  key_scheme: AdminServer["key_scheme"];
  key_scope: AdminServer["key_scope"];
  scopes: string[];
}>;

function ApprovalForm({ server, onSave }: { server: AdminServer; onSave: (patch: Patch) => Promise<void> }) {
  const { t } = useI18n();
  const [form, setForm] = useState<Patch>({});
  const value = <K extends keyof Patch>(key: K): NonNullable<Patch[K]> =>
    (form[key] ?? (server as unknown as Record<string, unknown>)[key] ?? "") as NonNullable<Patch[K]>;
  const set = <K extends keyof Patch>(key: K, next: Patch[K]) => setForm((old) => ({ ...old, [key]: next }));
  const mode = value("mode");
  const internalOnly = !(server.internal && server.internal_host);
  // A catalogue entry is always reached by exchange with its own audience.
  const fromCatalogue = server.catalogue !== null;
  const scopes = value("scopes");

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    await onSave(form);
    setForm({});
  };

  return (
    <form className="card admin-form" onSubmit={submit}>
      <h2>{t("admin.approval.title")}</h2>
      <div className="admin-grid">
        <label className="field">
          <span>{t("admin.f.title")}</span>
          <input className="input" value={value("title")} onChange={(e) => set("title", e.target.value)} />
        </label>
        <label className="field wide">
          <span>{t("admin.f.description")}</span>
          <textarea rows={2} value={value("description")} onChange={(e) => set("description", e.target.value)} />
        </label>
        <label className="field">
          <span>{t("admin.f.mode")}</span>
          <select value={mode} disabled={fromCatalogue} onChange={(e) => set("mode", e.target.value as McpMode)}>
            {MODES.map((name) => (
              <option key={name} value={name} disabled={internalOnly && (name === "forward" || name === "exchange")}>
                {t(`admin.mode.${name}` as MessageKey)}
              </option>
            ))}
          </select>
          <small>{t(fromCatalogue ? "admin.modeHelp.catalogue" : (`admin.modeHelp.${mode}` as MessageKey))}</small>
        </label>
        <label className="field">
          <span>{t("admin.f.maxClass")}</span>
          <select value={value("max_class")} onChange={(e) => set("max_class", e.target.value)}>
            {DATA_CLASSES.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
          <small>{server.internal ? t("admin.maxClassHelp") : t("admin.maxClassHelpExternal")}</small>
        </label>
        {mode === "exchange" ? (
          <label className="field">
            <span>{t("admin.f.audience")}</span>
            <input
              className="input"
              value={value("audience")}
              readOnly={fromCatalogue}
              onChange={(e) => set("audience", e.target.value)}
            />
          </label>
        ) : null}
        {mode === "none" && !internalOnly ? (
          <label className="check">
            <input
              type="checkbox"
              checked={Boolean(value("identity_headers"))}
              onChange={(e) => set("identity_headers", e.target.checked)}
            />
            {t("admin.f.identityHeaders")}
          </label>
        ) : null}
        {mode === "key" ? (
          <>
            <label className="field">
              <span>{t("admin.f.keyScope")}</span>
              <select value={value("key_scope")} onChange={(e) => set("key_scope", e.target.value as "admin" | "personal")}>
                <option value="admin">{t("admin.keyScope.admin")}</option>
                <option value="personal">{t("admin.keyScope.personal")}</option>
              </select>
            </label>
            <label className="field">
              <span>{t("admin.f.keyHeader")}</span>
              <input className="input" value={value("key_header")} onChange={(e) => set("key_header", e.target.value)} />
            </label>
            <label className="field">
              <span>{t("admin.f.keyScheme")}</span>
              <select value={value("key_scheme")} onChange={(e) => set("key_scheme", e.target.value as "bearer" | "plain")}>
                <option value="bearer">Bearer</option>
                <option value="plain">{t("admin.keyScheme.plain")}</option>
              </select>
            </label>
          </>
        ) : null}
        <fieldset className="field wide">
          <span>{t("admin.f.access")}</span>
          {(["all", "roles", "request"] as const).map((name) => (
            <label key={name} className="check">
              <input type="radio" name="access" checked={value("access") === name} onChange={() => set("access", name)} />
              {t(`admin.access.${name}` as MessageKey)}
            </label>
          ))}
        </fieldset>
        {value("access") === "roles" ? (
          <label className="field wide">
            <span>{t("admin.f.roles")}</span>
            <input
              className="input"
              value={(form.roles ?? server.roles).join(", ")}
              onChange={(e) => set("roles", e.target.value.split(",").map((r) => r.trim()))}
            />
          </label>
        ) : null}
        <label className="check wide">
          <input type="checkbox" checked={Boolean(value("default_on"))} onChange={(e) => set("default_on", e.target.checked)} />
          {t("admin.f.defaultOn")}
        </label>
        <label className="field">
          <span>{t("admin.f.instructions")}</span>
          <select
            value={value("instructions_mode")}
            onChange={(e) => set("instructions_mode", e.target.value as AdminServer["instructions_mode"])}
          >
            <option value="use">{t("admin.instructions.use")}</option>
            <option value="ignore">{t("admin.instructions.ignore")}</option>
            <option value="replace">{t("admin.instructions.replace")}</option>
          </select>
        </label>
        {value("instructions_mode") === "replace" ? (
          <label className="field wide">
            <span>{t("admin.f.instructionsText")}</span>
            <textarea
              rows={3}
              value={value("instructions_text")}
              onChange={(e) => set("instructions_text", e.target.value)}
            />
          </label>
        ) : null}
        {mode === "oauth" && server.oauth?.scopes_supported.length ? (
          <fieldset className="field wide">
            <span>{t("admin.f.scopes")}</span>
            <div className="admin-scopes">
              {server.oauth.scopes_supported.map((scope) => (
                <label key={scope} className="check">
                  <input
                    type="checkbox"
                    checked={scopes.includes(scope)}
                    onChange={(e) =>
                      set("scopes", e.target.checked ? [...scopes, scope] : scopes.filter((s) => s !== scope))
                    }
                  />
                  <code>{scope}</code>
                </label>
              ))}
            </div>
          </fieldset>
        ) : null}
      </div>
      <div className="row-end">
        <button type="submit" className="btn primary" disabled={!Object.keys(form).length}>
          {t("admin.save")}
        </button>
      </div>
    </form>
  );
}

function SignIn({ server, run }: { server: AdminServer; run: (path: string, body?: unknown) => Promise<void> }) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const [kind, setKind] = useState<"auto" | "cimd" | "dcr" | "preregistered">("auto");
  const [clientId, setClientId] = useState("");
  const [secret, setSecret] = useState("");
  const [result, setResult] = useState<ConnectResult | null>(null);
  const oauth = server.oauth;
  const test = async () => {
    const outcome = await connectServer(server.id);
    setResult(outcome);
    await queryClient.invalidateQueries({ queryKey: keys.adminServer(server.id) });
  };
  return (
    <section className="card" aria-labelledby="admin-signin">
      <h2 id="admin-signin">{t("admin.signIn.title")}</h2>
      {!oauth ? (
        <>
          <p className="muted">{t("admin.signIn.lead")}</p>
          <button type="button" className="btn" onClick={() => void run("sign-in/discover")}>
            {t("admin.signIn.discover")}
          </button>
        </>
      ) : (
        <>
          <dl className="admin-facts">
            <dt>{t("admin.signIn.issuer")}</dt>
            <dd className="mono">{oauth.issuer}</dd>
            <dt>{t("admin.signIn.resource")}</dt>
            <dd className="mono">{oauth.resource}</dd>
            <dt>{t("admin.signIn.offers")}</dt>
            <dd>
              {[oauth.cimd_supported ? "CIMD" : null, oauth.dcr_supported ? "DCR" : null, oauth.iss_supported ? "iss" : null]
                .filter(Boolean)
                .join(" · ") || "—"}
            </dd>
            <dt>{t("admin.signIn.registration")}</dt>
            <dd>{oauth.registration ? `${oauth.registration} · ${oauth.client_id}` : t("admin.signIn.none")}</dd>
          </dl>
          <div className="admin-grid">
            <label className="field">
              <span>{t("admin.signIn.kind")}</span>
              <select value={kind} onChange={(e) => setKind(e.target.value as typeof kind)}>
                <option value="auto">{t("admin.signIn.auto")}</option>
                <option value="cimd">CIMD</option>
                <option value="dcr">DCR</option>
                <option value="preregistered">{t("admin.signIn.preregistered")}</option>
              </select>
            </label>
            {kind === "preregistered" ? (
              <>
                <label className="field">
                  <span>Client ID</span>
                  <input className="input" value={clientId} onChange={(e) => setClientId(e.target.value)} />
                </label>
                <label className="field">
                  <span>Client Secret</span>
                  <input
                    className="input"
                    type="password"
                    autoComplete="off"
                    value={secret}
                    onChange={(e) => setSecret(e.target.value)}
                  />
                </label>
              </>
            ) : null}
          </div>
          <p className="muted">{t("admin.signIn.redirect")}</p>
          <div className="row-end">
            <button type="button" className="btn" onClick={() => void run("sign-in/discover")}>
              {t("admin.signIn.again")}
            </button>
            <button
              type="button"
              className="btn"
              onClick={() =>
                void run("sign-in/register", { kind, client_id: clientId, client_secret: secret }).then(() => setSecret(""))
              }
            >
              {t("admin.signIn.register")}
            </button>
            <button type="button" className="btn primary" disabled={!oauth.registration} onClick={() => void test()}>
              {t("admin.signIn.test")}
            </button>
          </div>
          {result ? (
            <p className="muted">
              {result.result === "connected" ? (
                t("connected.title")
              ) : result.result === "closed" ? (
                t("tools.error.closed")
              ) : (
                <ErrorText failure={redirectFailure(result.result, result.ref)} />
              )}
            </p>
          ) : null}
        </>
      )}
    </section>
  );
}

function ToolRow({ tool, onPatch }: { tool: AdminTool; onPatch: (patch: Partial<AdminTool>) => void }) {
  const { t } = useI18n();
  const hint = tool.annotations.readOnlyHint;
  return (
    <tr className={`tool-${tool.state}`}>
      <th scope="row">
        <details>
          <summary>
            <code>{tool.name}</code> {tool.title && tool.title !== tool.name ? `· ${tool.title}` : ""}
            <IconChevronDown size={12} aria-hidden />
          </summary>
          <p>{tool.description}</p>
          <pre className="mono">{JSON.stringify(tool.input_schema, null, 2)}</pre>
        </details>
      </th>
      <td>
        <span className={`tag state-${tool.state}`}>{t(`admin.tool.${tool.state}` as MessageKey)}</span>
      </td>
      <td>
        <select
          aria-label={t("admin.tool.access", { tool: tool.name })}
          value={tool.access}
          onChange={(e) => onPatch({ access: e.target.value as "read" | "write" })}
        >
          <option value="read">{t("admin.tool.read")}</option>
          <option value="write">{t("admin.tool.write")}</option>
        </select>
        {typeof hint === "boolean" ? (
          <small className="muted"> {hint ? t("admin.tool.hintRead") : t("admin.tool.hintWrite")}</small>
        ) : null}
      </td>
      <td>
        <label className="switch-inline">
          <input
            type="checkbox"
            role="switch"
            aria-label={t("admin.tool.enabled", { tool: tool.name })}
            checked={tool.enabled && tool.state !== "changed" && tool.state !== "undeclared"}
            disabled={tool.state === "undeclared"}
            onChange={(e) => onPatch({ enabled: e.target.checked })}
          />
          <i className="switch" aria-hidden />
        </label>
      </td>
    </tr>
  );
}

export function ServerAdminPage() {
  const errorText = useErrorText();
  const { id } = useParams<{ id: string }>();
  const { t, locale } = useI18n();
  const me = useMe();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const server = useAdminServer(id);
  const [error, setError] = useState<string | null>(null);
  const [adminKey, setAdminKey] = useState("");

  useFrameTitle(server.data?.title);

  if (!me.data?.admin || !id) return null;
  if (!server.data) return <section className="page"><p className="muted">{t("app.loading")}</p></section>;
  const data = server.data;

  const store = async (next: AdminServer) => {
    queryClient.setQueryData(keys.adminServer(id), next);
    await queryClient.invalidateQueries({ queryKey: keys.adminServers });
  };
  const call = async (path: string, method: string, body?: unknown) => {
    setError(null);
    try {
      const next = await api<AdminServer | undefined>(`/api/v1/admin/mcp/servers/${id}${path}`, { method, body });
      if (next) await store(next);
      else await queryClient.invalidateQueries({ queryKey: keys.adminServer(id) });
    } catch (caught) {
      setError(errorText(caught));
      throw caught;
    }
  };
  const run = (path: string, body?: unknown) => call(`/${path}`, "POST", body).catch(() => undefined);
  const patchTools = (items: { name: string; enabled?: boolean; access?: string }[]) =>
    call("/tools", "PATCH", { items }).catch(() => undefined);
  const remove = async () => {
    if (!window.confirm(t("admin.removeConfirm", { server: data.title }))) return;
    await call("", "DELETE").catch(() => undefined);
    await queryClient.invalidateQueries({ queryKey: keys.adminServers });
    void navigate("/admin/integrations");
  };
  const date = new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short" });
  const readable = data.tools.filter((tool) => tool.access === "read" && tool.state !== "offered");

  return (
    <section className="page">
      <div className="page-inner">
        <Link to="/admin/integrations" className="btn ghost sm">
          <IconArrowLeft size={14} aria-hidden />
          {t("admin.title")}
        </Link>
        <p className="admin-head">
          <span className={`tag state-${data.state}`}>{t(SERVER_STATE_KEYS[data.state])}</span>
          <span className="tag subtle">{t(HEALTH_KEYS[data.health])}</span>
          {!data.internal ? <span className="tag warn">{t("tools.external")}</span> : null}
          <span className="mono">{data.url}</span>
          <span className="muted">{data.origin}</span>
        </p>
        {data.approved_at ? (
          <p className="muted">
            {t("admin.approvedBy", { who: data.approved_by ?? "", date: date.format(new Date(data.approved_at)) })}
          </p>
        ) : null}
        {data.instructions_changed ? <p className="alert error">{t("admin.instructionsChanged")}</p> : null}
        {data.state === "review" ? <p className="alert error">{t("admin.reviewNote")}</p> : null}
        {data.catalogue?.blocked ? (
          <p className="alert error">
            {t("admin.blockedNote", { reason: t(`admin.blocked.${data.catalogue.blocked}` as MessageKey) })}
          </p>
        ) : null}
        {error ? <p className="alert error" role="alert">{error}</p> : null}

        <div className="admin-actions">
          <button type="button" className="btn" onClick={() => void run("probe")}>
            {t("admin.probe")}
          </button>
          <button type="button" className="btn" onClick={() => void run("discover")}>
            {t("admin.discover")}
          </button>
          {data.state !== "approved" && data.state !== "paused" ? (
            <button type="button" className="btn primary" disabled={!data.discovered} onClick={() => void run("approve")}>
              {t("admin.approve")}
            </button>
          ) : null}
          {data.state === "approved" ? (
            <button type="button" className="btn danger" onClick={() => void run("pause")}>
              {t("admin.pause")}
            </button>
          ) : null}
          {data.state === "paused" ? (
            <button type="button" className="btn primary" onClick={() => void run("resume")}>
              {t("admin.resume")}
            </button>
          ) : null}
          {data.connected ? (
            <button type="button" className="btn danger" onClick={() => void call("/connections", "DELETE").catch(() => undefined)}>
              {t("admin.disconnectAll", { n: String(data.connected) })}
            </button>
          ) : null}
          {data.origin === "manual" ? (
            <button type="button" className="btn danger" onClick={() => void remove()}>
              {t("admin.remove")}
            </button>
          ) : null}
        </div>
        {!data.discovered ? <p className="muted">{t("admin.discoverFirst")}</p> : null}

        <ApprovalForm key={data.id + data.mode} server={data} onSave={(patch) => call("", "PATCH", patch).catch(() => undefined)} />

        {data.mode === "oauth" ? <SignIn server={data} run={run} /> : null}

        {data.mode === "key" && data.key_scope === "admin" ? (
          <form
            className="card admin-key"
            onSubmit={(event) => {
              event.preventDefault();
              void call("/key", "PUT", { key: adminKey }).then(() => setAdminKey("")).catch(() => undefined);
            }}
          >
            <h2>{t("admin.key.title")}</h2>
            <p className="muted">{data.admin_key_set ? t("admin.key.set") : t("admin.key.notSet")}</p>
            <label className="field">
              <span>{t("admin.key.label")}</span>
              <input className="input" type="password" autoComplete="off" value={adminKey} onChange={(e) => setAdminKey(e.target.value)} />
            </label>
            <div className="row-end">
              <button type="submit" className="btn primary" disabled={!adminKey}>
                {t("admin.save")}
              </button>
            </div>
          </form>
        ) : null}

        <section className="card" aria-labelledby="admin-tools">
          <h2 id="admin-tools">{t("admin.tools.title")}</h2>
          <p className="muted">{t("admin.tools.lead")}</p>
          {data.tools.length ? (
            <>
              <table className="admin-tools">
                <thead>
                  <tr>
                    <th scope="col">{t("admin.tools.tool")}</th>
                    <th scope="col">{t("admin.tools.state")}</th>
                    <th scope="col">{t("admin.tools.access")}</th>
                    <th scope="col">{t("admin.tools.offered")}</th>
                  </tr>
                </thead>
                <tbody>
                  {data.tools.map((tool) => (
                    <ToolRow key={tool.name} tool={tool} onPatch={(patch) => void patchTools([{ name: tool.name, ...patch }])} />
                  ))}
                </tbody>
              </table>
              {readable.length ? (
                <div className="row-end">
                  <button
                    type="button"
                    className="btn"
                    onClick={() => void patchTools(readable.map((tool) => ({ name: tool.name, enabled: true })))}
                  >
                    {t("admin.tools.approveRead", { n: String(readable.length) })}
                  </button>
                </div>
              ) : null}
            </>
          ) : (
            <p className="muted">{t("admin.tools.none")}</p>
          )}
          {data.seen_instructions ? (
            <details className="admin-instructions">
              <summary>{t("admin.instructions.seen")}</summary>
              <pre>{data.seen_instructions}</pre>
            </details>
          ) : null}
        </section>
      </div>
    </section>
  );
}
