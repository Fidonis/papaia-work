// One MCP server in Verwaltung > Anbindungen freischalten (concept W2 §8.2, §8.3, §11.1): its approval, the
// sign-in at an external provider, and the tools as the server last listed them.

import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { api } from "../../api/client";
import { keys, useAdminServer, useMe } from "../../api/queries";
import type { AdminServer, AdminTool, McpMode } from "../../api/types";
import { Badge, Button, Check, Field, Notice } from "../../frame/controls";
import { useFrameTitle } from "../../frame/FrameBridge";
import { DestructiveDialog } from "../../frame/dialog";
import { useFormats } from "../../frame/formats";
import { Icon } from "../../frame/Icon";
import { TableScroll } from "../../frame/lists";
import { NoAccessPage } from "../../frame/parts";
import { EmptyState, ErrorMessage, Loading } from "../../frame/states";
import { useI18n, type MessageKey } from "../../i18n";
import { ErrorText, failureOf, redirectFailure, useErrorText } from "../../lib/errors";
import { connectServer, type ConnectResult } from "../tools/connect";
import { HEALTH_KEYS, SERVER_STATE_KEYS, stateTone } from "./ToolsAdminPage";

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
  auto_pick: boolean;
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
  // The web search takes no class above what the catalogue declares for it.
  const limit = server.class_limit;
  const classes = limit ? DATA_CLASSES.slice(0, DATA_CLASSES.findIndex((name) => name === limit) + 1) : DATA_CLASSES;

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    await onSave(form);
    setForm({});
  };

  return (
    <form className="pk-card" onSubmit={submit}>
      <div className="pk-card-head">
        <h2>{t("admin.approval.title")}</h2>
      </div>
      <div className="admin-grid">
        <Field label={t("admin.f.title")}>
          {(control) => <input {...control} value={value("title")} onChange={(e) => set("title", e.target.value)} />}
        </Field>
        <Field label={t("admin.f.description")} className="wide">
          {(control) => (
            <textarea
              {...control}
              rows={2}
              value={value("description")}
              onChange={(e) => set("description", e.target.value)}
            />
          )}
        </Field>
        <Field
          label={t("admin.f.mode")}
          hint={t(fromCatalogue ? "admin.modeHelp.catalogue" : (`admin.modeHelp.${mode}` as MessageKey))}
        >
          {(control) => (
            <select
              {...control}
              value={mode}
              disabled={fromCatalogue}
              onChange={(e) => set("mode", e.target.value as McpMode)}
            >
              {MODES.map((name) => (
                <option key={name} value={name} disabled={internalOnly && (name === "forward" || name === "exchange")}>
                  {t(`admin.mode.${name}` as MessageKey)}
                </option>
              ))}
            </select>
          )}
        </Field>
        <Field
          label={t("admin.f.maxClass")}
          hint={
            limit
              ? t("admin.maxClassHelpLimit", { max: t(`dataClass.${limit}` as MessageKey) })
              : server.internal
                ? t("admin.maxClassHelp")
                : t("admin.maxClassHelpExternal")
          }
        >
          {(control) => (
            <select {...control} value={value("max_class")} onChange={(e) => set("max_class", e.target.value)}>
              {classes.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </select>
          )}
        </Field>
        {mode === "exchange" ? (
          <Field label={t("admin.f.audience")}>
            {(control) => (
              <input
                {...control}
                value={value("audience")}
                readOnly={fromCatalogue}
                onChange={(e) => set("audience", e.target.value)}
              />
            )}
          </Field>
        ) : null}
        {mode === "none" && !internalOnly ? (
          <Check
            label={t("admin.f.identityHeaders")}
            checked={Boolean(value("identity_headers"))}
            onChange={(e) => set("identity_headers", e.target.checked)}
          />
        ) : null}
        {mode === "key" ? (
          <>
            <Field label={t("admin.f.keyScope")}>
              {(control) => (
                <select
                  {...control}
                  value={value("key_scope")}
                  onChange={(e) => set("key_scope", e.target.value as "admin" | "personal")}
                >
                  <option value="admin">{t("admin.keyScope.admin")}</option>
                  <option value="personal">{t("admin.keyScope.personal")}</option>
                </select>
              )}
            </Field>
            <Field label={t("admin.f.keyHeader")}>
              {(control) => (
                <input {...control} value={value("key_header")} onChange={(e) => set("key_header", e.target.value)} />
              )}
            </Field>
            <Field label={t("admin.f.keyScheme")}>
              {(control) => (
                <select
                  {...control}
                  value={value("key_scheme")}
                  onChange={(e) => set("key_scheme", e.target.value as "bearer" | "plain")}
                >
                  <option value="bearer">Bearer</option>
                  <option value="plain">{t("admin.keyScheme.plain")}</option>
                </select>
              )}
            </Field>
          </>
        ) : null}
        <fieldset className="pk-field wide">
          <legend>{t("admin.f.access")}</legend>
          {(["all", "roles", "request"] as const).map((name) => (
            <label key={name}>
              <input type="radio" name="access" checked={value("access") === name} onChange={() => set("access", name)} />
              {t(`admin.access.${name}` as MessageKey)}
            </label>
          ))}
        </fieldset>
        {value("access") === "roles" ? (
          <Field label={t("admin.f.roles")} className="wide">
            {(control) => (
              <input
                {...control}
                value={(form.roles ?? server.roles).join(", ")}
                onChange={(e) => set("roles", e.target.value.split(",").map((r) => r.trim()))}
              />
            )}
          </Field>
        ) : null}
        <Check
          label={t("admin.f.defaultOn")}
          className="wide"
          checked={Boolean(value("default_on"))}
          onChange={(e) => set("default_on", e.target.checked)}
        />
        {server.new_off ? <p className="muted wide">{t("admin.newOff")}</p> : null}
        <Check
          label={t("admin.f.autoPick")}
          hint={t("admin.f.autoPick.help")}
          className="wide"
          checked={value("auto_pick") !== false}
          onChange={(e) => set("auto_pick", e.target.checked)}
        />
        <Field label={t("admin.f.instructions")}>
          {(control) => (
            <select
              {...control}
              value={value("instructions_mode")}
              onChange={(e) => set("instructions_mode", e.target.value as AdminServer["instructions_mode"])}
            >
              <option value="use">{t("admin.instructions.use")}</option>
              <option value="ignore">{t("admin.instructions.ignore")}</option>
              <option value="replace">{t("admin.instructions.replace")}</option>
            </select>
          )}
        </Field>
        {value("instructions_mode") === "replace" ? (
          <Field label={t("admin.f.instructionsText")} className="wide">
            {(control) => (
              <textarea
                {...control}
                rows={3}
                value={value("instructions_text")}
                onChange={(e) => set("instructions_text", e.target.value)}
              />
            )}
          </Field>
        ) : null}
        {mode === "oauth" && server.oauth?.scopes_supported.length ? (
          <fieldset className="pk-field wide">
            <legend>{t("admin.f.scopes")}</legend>
            <div className="pk-cluster">
              {server.oauth.scopes_supported.map((scope) => (
                <label key={scope}>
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
      <div className="pk-form-actions">
        <Button variant="primary" type="submit" disabled={!Object.keys(form).length}>
          {t("admin.save")}
        </Button>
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
    <section className="pk-card" aria-labelledby="admin-signin">
      <div className="pk-card-head">
        <h2 id="admin-signin">{t("admin.signIn.title")}</h2>
      </div>
      {!oauth ? (
        <>
          <p className="muted">{t("admin.signIn.lead")}</p>
          <Button onClick={() => void run("sign-in/discover")}>
            {t("admin.signIn.discover")}
          </Button>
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
            <Field label={t("admin.signIn.kind")}>
              {(control) => (
                <select {...control} value={kind} onChange={(e) => setKind(e.target.value as typeof kind)}>
                  <option value="auto">{t("admin.signIn.auto")}</option>
                  <option value="cimd">CIMD</option>
                  <option value="dcr">DCR</option>
                  <option value="preregistered">{t("admin.signIn.preregistered")}</option>
                </select>
              )}
            </Field>
            {kind === "preregistered" ? (
              <>
                <Field label="Client ID">
                  {(control) => <input {...control} value={clientId} onChange={(e) => setClientId(e.target.value)} />}
                </Field>
                <Field label="Client Secret">
                  {(control) => (
                    <input
                      {...control}
                      type="password"
                      autoComplete="off"
                      value={secret}
                      onChange={(e) => setSecret(e.target.value)}
                    />
                  )}
                </Field>
              </>
            ) : null}
          </div>
          <p className="muted">{t("admin.signIn.redirect")}</p>
          <div className="pk-form-actions">
            <Button variant="primary" disabled={!oauth.registration} onClick={() => void test()}>
              {t("admin.signIn.test")}
            </Button>
            <Button onClick={() => void run("sign-in/discover")}>
              {t("admin.signIn.again")}
            </Button>
            <Button
              onClick={() =>
                void run("sign-in/register", { kind, client_id: clientId, client_secret: secret }).then(() => setSecret(""))
              }
            >
              {t("admin.signIn.register")}
            </Button>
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
        <details className="admin-tool">
          <summary>
            <code>{tool.name}</code> {tool.title && tool.title !== tool.name ? `· ${tool.title}` : ""}
            <Icon name="chevron-down" size="sm" />
          </summary>
          <p>{tool.description}</p>
          <pre className="mono">{JSON.stringify(tool.input_schema, null, 2)}</pre>
        </details>
      </th>
      <td>
        <Badge tone={stateTone(tool.state)}>{t(`admin.tool.${tool.state}` as MessageKey)}</Badge>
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
        <input
          type="checkbox"
          role="switch"
          aria-label={t("admin.tool.enabled", { tool: tool.name })}
          checked={tool.enabled && tool.state !== "changed" && tool.state !== "undeclared"}
          disabled={tool.state === "undeclared"}
          onChange={(e) => onPatch({ enabled: e.target.checked })}
        />
      </td>
    </tr>
  );
}

export function ServerAdminPage() {
  const errorText = useErrorText();
  const { id } = useParams<{ id: string }>();
  const { t } = useI18n();
  const formats = useFormats();
  const me = useMe();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const server = useAdminServer(id);
  const [error, setError] = useState<string | null>(null);
  const [adminKey, setAdminKey] = useState("");
  const [removing, setRemoving] = useState(false);
  // On by default where the catalogue's operations propose "liest"; a server added by hand only
  // hints at it itself.
  const [approveRead, setApproveRead] = useState<boolean | null>(null);
  const [defaultOn, setDefaultOn] = useState<boolean | null>(null);
  const [discoveryError, setDiscoveryError] = useState<string | null>(null);

  useFrameTitle(server.data?.title);

  if (!me.data?.admin) return <NoAccessPage />;
  if (!id) return null;
  if (server.isError) return <ErrorMessage failure={failureOf(server.error)} onRetry={() => void server.refetch()} />;
  if (!server.data) return <Loading />;
  const data = server.data;

  const store = async (next: AdminServer) => {
    queryClient.setQueryData(keys.adminServer(id), next);
    await queryClient.invalidateQueries({ queryKey: keys.adminServers });
  };
  const call = async (path: string, method: string, body?: unknown) => {
    setError(null);
    setDiscoveryError(null);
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
    setRemoving(false);
    await call("", "DELETE").catch(() => undefined);
    await queryClient.invalidateQueries({ queryKey: keys.adminServers });
    void navigate("/admin/integrations");
  };
  const readTools = approveRead ?? data.catalogue !== null;
  // New reading tools only: a changed tool is reviewed on its own.
  const readable = data.tools.filter((tool) => tool.access === "read" && tool.state === "new");
  const approve = async () => {
    setDiscoveryError(null);
    const body = { read_tools: readTools, default_on: defaultOn ?? data.default_on };
    try {
      const next = await api<AdminServer>(`/api/v1/admin/mcp/servers/${id}/approve`, { method: "POST", body });
      setDiscoveryError(next.discovery_error ?? null);
      await store(next);
    } catch (caught) {
      setError(errorText(caught));
    }
  };
  const live = data.state === "approved";
  const pairing =
    data.audience && (data.catalogue?.blocked === "not_approved" || discoveryError === "exchange_refused")
      ? `papaia-ctl pairing approve --client=${data.work_client} --audience=${data.audience} --effects=r`
      : null;

  return (
    <section className="page">
      <div className="page-inner">
        <Link to="/admin/integrations" className="pk-btn" data-pk-variant="ghost" data-pk-size="sm">
          <Icon name="arrow-left" size="sm" />
          {t("admin.title")}
        </Link>
        <p className="admin-head">
          <Badge tone={stateTone(data.state)}>{t(SERVER_STATE_KEYS[data.state])}</Badge>
          <Badge>{t(HEALTH_KEYS[data.health])}</Badge>
          {!data.internal ? <Badge tone="warning">{t("tools.external")}</Badge> : null}
          <span className="mono">{data.url}</span>
          <span className="muted">{data.origin}</span>
        </p>
        {data.approved_at ? (
          <p className="muted">
            {t("admin.approvedBy", { who: data.approved_by ?? "", date: formats.dateTime(data.approved_at) })}
          </p>
        ) : null}
        {data.instructions_changed ? (
          <Notice tone="error" role="status">
            {t("admin.instructionsChanged")}
          </Notice>
        ) : null}
        {data.state === "review" ? (
          <Notice tone="error" role="status">
            {t("admin.reviewNote")}
          </Notice>
        ) : null}
        {data.catalogue?.blocked ? (
          <Notice tone="error" role="status">
            {t("admin.blockedNote", { reason: t(`admin.blocked.${data.catalogue.blocked}` as MessageKey) })}
          </Notice>
        ) : null}
        {pairing ? (
          <Notice tone="error" role="status">
            {t("admin.pairingNote", { client: data.work_client, audience: data.audience ?? "" })}
            <br />
            <code className="mono">{pairing}</code>
            <br />
            {t("admin.pairingMore")}
          </Notice>
        ) : null}
        {discoveryError ? (
          <Notice tone="error" role="status">
            {t("admin.discoveryFailed", { reason: discoveryError })}
          </Notice>
        ) : live && !data.tools.length ? (
          <Notice tone="warning" role="status">
            {t("admin.noToolsKnown")}
          </Notice>
        ) : live && !data.tools.some((tool) => tool.state === "offered") ? (
          <Notice tone="warning" role="status">
            {t("admin.noToolsOffered")}
          </Notice>
        ) : null}
        {error ? <Notice tone="error">{error}</Notice> : null}

        <div className="pk-cluster admin-actions">
          <Button onClick={() => void run("probe")}>
            {t("admin.probe")}
          </Button>
          <Button onClick={() => void run("discover")}>
            {t("admin.discover")}
          </Button>
          {data.state !== "approved" && data.state !== "paused" ? (
            <>
              <Button variant="primary" onClick={() => void approve()}>
                {t("admin.approve")}
              </Button>
              <Check
                label={t("admin.approveRead")}
                checked={readTools}
                onChange={(e) => setApproveRead(e.target.checked)}
              />
              <Check
                label={t("admin.approveDefaultOn")}
                checked={defaultOn ?? data.default_on}
                onChange={(e) => setDefaultOn(e.target.checked)}
              />
              {data.new_off ? <p className="muted">{t("admin.newOff")}</p> : null}
            </>
          ) : null}
          {data.state === "approved" ? (
            <Button variant="danger" onClick={() => void run("pause")}>
              {t("admin.pause")}
            </Button>
          ) : null}
          {data.state === "paused" ? (
            <Button variant="primary" onClick={() => void run("resume")}>
              {t("admin.resume")}
            </Button>
          ) : null}
          {data.connected ? (
            <Button variant="danger" onClick={() => void call("/connections", "DELETE").catch(() => undefined)}>
              {t("admin.disconnectAll", { n: String(data.connected) })}
            </Button>
          ) : null}
          {data.origin === "manual" ? (
            <Button variant="danger" onClick={() => setRemoving(true)}>
              {t("admin.remove")}
            </Button>
          ) : null}
          {removing ? (
              <DestructiveDialog
                id="work-server-remove"
                object={data.title}
                modal
                onCancel={() => setRemoving(false)}
                onDelete={() => void remove()}
              />
          ) : null}
        </div>
        {!data.discovered ? <p className="muted">{t("admin.discoverFirst")}</p> : null}

        <ApprovalForm key={data.id + data.mode} server={data} onSave={(patch) => call("", "PATCH", patch).catch(() => undefined)} />

        {data.mode === "oauth" ? <SignIn server={data} run={run} /> : null}

        {data.mode === "key" && data.key_scope === "admin" ? (
          <form
            className="pk-card"
            onSubmit={(event) => {
              event.preventDefault();
              void call("/key", "PUT", { key: adminKey }).then(() => setAdminKey("")).catch(() => undefined);
            }}
          >
            <div className="pk-card-head">
              <h2>{t("admin.key.title")}</h2>
            </div>
            <p className="muted">{data.admin_key_set ? t("admin.key.set") : t("admin.key.notSet")}</p>
            <Field label={t("admin.key.label")}>
              {(control) => (
                <input
                  {...control}
                  type="password"
                  autoComplete="off"
                  value={adminKey}
                  onChange={(e) => setAdminKey(e.target.value)}
                />
              )}
            </Field>
            <div className="pk-form-actions">
              <Button variant="primary" type="submit" disabled={!adminKey}>
                {t("admin.save")}
              </Button>
            </div>
          </form>
        ) : null}

        <section className="pk-card" aria-labelledby="admin-tools">
          <div className="pk-card-head">
            <h2 id="admin-tools">{t("admin.tools.title")}</h2>
          </div>
          <p className="muted">{t("admin.tools.lead")}</p>
          {data.tools.length ? (
            <>
              <TableScroll label={t("admin.tools.title")}>
                <table className="pk-table">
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
              </TableScroll>
              {readable.length ? (
                <div className="pk-cluster">
                  <Button
                    onClick={() => void patchTools(readable.map((tool) => ({ name: tool.name, enabled: true })))}
                  >
                    {t("admin.tools.approveRead", { n: String(readable.length) })}
                  </Button>
                </div>
              ) : null}
            </>
          ) : (
            <EmptyState icon="plug" compact>
              {t("admin.tools.none")}
            </EmptyState>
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
