# W2 — MCP servers in papaia-work: add-ons and external servers

| | |
|---|---|
| **Component** | `papaia-work` (work-bff, work-engine, work-web). Changes proposed in the papaia core, papaia-addons, papaia-manager and the MCP servers of the suite (§14) |
| **Status** | Concept, draft of 2026-11-22. Extends [W1](concept.md) §7.1, §7.2 and §12. It amends D9 for a transition (D19) and moves the approval pages of §12 into papaia-work (D25). The part inside papaia-work is implemented (see §15.1); the upstream proposals are not filed |
| **Checked against** | Working copies of `papaia` (`releases/1.9.0`), `papaia-addons`, `papaia-manager`, `papaia-studio`, `papaia-flow`, `qdrant-mcp-rbac`, `paperless-mcp-rbac`, `mediawiki-mcp-rbac`, `qdrant-ingest` and `papaia-knowledge-map` on 2026-11-22. External: MCP specification 2026-07-28, LibreChat documentation (v0.8.9), Atlassian Rovo MCP documentation and Keycloak 26.8 documentation, all read on 2026-11-22 |
| **Effort** | Stage 0: S · Stage 1: M · Stage 2: M · Stage 3: M |
| **Depends on** | Keycloak client `papaia-work` (W1 WORK-P01); for stage 3 the platform services catalogue `papaia.platform-services/1` (W1 WORK-P07) |
| **Related** | W1 §7 (conversation engine), §11 (identity), §12 (catalogue), §15 (parity: "MCP tools of the six servers", "MCP OAuth") |

> Concept. Facts about other repositories are given with their paths. Where this concept needs a
> change elsewhere, §14 lists it as a proposal; nothing in another repository has been changed.

## Contents

1. [Summary](#1-summary)
2. [Requirements](#2-requirements)
3. [Current behaviour](#3-current-behaviour)
4. [Goals and non-goals](#4-goals-and-non-goals)
5. [Decisions](#5-decisions)
6. [Overview](#6-overview)
7. [Server directory](#7-server-directory)
8. [Approval](#8-approval)
9. [Connections as the person](#9-connections-as-the-person)
10. [Choosing servers in a conversation](#10-choosing-servers-in-a-conversation)
11. [External servers and OAuth](#11-external-servers-and-oauth)
12. [Security](#12-security)
13. [Data model, API and configuration](#13-data-model-api-and-configuration)
14. [Upstream proposals (not filed)](#14-upstream-proposals-not-filed)
15. [Rollout](#15-rollout)
16. [Acceptance criteria](#16-acceptance-criteria)
17. [Risks](#17-risks)
18. [Alternatives considered](#18-alternatives-considered)
19. [Open questions](#19-open-questions)
20. [References](#20-references)

## 1. Summary

papaia-work connects to MCP servers in three steps:
- An administrator approves a server once.
- From then on the server is active and connected for everyone who may use it, from the start of
  papaia-work and without a second sign-in.
- People choose per conversation which approved servers the model may use, as they do in
  LibreChat's composer today.

There are two kinds of server:

- **Servers of the installation**: the MCP servers of the core profiles and of add-ons (Qdrant,
  Qdrant Ingest, knowledge map, Paperless, MediaWiki, Firecrawl).
  - Those in the platform services catalogue are reached by token exchange (W1 D9): a token of
    the person for the server's audience alone, and the server enforces the person's rights.
  - A server an administrator adds on an internal host can still receive the person's own
    access token as LibreChat passes it on (`forward`).
- **External servers**, for example Atlassian's Rovo MCP server for Jira and Confluence.
  - An administrator adds and approves them centrally.
  - Each person signs in at the provider once (OAuth with PKCE) and agrees there.
  - papaia-work keeps the person's provider token encrypted on the server, uses it only while the
    person works, and never sends the person's papaia token outside the installation.

Four rules carry the design:

1. **Nothing connects without approval.** A new server, a new tool and a changed tool are not
   offered until an administrator has approved them (W1 D14).
2. **Every call runs as the person.** papaia-work has no identity of its own at any server: no
   shared service account and no shared provider token for work done in a person's name.
3. **The model sees only what the person chose.** Only the approved tools of the servers selected
   in the conversation are offered, with the approved descriptions.
4. **The person's papaia token never leaves the installation.** It is sent only to servers on
   internal hosts whose authorization server is the installation's own identity provider.

## 2. Requirements

| # | Requirement | Where |
|---|---|---|
| R1 | MCP servers of papaia add-ons can be used in papaia-work without a change to papaia-work. | §7 |
| R2 | They are used only after an administrator approved them. Once approved, they are active and connected from the start of papaia-work, with the person's token passed on as in LibreChat. | §8, §9 |
| R3 | People select servers in a conversation, similar to LibreChat. | §10 |
| R4 | External MCP servers, for example Atlassian, can be approved centrally and are then available in papaia-work. | §11 |
| R5 | For an external server the person authenticates at the provider, for Atlassian through OAuth. | §11.3 |
| R6 | The rules of W1 stay in force: no tokens in the browser, writes only after a confirmation card, tool fingerprints, data classes, foreign content labelled. | §12 |

## 3. Current behaviour

### 3.1 How LibreChat connects today

LibreChat (`ghcr.io/librechat-ai/librechat:v0.8.8`) reads its MCP servers from the rendered
`$PAPAIA_CONFIG_DIR/ai/librechat/librechat.yaml`. `papaia/tools/lib/render_core.py` merges the
following, in this order:
1. the base file `src/ai/librechat/librechat.yaml`;
2. the fragments of active core profiles (`PROFILE_FRAGMENTS`: `rag`, `voice`, `knowledge-map`);
3. the fragment of each active add-on at `<addon>/integration/ai/librechat/librechat.yaml`;
4. generated fragments;
5. the customer overlay `$PAPAIA_CONFIG_DIR/overlay/ai/librechat/librechat.yaml`.

Dictionaries merge recursively, and lists are appended without duplicates (`_deep_merge`).

| Server | Source | URL | Identity |
|---|---|---|---|
| FirecrawlMCP | base file | `http://mcp-firecrawl:3000/mcp` | none; headers `X-User-Email`, `X-User-Id`; `startup: true` |
| Qdrant, QdrantIngest | `src/ai/rag/integration/ai/librechat/librechat.yaml` | `http://qdrant-mcp:8000/mcp`, `http://qdrant-ingest:8300/mcp` | `Authorization: "Bearer {{LIBRECHAT_OPENID_ACCESS_TOKEN}}"`, `startup: false` |
| KnowledgeMap | `src/ai/knowledge-map/integration/ai/librechat/librechat.yaml` | `http://knowledge-map-mcp:8200/mcp` | same |
| Paperless | `papaia-addons/paperless/integration/ai/librechat/librechat.yaml` | `http://paperless-mcp:8000/mcp` | same |
| MediaWiki | `papaia-addons/mediawiki/integration/ai/librechat/librechat.yaml` | `https://host.docker.internal:8020/mcp` | `requiresOAuth: true`, `startup: false` |

What this means:

- **The placeholder is plain passthrough.** `{{LIBRECHAT_OPENID_ACCESS_TOKEN}}` sends the person's
  LibreChat access token unchanged; it needs `OPENID_REUSE_TOKENS=true`
  (`src/ai/librechat/.env.example`). LibreChat's own documentation recommends it only for servers
  that are trusted to receive the person's token.
- **`startup: false` is a workaround.** A start-up connection carries the unsubstituted placeholder.
  The server answers 401, LibreChat then tries an OAuth discovery the server does not speak, and
  loses 120 s per retry (comment in the `rag` fragment).
- **Address allowlist.** Each internal server needs an `mcpSettings.allowedDomains` entry.
- **No approval step.** An add-on's fragment is active with the next render. External servers are
  added only through the customer overlay, which the manager edits under *Einstellungen › Overlay*
  (`papaia-manager/src/app/core/config/overlay.py`; example: `papaia/docs/parallel-search-mcp.md`).
- **The knowledge map depends on this file.** It takes its inventory of MCP servers from the
  rendered `librechat.yaml` (`papaia/tools/lib/knowledge_map.py: librechat_servers`).

### 3.2 Identity at the servers

- **One token, many audiences.** The realm template
  (`src/infra/keycloak/realm-import/papaia-realm.json.template`) gives the client `librechat` three
  audience mappers: `mcp-qdrant`, `mcp-qdrant-ingest` and `mcp-knowledge-map`.
- **Add-on audiences are a manual step.** Add-ons add their audience to the LibreChat token through
  `integration.keycloak.client_mappers.librechat` in `papaia-app.yaml`; Paperless does this with
  `librechat-audience-mapper.json`. `papaia-ctl addon install` prints this as a manual step of its
  Keycloak checklist.
- **No exchange yet.** No client in the template has token exchange enabled. There is no client
  `papaia-work` and no role `work-user` yet.
- **Tokens are short-lived.** The access token lives 300 s.

| Server | Checks | `azp` | Protected Resource Metadata |
|---|---|---|---|
| `qdrant-mcp-rbac` | signature, `iss`, `aud` = `mcp-qdrant`, `exp`; roles from `realm_access` and `resource_access` | not checked | no |
| `paperless-mcp-rbac` | the same with `mcp-paperless`; acts as the person in Paperless (`X-Papaia-Remote-User`) | not checked | no |
| `qdrant-ingest` | the same with `mcp-qdrant-ingest`; 403 without `qdrant-ingest-operator` | not checked | no |
| `papaia-knowledge-map` | the same with a set of audiences; rejects tokens that are not bearer tokens | optional allowlist `OIDC_ALLOWED_AZP` (empty: any client) | no |
| MediaWiki add-on (`professionalwiki/mediawiki-mcp-server:0.20.0`) | its own OAuth authorization server for MCP clients, backed by the wiki's OAuth consumer; people sign in to the wiki through Keycloak and agree once | — | yes, through its proxy (`image/mcp-proxy.conf`) |

**What follows from the table:**
- Every server built on Keycloak accepts a token of any client that carries its audience and
  issuer. A token of the client `papaia-work` with the same audiences therefore works with these
  servers unchanged.
- None of them publishes Protected Resource Metadata (RFC 9728) yet. Their 401 answers carry
  `WWW-Authenticate: Bearer realm="mcp", error="invalid_token"` without `resource_metadata`.

**Token exchange in the suite.** Studio's gateway client
(`papaia-studio/deploy/papaia-addon/integration/infra/keycloak/papaia-studio-gateway.json`) and
Flow's client `flow` (`papaia-flow` `idp_setup.py`) already use Keycloak's standard token exchange.
Flow ADR 0012 records what was found with Keycloak:
- every target must exist as a client;
- narrowing the audience needs the client policy executor `downscope-assertion-grant-enforcer`;
- an exchanged token gets the full 300 s, whatever the subject token's expiry.

### 3.3 What does not exist yet

- **The platform services catalogue.** At the time of writing, `papaia.platform-services/1` was
  not rendered by the core: there was no `platform/services.json` on `releases/1.9.0`, `main` or
  `releases/1.10.0`. The core now renders it (Fidonis/papaia#435, §15.1).
  - The schema and the contract live in Studio (`docs/contracts/platform-services.v1.schema.json`,
    `docs/contracts/platform-services.md`).
  - The rendering is a draft proposal that needs add-on API generation 7 (Studio
    `docs/upstream/core-p01-exposes-and-services-catalogue.md`), as are the `exposes:` entries of
    the add-ons (`docs/upstream/addons-p01-exposes-entries.md`).
  - Only papaia Flow declares `exposes:` today.
- **An MCP client in papaia-work.** work-bff has none: `engine/llm.py` sends no `tools`, and
  `engine/prompts.py` tells the model it has no tools.
- **The connection registry** is proposed only: Flow ADR 0108 and Studio's draft
  `docs/upstream/connections-p01-studio-as-consumer.md`. Studio connects only catalogue entries with
  `auth: oidc_bearer` and token exchange; it shows `own_oauth` entries but never connects them
  (`packages/core/src/papaia_studio_core/platform_services.py`).

### 3.4 External facts this concept relies on

**MCP specification, revision 2026-07-28** (current at the time of writing):
- Streamable HTTP has no session and no `initialize` handshake; `server/discover` is mandatory, and
  HTTP with SSE is deprecated.
- An MCP server is an OAuth 2.1 resource server and must publish Protected Resource Metadata.
- Clients register in this order: a pre-registered client, a Client ID Metadata Document (CIMD),
  then Dynamic Client Registration (DCR), which is now deprecated. Stored client credentials are
  keyed by issuer.
- Clients must use PKCE with S256, send `resource` with the server's URI in the authorization and
  the token request, and check a returned `iss` (RFC 9207).
- From the security best practices: "MCP servers MUST NOT accept any tokens that were not
  explicitly issued for the MCP server."

**LibreChat** (documentation of v0.8.9, a pre-release):
- **Choosing servers.** In a plain conversation, people open the composer's "+" menu, choose "MCP
  Servers" and switch servers on for the conversation; active servers show as chips. Choosing a server that
  is not connected starts the connection, including an OAuth sign-in.
- **Connections** are kept per person and closed after 15 minutes without use.
- **OAuth tokens** are stored per person, encrypted.
- **Server options** include `chatMenu`, `serverInstructions` and `oauthPrompt` (`on_start` or
  `on_use`).

**Atlassian Rovo MCP server:**
- **Endpoints.** The current endpoint is `https://mcp.atlassian.com/v2/mcp`. From 2027-03-01, v1
  connections switch to the v2 tools automatically, but v2 is a separate OAuth resource, so v1
  credentials do not carry over.
- **Sign-in.** Its authorization server supports CIMD and DCR, with S256 only.
- **Who may connect.** An Atlassian organisation administrator keeps a domain allowlist (Atlassian
  Administration › Connectors › Atlassian MCP server › Domains). The client's origin must match an
  entry there.
- **No own OAuth app.** An organisation's own OAuth 2.0 (3LO) app is not supported; the feature
  request ROVO-870 is open.
- **API tokens.** An organisation administrator can allow them as an alternative; with them some
  tools are missing.
- **Service accounts** can use client credentials since 2026-11-12.
- **Rights.** Access follows the person's own Atlassian permissions, and consent is given per site.

**Keycloak 26.8:**
- **Token exchange.** Standard token exchange (RFC 8693) is supported since 26.2. Its `audience`
  parameter only narrows the audiences the client may already obtain, and `resource` is not
  supported.
- **Resource indicators.** RFC 8707 is experimental (`--features=resource-indicators`).

## 4. Goals and non-goals

**Goals**

- **G1** Add-ons bring their MCP servers to papaia-work the same way they bring them to LibreChat
  today, with no change to papaia-work's code.
- **G2** One approval per server and tool. After it, people use the server without setup, as in
  LibreChat.
- **G3** People decide per conversation which servers the model may use.
- **G4** External servers with OAuth, API keys or no authentication can be approved in the same
  catalogue, and each person signs in at the provider only once.
- **G5** A path from LibreChat's token passthrough to one token per server (W1 D9) that does not
  block the first stage.

**Non-goals**

- **N1** No servers started as processes by papaia-work (stdio). Servers run as containers or
  external services.
- **N2** No servers added by people themselves. LibreChat allows this; in papaia-work every server
  goes through an administrator.
- **N3** No shared identity for work done in a person's name. A provider's service account or a
  shared key is allowed only for servers that hold no personal data (§11.6).
- **N4** No view modules and MCP Apps here; they stay in W1 §9.
- **N5** No background work with a person's tokens. Scheduled or unattended work belongs to Flow
  and papaia-assist.

## 5. Decisions

The numbering continues W1.

| # | Decision | Reason |
|---|---|---|
| D16 | papaia-work keeps one **server directory**. It is fed by the platform services catalogue, which the core renders from the `exposes` declarations of its modules and add-ons, and by servers an administrator adds. Each server keeps its origin. papaia-work never reads LibreChat's configuration. | Add-ons need no papaia-work release (R1). papaia-work is independent of LibreChat, whose configuration stays as it is (decided 2026-11-22; first drafted with the rendered `librechat.yaml` as a bridge). |
| D17 | **Nothing connects before approval.** A server from any source appears as "neu". An administrator approves who may use it, whether it is on by default, its identity mode, its maximum data class and each tool (fingerprint, reads or writes). | R2 and W1 D14. Today an add-on fragment is live with the next render, without anyone deciding. |
| D18 | Each server has one **identity mode**: `forward`, `exchange`, `oauth`, `key` or `none` (§9.1). `forward` and `exchange` are allowed only for internal hosts whose authorization server is the installation's issuer. | The person's papaia token never leaves the installation or reaches a server that expects another issuer's tokens (§12, T14). |
| D19 | **`forward` is the starting mode** for the servers of the installation. It passes on the person's papaia-work access token, as LibreChat does. `exchange` (RFC 8693, one audience, W1 D9) is the target and is switched on per server once the realm offers it. This amends D9 for the transition. **Superseded for catalogue entries:** every entry of the platform services catalogue carries an `audience` and is reached by `exchange` with it (§7.1); `forward` stays for servers an administrator adds. | It works with every server today: they check issuer and audience, not the client. It keeps the rights path people know from LibreChat, which R2 asks for, and needs no change in the servers before anything works. |
| D20 | **"Active and connected" has three levels.** The installation level runs at the start of papaia-work: the directory is reconciled and each approved server is probed. The person level runs at sign-in: a warm-up in the background lists the tools as the person. The conversation level is the person's selection. Nothing calls a server with a person's token before that person signs in. | R2 without LibreChat's `startup: false` workaround: no connection is attempted without a token, so no OAuth fallback is triggered. Under MCP 2026-07-28 there is no session to keep open; "connected" means a valid token, a known tool list and a working last call. |
| D21 | **Servers are chosen per conversation** in the composer, as in LibreChat: a "Werkzeuge" menu with a switch per server and chips above the input. New conversations start with the administrator's defaults, overridden by the person's own defaults; presets bring their own selection. Unless the person switches it off, the workplace adds the servers each question needs (§10.10). | R3. Fewer tools in the request give better answers and lower cost. People can see what the model may use. |
| D22 | **External servers** are added and approved by an administrator. papaia-work is one OAuth client per installation and authorization server. It registers in the order of the specification: pre-registered, CIMD, then DCR as the fallback. It uses PKCE S256, `resource` and the `iss` check. Each person agrees once at the provider. | R4, R5 and MCP 2026-07-28. Atlassian supports CIMD and DCR; GitHub and Microsoft need a pre-registered client. |
| D23 | A person's **provider tokens and personal keys** are stored in `work-db`, encrypted with a key of their own, until the connection registry can hold them. The seam is a `CredentialStore` protocol, as `MailService` is for mail accounts. | The same path as the mail accounts (W1 §6.2, D11). |
| D24 | **External servers have a maximum data class**, `internal` unless the administrator decides otherwise. They are offered only in conversations whose class does not exceed it. Their results are foreign content. Their write tools start switched off and are approved one by one. | Data leaves the installation (W1 §11.3). The provider's terms and the data-protection agreement decide what may go there, not the model. |
| D25 | **The approval pages are part of papaia-work**, visible only to `work-admin`, under *Verwaltung › Werkzeuge*. The manager links to them from the add-on page. This amends W1 §12. | Listing the tools runs as the approving administrator with papaia-work's session. The OAuth redirect and the test sign-in at an external provider need papaia-work's origin. The catalogue is papaia-work's own runtime state (W1 §12). |
| D26 | **Provider tokens are used only during the person's live papaia session**, for requests the person makes. | Disabling a person in Keycloak ends their sessions (back-channel logout), and with that every use of their provider tokens, even when the provider would still accept them. |
| D27 | **Server instructions** (the server's `instructions`, LibreChat's `serverInstructions`) are used for servers of the installation and ignored for external servers, unless the administrator decides otherwise. They are part of the fingerprint. | Instructions go into the system prompt. Text from outside the installation must not steer the model unseen. |

## 6. Overview

![Fig. 4 — Server directory, approval and the three ways to a server](assets/04-mcp-connections.svg)

| Part of work-bff | Responsibility |
|---|---|
| Server directory | reads the sources (§7), reconciles them, keeps the origin of each server |
| Catalogue | approvals of servers and tools, fingerprints, requests from people (§8) |
| Connection manager | per person: warm-up, tool lists, tokens per call, idle closing, health (§9) |
| Credential store | provider tokens and personal keys, encrypted (§11.4) |
| OAuth client | discovery, client registration, sign-in and refresh at external authorization servers (§11) |
| work-engine | offers the selected servers' approved tools to the model, runs the tool loop, confirmation cards, foreign content (W1 §7) |

![Fig. 5 — From an installed add-on to a tool call](assets/05-mcp-lifecycle.svg)

## 7. Server directory

### 7.1 Sources

| Source | Read from | Origin shown | Status |
|---|---|---|---|
| Platform services catalogue | `<PAPAIA_CONFIG_DIR>/platform/services.json` (`papaia.platform-services/1`), mounted read-only, entries with `kind: mcp` | `platform:<provider>/<id>@<version>` | rendered by the core (Fidonis/papaia#435) |
| Added by an administrator | *Verwaltung › Werkzeuge › Server hinzufügen* | `manual` | from stage 2 |

The core declares its own servers in an `exposes.yaml` per module (Firecrawl in every
installation, Qdrant and Qdrant Ingest with the profile `rag`, the knowledge map with its
profile); add-ons declare theirs under `exposes:` in `papaia-app.yaml` (add-on API 7). An add-on
without `exposes:` does not appear in papaia-work, whatever its LibreChat fragment says.

**Reading the catalogue.** work-bff reads the file only with papaia-kit's catalogue reader
(`papaia_kit.catalog.ServicesReader`, `contract/catalog-reader.md`), the same reader the frame
uses for the branding. The reader checks size, schema and every entry's `content_hash` and keeps
the last valid version while the file is invalid. Without any valid version since the start (an
invalid file, not a missing one) the directory stays as it is; a file missing since the start
means an installation without a catalogue.

**Mapping from the catalogue** (`platform-services.v1`, entries of `kind: mcp`):
- `address` is the server's URL, and `audience` its audience. Every entry is reached in mode
  `exchange` with that audience; an administrator cannot switch a catalogue entry to another
  mode or audience. A server with an authorization server of its own has no audience and so no
  catalogue entry: an administrator adds it by hand (mode `oauth`, §11.7);
- `title` and `description` are shown, German first, English as the fallback;
- `provider`, `id` and `version` give the origin `platform:<provider>/<id>@<version>`; the
  server follows its entry by `platform:<provider>/<id>`, or by its address when the provider or
  id changed;
- `operations` with `via: tools` are the proposal for the tool review: `read` and `check` as
  reading, `write`, `send` and `delete` as writing (§8.3). Their highest `data_class_max` is the
  proposed maximum data class; a writing operation is also held at its own (§10.2);
- `azp` lists the clients approved for the audience. With `azp` and without the workplace's
  client (`WORK_OIDC_CLIENT_ID`, `papaia-work`) the entry is "nicht für den Arbeitsplatz
  freigegeben": administrators see it with that note, nobody is offered it, and no token is
  exchanged for it. The papaia core writes `azp` from 1.15.0, from the approved pairings. An
  entry has none while no approved pairing names its audience, while the core refuses the
  pairings or a declaration, and with an older core; then the exchange is tried, and the
  identity provider decides (§9.3);
- `identity` without `person`: shown to administrators as "nimmt keine Personen an", offered to
  nobody;
- `state: stopped`: shown to administrators as "gestoppt", offered to nobody, no call; the
  approval stays;
- `content_hash`: an approval binds to the entry's hash, see §7.2.

### 7.2 Reconciliation

work-bff reconciles the directory at start-up, within a minute of a new catalogue version and
every five minutes:

| Change | Effect |
|---|---|
| new server | state "neu"; offered to nobody |
| URL or audience changed, or any other change of the entry | back to "neu prüfen"; offered to nobody until approved again |
| server disappeared (add-on removed, profile off) | state "entfernt"; it disappears from all menus; its approval is kept for 30 days so that a reinstall needs only a fingerprint check |
| module stopped (`state: stopped`) | "gestoppt" for administrators; offered to nobody; the approval stays and applies again once the module runs |
| server not reachable | state "nicht erreichbar"; shown in the menu with that note; probed again every minute |

**Changed entries.** The approval binds to the entry's RFC 8785 hash computed with the kit's
`content_hash`, leaving out the run state `state` and the approved callers `azp`. Every other
change of the entry (address, audience, `identity`, operations, widgets, title, version) sends
an approved or paused server back to "neu prüfen", as changed server instructions do. The
administrator approves it again; the tools keep their own approvals and fingerprints. The run
state is left out because the core renders a stopped module with a new `content_hash`, and
starting or stopping an add-on would otherwise send its approved servers back to review; `azp`
is left out because approving or withdrawing a pairing changes it and nothing of what the
administrator reviewed, and it applies at once (§7.1). A row from before the catalogue format
has no hash yet; for it only a changed address, mode or audience counts.

### 7.3 Networks

work-bff must reach the internal servers. Today add-ons attach their network to LibreChat's
container (`networks.attach: [nginx-proxy-manager, librechat]` in `paperless/papaia-app.yaml`). The
core profile `work` (W1 WORK-P02) adds `papaia-work` as a further target of `attach`, and add-ons
list it next to `librechat` (§14, WORK-P19). Until then, a compose override joins work-bff to the
add-on networks, as in the local test of the papaia-work container.

## 8. Approval

### 8.1 States

| State | Meaning | Offered to people |
|---|---|---|
| neu | found in the directory, never approved | no |
| freigegeben | approved; tools offered by their own approval | yes |
| pausiert | approved, switched off by an administrator (kill switch) | no; open conversations lose it with the next turn |
| neu prüfen | URL, transport, authentication, instructions or the catalogue entry changed | no |
| entfernt | gone from the directory | no |

Separately from the approval, every approved server has a **health state**: "erreichbar", "nicht
erreichbar" or "Fehler bei der Anmeldung". A server of the catalogue whose entry cannot be used
("nicht für den Arbeitsplatz freigegeben", "nimmt keine Personen an", "gestoppt", §7.1) is offered
to nobody, whatever its approval state.

### 8.2 What the administrator decides

| Field | Values | Default |
|---|---|---|
| Who | everyone with `work-user`; the listed realm roles; "auf Anfrage" (a person asks, an administrator allows it for that person) | everyone |
| On in new conversations | yes or no | no |
| Identity mode | `forward`, `exchange`, `oauth`, `key`, `none` (§9.1), restricted by D18; catalogue entries always `exchange` with their audience | servers added by hand: `none` on internal hosts, `oauth` outside |
| Maximum data class | Studio's classes, `public` to `professional_secret` | the highest `data_class_max` of the catalogue entry's operations; otherwise `internal` |
| Server instructions | use, ignore, replace with own text | internal: use; external: ignore (D27) |
| Title, description, icon | shown in menus | from the directory or the server |
| Scopes (OAuth only) | chosen from the server's metadata | read scopes plus `offline_access` |

### 8.3 Tools

- **"Werkzeuge abrufen".** The administrator lists the server's tools as themselves, with the
  identity mode they chose. A server that shows a person only the tools of their roles shows the
  administrator theirs; tools that appear later for other people are listed as "neu" and are not
  offered until approved.
- **One row per tool:** name, title, description, input and output schema, the server's
  annotations (`readOnlyHint`, `destructiveHint`), "liest" or "schreibt" as confirmed by the
  administrator, "an" or "aus".
- **The proposal.** For a server of the catalogue, "liest" or "schreibt" is proposed from the
  entry's operations (§7.1); for a server added by hand, from its `readOnlyHint`. Every tool
  still starts "aus" and is approved on its own. A tool the server reports but its catalogue
  entry does not declare is shown as "nicht im Katalog angegeben" and never offered, as the
  catalogue contract requires (highest data class, not writable).
- **Fingerprint.** It covers name, title, description, schemas, annotations and the server
  instructions (W1 §7.2). A tool whose fingerprint differs is not offered, and the catalogue shows
  "geändert, neu prüfen".
- **The model gets the approved text.** It receives the description and schema stored at approval,
  never text fetched later.
- **Writes.** Write tools always run after a confirmation card (W1 §7.4). Where a writing tool of
  the installation takes an `idempotency_key` (a text), the workplace sets it, one per action; the
  model does not get the argument and the card does not show it. The same call with the same
  arguments, proposed again in the conversation, is the same action until it has succeeded and
  keeps its key: a call whose answer was lost (timeout, stop, restart) is not run twice. After a
  success it gets a new key, and so it does once a new answer or an edited message has removed the
  lines of the earlier attempts. On external servers write tools start "aus" (D24).
- **One step for a reading server.** "Freigeben" offers two options next to it: "Alle lesenden
  Werkzeuge freigeben" (on by default for a catalogue entry, whose operations propose "liest";
  off for a server added by hand, where only the server's own `readOnlyHint` does) approves every
  new tool proposed as "liest" as it was last listed; "In neuen Gesprächen an" sets the default of
  §8.2. The proposal is the present one: a tool first listed as "liest" whose hint or catalogue
  operation says otherwise now is left alone. Changed, undeclared and writing tools still wait for
  their own approval. The tools approved this way leave an audit row `approve_mcp_tools` next to
  `approve_mcp_server`. A server whose tools are not known yet is
  listed first, as the administrator, with the same call as "Werkzeuge abrufen"
  (`POST …/approve` with `{"read_tools": true, "default_on": true}`).
- **Approved without tools.** When that listing fails (no sign-in at the provider yet, no
  pairing for the audience, server unreachable), the server is still approved, the answer names
  the failure (`discovery_error`) and the page says that no tools are known and the model sees
  none. The empty server instructions are pinned: the first listing that brings instructions
  sends the server back to "neu prüfen", and the next "Freigeben" lists and approves the tools.
  An approved server with tools but none approved shows the same kind of hint.
- **Missing pairing.** When the catalogue entry's `azp` leaves out the workplace's client
  (`not_approved`, §7.1), or the identity provider refuses the exchange on approval
  (`exchange_refused`, no `azp` in the entry), the page names what the operator runs on the
  host: `papaia-ctl pairing approve --client=<WORK_OIDC_CLIENT_ID> --audience=<audience>
  --effects=r`, with `x`, `w` or `d` added for checking, writing or deleting tools (see the
  README; where the installation requires four eyes, a second host account confirms a pairing that
  writes or deletes, and it takes effect with the next `papaia-ctl start`).

### 8.4 Pages

*Verwaltung › Werkzeuge* is reached from the person menu, for `work-admin` only:

- **Server list:** name, origin, identity mode, approval state, health, who, default, class,
  number of people connected (external servers only). Actions: "Prüfen und freigeben",
  "Pausieren", "Fortsetzen", "Alle Anmeldungen trennen" (external), "Entfernen" (servers added by
  an administrator).
- **Detail:** the fields of §8.2, the tool table of §8.3, the last refused calls (server, tool,
  reason, time; no arguments) and, for OAuth, the authorization server, the registration and a test
  sign-in.
- **Anfragen:** requests from people for "auf Anfrage" servers and tools, to allow or decline.

In the manager, the add-on page shows per MCP server "In papaia-work: freigegeben / nicht
freigegeben" and a link to the detail page (§14, WORK-P23).

### 8.5 Audit

Approvals, changes, pauses, removals, requests and their answers are logged with the administrator,
time, server, tool and the fingerprint before and after (W1 §11.5).

## 9. Connections as the person

### 9.1 Identity modes

| Mode | What the server receives | For | Condition |
|---|---|---|---|
| `forward` | the person's access token of the client `papaia-work`, as LibreChat sends its own | servers an administrator adds on an internal host and that check issuer and audience only | internal host; the server's audience is mapped into the `papaia-work` token; if the server publishes Protected Resource Metadata, it names the installation's issuer |
| `exchange` | a token exchanged per server: exactly one audience, at most 300 s, `azp` = `papaia-work` | every entry of the platform services catalogue (Qdrant, Qdrant Ingest, knowledge map, Paperless), with the entry's `audience` (W1 D9) | internal host, as for `forward`; token exchange enabled for `papaia-work` and an audience scope per server (§14, WORK-P18); an entry with `azp` lists `papaia-work` |
| `oauth` | the person's token from the server's own authorization server | external servers (Atlassian, GitHub); internal servers with their own OAuth (MediaWiki add-on) | a registration with that authorization server (§11.2); the person has agreed once |
| `key` | a static key in a header: the administrator's (shared) or the person's own | providers with API keys (a search provider; Atlassian with API tokens) | shared keys only for servers without personal data (N3, §11.6) |
| `none` | nothing, or identity headers (subject, address) for servers that use them for attribution | Firecrawl | internal host only |

### 9.2 `forward`

Only servers an administrator adds use `forward`; the entries of the catalogue use `exchange`
(§9.3).

- **The token.** It is the access token of the person's papaia-work session. `SessionKeeper`
  refreshes it 30 seconds before it expires (`auth/keeper.py`), so a call never carries an expired
  token. It goes in the `Authorization` header as a bearer token.
- **Audiences.** They come from audience mappers on the client `papaia-work`: the same mappers the
  client `librechat` has for the core servers, and the same JSON files the add-ons ship for
  LibreChat (§14, WORK-P18 and WORK-P19). papaia-work does not need to know the audience: it sends
  the token, and the server checks its own audience.
- **A refused call.** On 401, work-bff refreshes the session once and repeats a reading call once.
  A writing call is never repeated by itself; the person sees the error and decides.
- **The weakness.** The token carries every mapped audience, as LibreChat's does today (W1 §2.1,
  T8). §12 (T15) lists what limits it until `exchange` replaces it.

### 9.3 `exchange`

- **The request.** work-bff exchanges the person's access token at Keycloak through papaia-kit's
  token exchange (RFC 8693,
  `grant_type=urn:ietf:params:oauth:grant-type:token-exchange`) with `audience=<server audience>`
  and `scope=aud-<server audience>`. The result has one audience and the person as subject. The
  client authenticates with its client secret until `private_key_jwt` is available.
- **Caching.** Exchanged tokens are cached per person and audience, bound to the session's access
  token and never beyond their own lifetime (the earlier of `exp` and `expires_in`). A session
  token that is refreshed is a new subject token and gets a new exchange, and the person's tokens
  are dropped whenever one of their sessions ends.
- **Prerequisites** (§14, WORK-P18):
  - `standard.token.exchange.enabled` on `papaia-work`;
  - every server audience as a client in the realm, which is the case today;
  - one optional client scope `aud-<audience>` per audience;
  - the executor `downscope-assertion-grant-enforcer`, so that a token carries only the requested
    audience.
- **Which servers.** Every entry of the platform services catalogue, always with the entry's
  `audience`; an administrator cannot change mode or audience of such a server. A server added by
  hand can be switched to `exchange` with an audience the administrator enters, and back to
  `forward`; each change is logged.
- **Approved pairings.** An entry whose `azp` does not list `papaia-work` gets no exchange at all
  (§7.1). Without `azp`, the identity provider decides; its refusal answers `PK-IDENTITY-001`
  when the person's identity is no longer active and `PK-AUTH-001` when the session's token ran
  out. A refusal of the exchange itself means that the client `papaia-work` has no exchange
  right for the audience: in the papaia stack the pairing of `papaia-work` with the audience is
  missing or not yet confirmed. That is a setup step, not a failure of the server, so it answers
  `WORK-MCP-003` ("Diese Anbindung ist nicht vollständig eingerichtet."), and the person sees the
  server as "nicht verfügbar". A rejected client secret and an identity provider that fails or
  cannot be reached answer `WORK-AUTH-101`.
- **Roles in the exchanged token.** The exchanged token carries only the roles of the token scope
  of `papaia-work`: in the papaia stack `work-user`, `work-admin`, the roles that installed
  modules show their pages to (`visible_for_roles`) and `papaia-confirm`. Other roles of the
  person, such as a role an administrator created in the realm by hand, do not reach the server.
  A server that grants access by role therefore gives the person, through the workplace, only
  what it grants to one of these roles: for the Qdrant add-ons an ACL grant for `work-user` or
  `work-admin`; a grant for `qdrant-admin` or another role takes no effect here.
  The roles of the person's session come from the same scope: a role that only the
  `visible_for_roles` of a widget names never reaches the workplace, and that widget reaches
  nobody (§10.6).

### 9.4 Start-up and warm-up

1. **Start of work-bff.** It reconciles the directory (§7.2) and loads the approved servers.
2. **Probe.** For each approved server, work-bff sends a request without a token:
   - 401 means "erreichbar"; a `resource_metadata` in the answer is read and checked (D18);
   - 200 means "erreichbar" for servers in mode `none`;
   - anything else means "nicht erreichbar", probed again every minute.
   No person's token is used, so a server that expects one does not start an OAuth discovery.
3. **Sign-in of a person.** In the background, work-bff starts a warm-up for every approved server
   the person may use:
   - it lists the tools as the person (with `forward`, `exchange`, `key` or `none`, or with a stored
     OAuth token);
   - it keeps the tools whose fingerprint matches the approval;
   - it records the person's state per server.
4. **Use.** A turn uses the cached tool list. The list is fetched again when the session's roles
   change (`SessionKeeper` updates them on refresh), when the approval changes, and after 15
   minutes without use, as LibreChat does.
5. **Sign-out.** The person's cache and exchanged tokens are dropped; stored provider tokens stay
   until the person disconnects them (§10.5).

What the person sees per server in the menu:

| State | Shown as |
|---|---|
| ready | "verbunden" |
| OAuth server without a stored token, or one whose refresh failed | "Anmeldung nötig" with "Verbinden" |
| server not reachable | "nicht erreichbar", switch disabled |
| conversation class above the server's maximum class | "nicht angeboten: nur bis „Intern“ freigegeben", switch cannot be turned on |
| server "auf Anfrage", not yet allowed for the person | "Zugang anfragen" |

### 9.5 Protocol and library

- **Transport.** Streamable HTTP only. The client speaks MCP 2026-07-28 and falls back to
  2025-11-25 (with `initialize` and `Mcp-Session-Id`) for servers that do not answer
  `server/discover`. The servers of the suite run FastMCP and are expected to need the fallback
  until they move to the new revision. HTTP with SSE is not supported: it is deprecated, and
  Atlassian has removed its SSE endpoint.
- **Library.** The official MCP Python SDK (MIT, passes the license check of the repository),
  if its release covers both revisions; otherwise a small client of its own on `httpx`. Stage 0
  decides.
- **Limits.** As in W1 §7.5: 8 tool calls per step, 256 kB per result, 20 s per call, no
  redirects followed. In addition: 10 s for the probe and for listing tools.

## 10. Choosing servers in a conversation

### 10.1 In the composer

```
 Gespräch · Angebot Müller GmbH
 ┌──────────────────────────────────────────────────────────────────────┐
 │ Fragen Sie papaia …                                                  │
 │                                                                      │
 │ [Dokumente (Paperless) ×] [Jira und Confluence ×]                    │
 │ [+ Datei]  [Werkzeuge ▾ 2]                       Modell ▾   [Senden] │
 └──────────────────────────────────────────────────────────────────────┘

 Werkzeuge ▾
 ┌──────────────────────────────────────────────────────┐
 │ Wissenslandkarte                    verbunden    [ ] │
 │ Vektorsuche (Qdrant)                verbunden    [ ] │
 │ Dokumente (Paperless)               verbunden    [x] │
 │ Jira und Confluence · extern        verbunden    [x] │
 │ GitHub · extern                     Anmeldung nötig  │
 │                                     [Verbinden]      │
 │ Wiki (MediaWiki)                    nicht erreichbar │
 │ ──────────────────────────────────────────────────── │
 │ Werkzeuge einzeln wählen …                           │
 │ Als Standard für neue Gespräche speichern            │
 └──────────────────────────────────────────────────────┘
```

- **The menu.** "Werkzeuge" opens a menu with the approved servers the person may use. Each row
  shows the icon, the title, "extern" for external servers, the state of §9.4 and a switch. The
  counter on the button shows how many servers are on.
- **Chips.** Active servers show as chips above the input and can be removed there, as in
  LibreChat.
- **Single tools.** "Werkzeuge einzeln wählen …" lists the tools of the active servers with a switch
  each, for people who want to narrow further. Most people never open it.
- **Starting a connection.** Switching on a server that needs a sign-in starts it (§11.3); the
  switch turns on when the sign-in succeeds.
- **Models without tools.** For a model that does not support tools, the menu is disabled with a
  note. LiteLLM's model information carries `supports_function_calling`, which `engine/llm.py`
  reads from `/v1/model/info` where the key may; the key of the papaia stack may not.

### 10.2 Rules

- **Starting selection.** A new conversation starts with the servers the administrator marked "on
  in new conversations", changed by the person's own defaults (*Konten und Anmeldungen ›
  Werkzeuge und Anmeldungen*, or papaia Me's group *Gespräche*), or with the selection of the preset it starts
  from (W1 §7.6).
- **Automatic choice.** On top of the selection, a new conversation chooses the servers each
  question needs (§10.10).
- **Storage.** The selection is stored per conversation and applies to every following turn. A
  regenerated answer uses the selection at that moment.
- **Too many tools.** Above 40 active tools (configurable), the menu warns that answers may get
  worse. Above the hard limit `WORK_MCP_MAX_TOOLS` (default 80), no further server can be switched
  on.
- **Pausing.** A server that is paused or removed leaves the selection with the next turn. A chip
  with a note says so.
- **Data class.** A server below the conversation's class (typed text, files, mail, tool results)
  is not offered, also within a step once a result raises the class. It stays switched on: its
  chip is marked and a note names the server, the conversation's class and the server's maximum.
  A write that waits for confirmation on such a server is not run.
- **Writing operations.** A writing tool of the platform catalogue takes content only up to the
  `data_class_max` of its operation, as the provider declares or the operator lowered it, also on
  a server approved for more. Writing is what the catalogue or the administrator says it is. Above
  that class the tool is not offered, a waiting write is not run, and the server's other tools
  stay; keeping a file follows the same rule. Reading tools follow the server's class. A note at
  the chips names the tools left out, and the single tools mark them. While the class of an
  operation is not known, its tool takes `internal` at most.
- **Where the menu is.** Wherever the person talks to the partner (decided 2026-11-22):
  - in the composer of the start page, before the conversation exists; the selection starts with
    the defaults, and is sent along when the conversation is created if the person changed it;
  - on the chat page;
  - in the conversation beside an analysis or the mailbox. These conversations start without
    servers; the person switches them on.

### 10.3 What the model receives

- **Names.** Tools are named `<server>__<tool>`: `server` is a short name from the directory,
  letters, digits, `-` and `_`, at most 64 characters, shortened with a hash if needed.
- **Text.** Descriptions and schemas are the approved ones (§8.3).
- **Instructions.** Server instructions follow D27 and are added to the system prompt only while
  the server is on in the conversation.
- **Results.** They are foreign content with source and data class (W1 §7.3). One collapsible line
  per call in the conversation shows the server, the tool and the data class (W1 §10.1).
- **Route class.** Each tool call of a conversation to a server of the platform services
  catalogue carries `X-Papaia-Route-Class`: the class of the route of the model that receives the
  result, from the `models` block of the catalogue, but never above the server's maximum class
  (§8.2). A server that keeps data of several classes, such as the Qdrant search server, serves
  nothing above it. The value is looked up for every call and never taken from the browser, the
  model or the arguments.
  - A server keeps the maximum data class it was approved with, also when the catalogue names a
    higher one later. An administrator raises it (§8.2) before a call names more, for example
    `personal` so that the search server serves a person's own documents.
  - A result without `papaia/data_class` still counts as the server's maximum class, also when
    the call named a lower one: a server may ignore the header. The search server
    (qdrant-mcp-rbac 0.7.0) names no class, so the model can go on with its results only on a
    route cleared for the server's maximum class.
  - No header is sent when the catalogue does not name the model's route, with a listing of the
    tools, and to servers an administrator added. The server then applies its own default,
    `internal` for the search server. A widget of the start page, whose answer no model receives,
    names the class of its operation instead (§10.6).
  - A refusal (`class_exceeded`) shows as `PK-CLASS-001` at the tool line: "Das gewählte Modell
    oder diese Anbindung ist für diese Daten nicht freigegeben." It returned no content, so it
    raises no class.
  - The class of a route counts the fallbacks the core's gateway configuration names. Fallbacks
    set in LiteLLM's Admin UI are not in it: the workplace cannot see them.
- **Later turns.** The earlier calls go to the model again with their results, marked as in the
  turn that made them, within a budget of their own (`WORK_CONTEXT_RESULT_CHARS`); the oldest
  results are left out first and the model is told
  ([development.md](development.md#a-conversation-turn)).

### 10.4 Sign-in from the conversation

When a selected OAuth server has no valid token, or a call fails because the provider no longer
accepts the token, the conversation shows a card. Its text reads "Für *Jira und Confluence* ist
eine Anmeldung bei Atlassian nötig. Ihre Anfrage wurde nicht ausgeführt.", with the buttons
"Verbinden" and "Ohne diesen Server fortfahren".
- The card comes from the event `connection.required` (§13.3).
- After the sign-in, "Erneut senden" repeats the person's last message. Nothing is repeated
  automatically, except where the card asks for a server chosen automatically (§10.10): no call
  has run there, so the answer is generated again.

### 10.5 Personal settings

*Konten und Anmeldungen › Werkzeuge und Anmeldungen* (the defaults also in papaia Me's group
*Gespräche*):

- **Standard in neuen Gesprächen:** per server, "wie vorgegeben", "an" or "aus", and whether
  new conversations choose servers automatically (§10.10).
- **Anmeldungen:** each external server the person connected, with the account or site, "verbunden
  seit", "zuletzt genutzt" and "Trennen". Disconnecting revokes the token at the provider where it
  offers revocation, and deletes it.
- **Persönliche Schlüssel:** for servers in mode `key` with a personal key, enter, replace and
  delete the key. It is never shown again after saving.

### 10.6 Widgets of the start page

An entry of `kind: mcp` may declare start page widgets (`exposes[].widgets[]`, papaia-kit
`contract/exposes.md` and ADR 0001 of the kit): one reading operation with a fixed input, shown
as a count or as a list. work-bff shows what the catalogue holds; a core that does not copy
`widgets` into `platform/services.json` yields no widget. Entries of `kind: rest` are left out:
they have no approval in the workplace.

**Who has a widget.** A widget is not a tool call of a conversation and asks for no
confirmation. So that it never does more than the approval allows, `widgets.py` lists and reads
it only while all of the following holds, checked on every request, also before a kept answer is
given:

- the person has one of the widget's `visible_for_roles`; administrators are no exception;
- the server is approved, offered to people and one the person may use (access, grants);
- the entry of the catalogue as it is now is neither stopped, without the identity `person` nor
  without the workplace in `azp`;
- the approval still matches the entry (§7.2), so a new or changed widget waits until the server
  is approved again;
- the operation is one the entry lists with `via: tools` and effect `read`, and its tool is
  approved, enabled, marked as reading and as it was approved. A `check` or a writing operation
  never runs as a widget.

**The call.** As the person, with the declared input, like any tool call (§9): for a catalogue
entry with a token exchanged for its audience. Listing the widgets and loading the start page
call no module; each widget then reads on its own, within 10 s (the deadline of a tool
listing). At most 16 widget reads run against one server at a time, the wait for one counting
against the 10 s, so a slow server delays its own widgets and leaves the connections to the
other servers free. A read writes no audit row.

**The data class.** The answer goes to the person on the start page and to no model. The call
therefore names what its operation declares (`data_class_max` of the entry) in
`X-Papaia-Route-Class`, never above the server's maximum class (§8.2), also when an administrator
lowers that while the read waits. A server that keeps data of several classes serves nothing
above it: the search server counts a person's own documents, which are `personal`, for an
operation of that class. A server approved with a lower maximum class keeps it, and its widget
shows the error state until an administrator raises the class. A result the server itself names
above the class of the call (`_meta` `papaia/data_class`) is not shown; a value off the scale
counts as the highest class.

**The answer** is the module's and therefore foreign content: the structured content of the
result, or its single text read as JSON.

| `content_type` | Answer |
|---|---|
| `count` | `{"count": 12}`, a whole number from 0 on |
| `list` | `{"items": [{"title", "key"?, "time"?}]}`: at most 10 entries are shown, `title` plain text of at most 200 characters, `key` `[A-Za-z0-9-]{1,64}`, `time` RFC 3339 |

Anything else, an error result, an answer the workplace cannot read, one larger than
`WORK_MCP_MAX_RESULT_BYTES` (256 KiB) and a timeout show "Gerade nicht erreichbar"; the raw
result is never shown. A widget that counts what a long listing returns therefore needs an
operation whose answer stays small. Control, direction and invisible characters are removed from
titles, and the front end writes them as text, never as HTML or Markdown. work-bff keeps an answer per person for `refresh`
seconds (60 to 86400), a failure for 30 s, in memory only and until one of the person's sessions
ends; it is never stored or logged. An open start page reads the person's list of widgets every
minute, so the widget of a server that is paused or blocked stops showing its data within that
time, however long its `refresh` is.

**Links** come only from `link_target`: the targets of a user interface in the catalogue, built
like the return path of the kit's frame. An item's `key` fills the one placeholder of
`item_target`. A stopped or hidden interface, an unknown target and a key of another shape give
no link; an address in the answer is never used.

**On the start page** the default layout holds the person's widgets below the built-in ones; a
start page the person has arranged is not changed, and "Widget hinzufügen" offers them. A saved
widget keeps only the entry and the widget id; while the person may not have it, it says "Nicht
mehr verfügbar".

### 10.7 Web search

The web search of the core is a catalogue server like any other (`websearch.web`, identity mode
`exchange`, data class up to `internal`); `WORK_WEB_SEARCH_SERVER` names its entry. What differs:

- **Tools.** Of this server the model gets `web_search` alone. A search returns titles, addresses
  and short texts; no tool fetches a page, because an address a model chose can carry data out.
- **New conversations.** The server is found with "on in new conversations" set, so it is on once
  an administrator approves it. `WORK_WEB_SEARCH_DEFAULT=off` (the core: security profile
  `kritis`, or the operator's setting) beats the administrator's and the person's default; a
  person can still switch the search on in a conversation.
- **Data class.** The search terms come from the conversation and leave the installation, so the
  class rule of §10.2 applies to them: a conversation above the server's class is not offered the
  search, and the composer says why. The workplace cannot tell how confidential typed text is;
  typed text counts as `WORK_TEXT_DATA_CLASS`, and the help of the workplace tells people so. The
  maximum class of the search cannot be set above what its catalogue entry declares for
  `web_search` (`internal`, or lower where the operator lowered it), because the terms go to
  external search engines.
- **Model.** While the search is offered, the instructions say to search only when a question
  needs it, to keep confidential and personal details out of the terms, and to link each
  statement to the address of the result it rests on.
- **Sources.** work-bff reads them from the stored result of each search, never from the model's
  text: `http(s)` addresses without credentials, each once. The answer lists below the text,
  with title and address, those its text links to, and each such link carries the number. The other
  hits follow under a heading of their own, without a number: a search returns the nearest results
  also where none answers the question. The tool line shows the terms that were sent.
- **Foreign content.** Results reach the model framed as such (§10.3); a writing tool still waits
  for the person.
- **Export and erasure.** Terms and results are part of the stored tool calls: the person export
  holds them, deletion removes them, and the text export of a conversation lists the terms and,
  as "search results", every hit.

### 10.8 Knowledge search

The knowledge search of the core is a catalogue server like any other (`qdrant.collections`, served
by qdrant-mcp-rbac from 0.7.0 on); `WORK_KNOWLEDGE_SERVER` names its entry. Approval, selection and
data class follow the rules above. What differs is that its hits are listed as sources:

- **Which results.** Those of `search_collection_by_text`, `search_my_collections`,
  `search_collection_by_keyword`, `read_document` and `search_personal_documents`, and only of the
  server that follows this catalogue entry. A result of the same shape, a title or a tool name that
  reads alike makes no other server's result a knowledge source. A stored answer shows its document
  sources while the directory still holds the server (30 days after it left the catalogue).
- **What is listed.** As with the web search, as a source what the text cites, the other hits
  below it. Each document once: the file name (`file_name`), else its title, else the last
  part of its path; its collection, or "your personal documents"; the pages of all hits together
  (`page_start`, `page_end`), as in "handbuch.pdf, page 3-5". A link only where the payload carries
  a `web_url` that passes the rule of the web search (`http(s)`, no credentials); any other
  `web_url` is removed before the model sees the result. The index of each piece (`chunk_index`) is
  part of the source in the API, as the stable place where a document has no pages.
- **Numbers.** Pages of the web search and documents share one numbered list, in the order of the
  text's links. work-bff adds a
  reference `cite` (`#source-…`, computed from collection and document) to each hit, the model links
  a statement to it, and the front end shows the number of the source instead. A reference the
  search did not return gets no number and is never a link.
- **Foreign text.** Names, paths and collections come from the documents: control and direction
  characters are removed, they are cut at 200 characters and shown as text only.
- **Long results** keep whole hits; `left_out` tells the model how many are missing, and
  `next_offset` then points at the first one: its `chunk_index` for `read_document`, its point id
  for `search_collection_by_keyword`.
- **Export.** The text export lists the documents of all hits with their references, under
  "search results". The search terms are not listed there, as they stay in the installation.

A `resource_link` in the result of any server reaches the model as text with its name and URI. The
workplace neither opens it nor lists it as a source.

### 10.9 Calculation tools

Models compute unreliably, so the workplace has tools of its own for it (`work_bff/calc`): pure
functions over their arguments, without network, files, clock or evaluated code. They are an entry
of the server list ("Rechnen") and are offered, selected per conversation, saved as a person's
default and counted against the limits like the tools of a server. What differs:

- **On and off.** `WORK_CALCULATION_TOOLS=on` (default): new conversations start with them. A person
  switches them off per conversation or by default. `off`: they are offered nowhere. Conversations
  from before the upgrade keep their selection. There is nothing to approve, and the administration
  does not list them.
- **Confirmation.** They only read their arguments, so none asks for a confirmation.
- **Data class.** Nothing leaves work-bff, so a conversation of any class may use them. A result
  says nothing the conversation does not hold and does not change its class.
- **To be checked.** Each answer holds `result` and `input`, the arguments as they were understood;
  the opened tool line shows both. A refusal is `{"error": {"code", "message"}}` and shows as a
  failed call.

| Tool | What it does | Rules and limits |
|---|---|---|
| `calculate` | `+ - * / // % **`, brackets, `sqrt abs round floor ceil min max sum avg ln log10 exp sin cos tan`, `pi`, `e` | decimal with 60 digits; an inexact result is rounded half up to 28 digits and marked `exact: false`; `round` rounds half up; angles in radians, 28 places; 1000 characters, 40 levels, exponents up to 1000, values up to about 10^1000 |
| `date_calculate` | difference of two dates, adding and subtracting days, weeks, months, years and working days, weekday, ISO week | ISO dates; the end of a month is kept within the month; working days are Monday to Friday without the holidays given with the call, no holiday is known otherwise; the answer names the rules applied |
| `convert_unit` | length, mass, area, volume, temperature, time, speed, energy, power, pressure, data size | exact factors; symbols are case-sensitive, names German and English |
| `aggregate_table` | count, sum, avg, min, max, median over numbers or a column of rows, per group on request | 5000 rows, 200 groups; empty cells are left out and counted |

**Refused instead of guessed:**

- numbers that can be read in two ways, such as `1,234`, `1.234,56` or, with a decimal comma,
  `1.234`. Numbers have a decimal point; the argument `decimal_separator` sets a decimal comma,
  and arguments of a function are then separated by `;` only;
- a percentage that is added or subtracted (`100 + 19%`); `100 * 119%` is clear;
- units that share a name, such as gallon, ton, Pfund, hp or KB, with the choices.

### 10.9.1 Code execution and documents

The sandbox of the core is a catalogue server like any other (`sandbox.code`, identity mode
`exchange`); `WORK_SANDBOX_SERVER` names its entry. Its tools run code and make and compare
documents in an isolated session per conversation, without network unless the tool says so; the
limits of runtime, memory and network are settings of the core. What differs:

- **New conversations.** As with the web search, the server is found with "on in new
  conversations" set, so it is on once an administrator approves it. A person switches it off per
  conversation, and the automatic choice never adds it back to a conversation where it is off.
- **Session.** Each call names the conversation (`params._meta["papaia/session"]`), so the files of
  one conversation are never in the session of another. Before a call the workplace puts into the
  session what the conversation holds and the session lacks: the files the person sent, those of
  its project, and those earlier calls produced, under their names (equal names are numbered, a
  produced file replaces the upload of its name). Each goes with its data class; a file the sandbox
  refuses is named to the model and to the person.
- **Language.** Where the model names none, `compare_documents` gets the person's language, so
  that the report it writes is in it.
- **Results.** The files a call produced are fetched and stored with the tool line
  (`message_tool_files`), at most 20 of 20 MiB each, within the person's room for files
  (`WORK_FILES_PERSON_MAX_BYTES`). The person downloads them from the answer; raster pictures
  (PNG, JPEG, GIF, WebP, told by their content) are also shown. Nothing else of them is rendered:
  a download is an attachment with `application/octet-stream`, and both addresses carry
  `Content-Security-Policy: default-src 'none'; sandbox`.
- **Data class.** A call is held at the class of the conversation (§10.2), also the tool with
  network, whose operation takes content up to `internal` only. The sandbox classes a run without
  files as `internal` whatever its code carries over from the conversation, so the workplace never
  counts a result or a produced file as lower than the conversation.
- **What the person sees.** The tool line holds the code, and its output; the differences of two
  documents and the produced files stand below it.
- **Time.** A call may take 150 seconds.
- **One run at a time.** The calls of an answer run one after another. The sandbox takes a limited
  number of runs of a person at once, so a call can be refused while another chat of the person
  runs (`PK-RATE-001`). As with its other refusals by code, the tool line shows the code and the
  model is told what it can do.
- **Export and erasure.** The produced files are part of the person export (`tool_files`) and are
  deleted with the conversation, its messages and the person. The copies in a session of the
  sandbox expire there.

### 10.10 Automatic choice of servers

With "Automatisch wählen" on, each question gets the servers it needs beside those switched on in
the conversation, at most three (`work_bff/mcp/choice.py`). New conversations start with it unless
the person switched it off as their default. Conversations from before the upgrade, those beside
an analysis or a mailbox, and those started from a preset or with servers named in the request
start without it.

- **How.** Before the answer, a request of its own goes to the conversation's model, without tools.
  It names each candidate with its approved title, description and tool names, and the person's
  current question with up to two before it. The reply is a list of server ids; names that are no
  candidate are ignored. The request carries the data class of the answer in the same header, so
  the gateway applies the same route rules, and the same pseudonymous `user`. Like the other model
  requests of the workplace it leaves no audit row. After 15 seconds for the whole choice, on a
  refusal or on an unreadable reply, the answer comes with what is switched on.
- **Nothing foreign.** No answer, file, mail or tool result is part of the request, so no text in
  them can make the workplace pick a server. Descriptions are the ones an administrator approved.
- **Candidates.** Only servers the person could switch on: approved, offered to their roles,
  cleared for the class of the conversation, with approved tools that fit beside what stays on
  within `WORK_MCP_MAX_TOOLS`. Never a server an administrator excluded ("Darf automatisch gewählt
  werden"), or one the person set to "aus" as their default. The choice never switches the web
  search on: a search sends what is searched for out of the installation, so a conversation has it
  only where `WORK_WEB_SEARCH_DEFAULT`, the administrator's default for the server and the person
  switch it on. The calculation tools keep their own switch, and a server set to "an" is on anyway.
  Without a candidate, or with a model without tools, nothing is asked.
- **Saved defaults from before the upgrade.** "Als Standard für neue Gespräche speichern" used to
  store every server. A stored value from then that only repeats the administrator's default may
  never have been chosen: it stays stored, but neither keeps a server out of the choice nor counts
  as "an". It counts again once the administrator's default says something else. For the web
  search every stored value counts. A person who had meant such an "aus" sets it again under
  *Konten und Anmeldungen*.
- **For one answer.** A chosen server is not added to the conversation's selection. The answer
  names what was chosen, and the chips show it until the next one. A write waits for confirmation
  as always; the step after the decision keeps the servers of its answer.
- **Tool limit.** A selection the person made in the conversation comes first: a chosen server
  takes only the room it leaves. Where the defaults alone switch on more than the model gets, the
  calculation tools and the servers set to "an" come first, then the chosen ones.
- **The person's choice.** Switching a server on or off in a conversation ends the automatic choice
  there, with what was chosen last as part of the selection; the menu switches it on again. The
  calculation tools do not end it.
- **Sign-in.** A chosen server without the person's sign-in shows the card of §10.4, once per
  conversation. After the sign-in the answer is generated again, unless it proposed or ran a write.
- **Cost.** One more request to the model for each question of a conversation with candidates. Its
  size grows with the approved servers and their tool names, not with the conversation. Its tokens
  count as the answer's, also towards `WORK_TURN_TOKEN_BUDGET`; a request given up after the time
  limit reports none.
- **For the installation.** `WORK_TOOL_CHOICE=off` switches the choice off for everybody: nothing
  is asked, and no switch is shown. What people and conversations had set stays and applies again
  with `on` (default).

### 10.10.1 Bound to the knowledge map

> **Status: experimental.** The binding is off by default and recommended only for a pilot. Its
> benefit over the workplace's own rules has not been shown yet; it has been checked to work, not
> to give better answers or lower cost.

With `WORK_KNOWLEDGE_MAP_BINDING=true` the workplace asks the knowledge map which servers may be
offered for the person and the class of the conversation, and offers nothing else from outside.
The map does not control access to data: each server still checks the person's token itself, and
the target system still decides on the data. Off (default), nothing of this applies: the map is
not called, no client for it is built, and the choice is the one above.

**What it adds to the workplace's own rules.**

- The class limit of single tools, reading tools included: the workplace's class check works on
  the server's maximum class, the map names a limit for each tool, and the binding offers only
  the tools that fit the conversation's class.
- Servers that no knowledge source of the map describes stay out (`unverified`), as do servers
  added by hand, unless `WORK_KNOWLEDGE_MAP_ALLOW_UNVERIFIED` allows them.
- A second check of the person's roles: a server the map excludes as `no_access` is not offered,
  beside the workplace's own access rule.

**What it does not do.** It does not bind LibreChat, which has its own server list. It does not
decide on data access: that stays with the target system and the person's token. It is no
protection beyond the checks above.

**Before switching it on.**

- With the map down, or without a valid platform catalogue, no server from outside is offered
  (the map then sends no tool limits, and the class check is required by default). The workplace's
  own tools stay.
- Servers added by hand and servers no knowledge source describes disappear (see below).
- Reading tools without content-bearing input, for example the lists of tags and correspondents
  of Paperless, are withheld too when their own limit is below the conversation's class. A search
  that needs them can become worse.
- The choice needs more input tokens: in a synthetic scenario about 3400 instead of 800 per
  question, as the model reads the map's texts.

**Switching it off again.** Set `WORK_KNOWLEDGE_MAP_BINDING=false` (or remove it) and restart
work-bff; the map is then not called again and the behaviour is that of §10.10.

> **Cost of switching it on: the class check.** `WORK_KNOWLEDGE_MAP_REQUIRE_CLASS_CHECK` is on by
> default: a server for which the map lists no tools, or whose tools have no declared data-class
> limit, is not offered (reason `class_unchecked`). On an installation whose map has no catalogue
> limits, switching the binding on therefore offers **no tool server** until the limits are
> declared in the catalogue or the setting is switched off (`false`; the workplace's own class
> check then still applies).

> **Cost of switching it on: servers added by hand.** The map knows servers by their catalogue
> entry. A server an administrator added by hand has none, so with the binding on it is treated
> like one the map marks `unverified`: it is **not offered** (reason `not_in_map`) unless
> `WORK_KNOWLEDGE_MAP_ALLOW_UNVERIFIED=true` (and, with the class check on, still `class_unchecked`,
> since the map knows nothing of them). Before switching the binding on, check *Verwaltung ›
> Werkzeuge* for such servers.

> **Cost of switching it on: servers no knowledge source describes.** The map marks a server of the
> platform catalogue as `unverified` while none of its knowledge sources names it. Such a server is
> **not offered** (reason `unverified`) unless `WORK_KNOWLEDGE_MAP_ALLOW_UNVERIFIED=true`; declare
> the sources on the map first, the web search among them where it is used.

> **The map's own tool server.** The map does not list itself among its candidates, so the
> workplace does not offer the map's tools (`find_knowledge_source` and the others) while the
> binding is on, also where an administrator approved them.

- **Map release.** The binding needs a release of the map that has `POST /api/v1/candidates`. An
  older one answers 404, which counts as `map_unreachable`; the log line says so.
- **Request.** Once per turn, and only when something needs it (a candidate of the choice, or a
  server switched on), and again at a call when that answer is older than the cache lifetime,
  `POST {WORK_KNOWLEDGE_MAP_URL}/api/v1/candidates` (the map of the core:
  `http://knowledge-map-mcp:8200`, without `/mcp`) with the person's token
  exchanged for `WORK_KNOWLEDGE_MAP_AUDIENCE` (`mcp-knowledge-map`; the same exchange as for any
  server, the pairing has to exist) and the body `{"data_class": "<class of the conversation>"}`.
  No question text goes to the map. The address must be internal like those of `exchange`
  servers: the person's token goes nowhere else. The answer lists `candidates` (`server_id`,
  `text`, `tools`, `class_checked`, `unverified`, ...) and `excluded` servers with
  `class_too_high` or `no_access`. `server_id` is the catalogue id of the directory entry.
- **What is offered.** The intersection of the workplace's own list (approval, access, the
  server's own refusals, the class a server takes, the administrator's exclusion from the choice)
  and the map's candidates. The workplace never adds a server the map did not return. A server
  marked `unverified`, and a server added by hand, is offered only with
  `WORK_KNOWLEDGE_MAP_ALLOW_UNVERIFIED=true`. The calculation tools and the file search are the
  workplace's own and stay.
- **Tools.** Of a server in the intersection only the tools in the map's `tools[]` are offered,
  beside the workplace's own class check. If the map lists none for a candidate, the candidate
  counts as not class-checked: with `WORK_KNOWLEDGE_MAP_REQUIRE_CLASS_CHECK` (default on) it is
  not offered (`class_unchecked`); switched off, the workplace's own tool filter applies. The
  workplace's own class check applies to every server either way. A server of which the map lists
  none of the approved tools is left out of the choice, with the note `class_too_high` where the
  map withheld tools for the class and `not_offered` otherwise.
- **Class limits within a step.** The class a tool's entry in `tools[]` names (`max_class`) limits
  it like the class of a writing operation (§10.2), reading tools included: once a result raises
  the class of the step above it, the tool is not offered and not run, and with the memory of the
  platform its name towards the model gateway starts with `x_` where the gateway would tell it
  more. So the map is not asked again for the higher class.
- **At the call.** The binding is enforced where a tool is called, not only where the list is
  built: every call the assistant makes (`McpToolBox`) is checked against the map's answer for
  this person and class, taken from the cache or asked for again once it is older than
  `WORK_KNOWLEDGE_MAP_CACHE_SECONDS`, also within a long step. A server or tool outside it is
  refused, also a write the person has confirmed, and also while the map is unreachable. A
  confirmed write that the map no longer allows is not run: the step goes on as expired, with the
  reason shown. The answer after a decision says what is not offered now; the notes of the
  question stay with the paused answer.
- **Not covered.** Calls no assistant drives read and write as before: the start page widgets
  (§10.6), keeping a file among the person's own documents and taking it back
  ([work-bff.md](work-bff.md#keep-a-file-among-the-own-documents); removal never depends on the
  map), and the listing of a server's tools for the administrator and the menu.
- **What the model reads.** For each candidate the map's `text`, in place of title, description
  and tool names. The workplace cuts a description at 500 characters, but the map's text is
  cut only at `WORK_KNOWLEDGE_MAP_TEXT_CHARS`, default 1600, the map's budget per server. Do not
  set it below that budget.
- **Servers switched on by hand.** They stay inside the intersection too, also where the
  automatic choice is off for the conversation. One the map did not return is not offered and gets
  the note `not_in_map`. Servers that are only on by default are dropped without a note unless the
  map excluded them.
- **Reasons.** What the map excludes and the workplace would otherwise have offered is kept with
  the answer in `tool_picks` as an entry with `reason` (`class_too_high`, `no_access`,
  `unverified`, `not_in_map`, `class_unchecked`, `map_refused`, `map_unreachable`, and
  `not_offered` for a server of which the map lists no approved tool, and for a reason of the map
  this version does not know, which is logged once). Such
  an entry is a note, never a pick; the interface shows "Nicht angeboten: ...". A plain pick has
  no `reason`. At most three notes are shown, in this order of importance: `map_refused` and
  `map_unreachable` (said once, alone), `no_access`, `class_too_high`, `class_unchecked`,
  `unverified`, `not_in_map`, `not_offered`; within a reason the servers the person switched on
  come before the default ones. If more were withheld, a last note (reason `more`, with `count`)
  says how many ("und 6 weitere").
- **Fail closed.** Unreachable, slower than `WORK_KNOWLEDGE_MAP_TIMEOUT` (2 s, the token exchange
  included), an answer other than 200 or larger than 4 MiB, malformed JSON, or missing fields (`candidates`,
  `excluded`, `class_checked`, text and id of a candidate): no automatic choice, no server from
  outside for this answer (also none switched on), the note `map_unreachable`, one warning in the
  log with the cause. When the map answers 401 or 403, or refuses the token exchange for its
  audience, the note is `map_refused` instead ("the workplace is not approved for the map; an
  administrator has to confirm the connection"), and the log line names the status; it fails
  closed the same way. The failure is remembered for `WORK_KNOWLEDGE_MAP_FAILURE_SECONDS` (10 s)
  per person, roles and class, so a map that is down is not asked for every question. The unbound
  list is never a fallback.
- **Cache.** An answer is reused for `WORK_KNOWLEDGE_MAP_CACHE_SECONDS` (60 s) for the same
  person, roles and class; at most 512 are kept (the oldest go first), a fresh answer replaces the
  cached one, and a session of the person that ends drops theirs. The `map_hash` is not used to
  look anything up. A change on the map (a removed server, say) therefore takes effect in the
  workplace after at most this time (default 60 s), the check at the call included. A role that
  is withdrawn takes effect later: with the next renewal of the person's access token, which
  work-bff does `REFRESH_LEEWAY` (30 s, `auth/keeper.py`) before the token runs out, so after at
  most the access token's lifetime that the identity provider sets, plus at most the cache
  lifetime; it is not 60 seconds.
  With an invalid platform catalogue the map sends no tool limits; with the class check required
  (default) no tool server is then offered until the catalogue is valid again.
- **Logs and audit.** No question text reaches the map or the log. Like the choice's own request,
  the call leaves no audit row.
- **Start.** The address must be an internal host (a container name without a dot, or a host of
  `WORK_MCP_INTERNAL_HOSTS`); the workplace does not start otherwise.

**Measurement.** `scripts/tool-choice/` holds a fixed set of 40 questions against 14 synthetic
servers with 100 tools (German and English, 31 that need a server, 9 that need none) and the script
that measures a method on it. The request of the choice for this set has about 3600 characters.

| Method | Needed servers all found | Exactly these | No tool: none chosen | Time | Tokens |
|---|---|---|---|---|---|
| word search over titles, descriptions and tool names (yardstick, not shipped) | 23 of 31 | 19 of 31 | 7 of 9 | under 0.01 s | none |
| choice by a model | open | open | open | open | open |

The choice by a model has not been measured: it needs a model behind a gateway
(`measure.py --url … --model …`); `--texts FILE` (a JSON object of server key to text) lets it read
the knowledge map's texts instead of the descriptions, to measure the bound choice. The word search misses questions that share no word with a
description ("Läuft der Mailserver wieder?") and English questions against German descriptions.

## 11. External servers and OAuth

### 11.1 Adding a server

The administrator enters the URL under *Verwaltung › Werkzeuge › Server hinzufügen*. work-bff
then:

1. **Checks the address.** HTTPS, a public address, the port allowed. It uses the `NetPolicy` of
   the mail module (`mail/net.py`): the socket is opened to the address that was checked, and
   redirects are not followed.
2. **Asks the server without a token.** It reads `resource_metadata` from `WWW-Authenticate`, or
   `/.well-known/oauth-protected-resource/<path>` and then the root path (RFC 9728). Without
   metadata, the server is offered as `key` or `none`.
3. **Reads the authorization server's metadata** (RFC 8414, then OpenID Connect discovery, in the
   order of the specification). It requires `code_challenge_methods_supported` with S256 and
   refuses the server otherwise.
4. **Shows what it found:** authorization server, scopes, registration options (pre-registered,
   CIMD, DCR) and whether `iss` is returned.
5. **Registers** (§11.2).
6. **Runs a test sign-in** as the administrator.
7. **Lists the tools** as the administrator (§8.3).
8. **Approval** follows (§8.2).

### 11.2 Client registration

papaia-work is one OAuth client per installation and authorization server. Registrations are keyed
by issuer and used only with that issuer (MCP 2026-07-28).

| Option | When | papaia-work |
|---|---|---|
| Pre-registered | the provider has no DCR or CIMD (GitHub, Microsoft) or the organisation wants its own app | the administrator enters client ID and secret; the redirect URI to register at the provider is shown |
| CIMD | the authorization server sets `client_id_metadata_document_supported` (Atlassian) **and** the work host can be reached from the internet | the client ID is the URL of a document work-bff serves at `<WORK_PUBLIC_URL>/oauth/client-metadata.json` (name, logo, redirect URI, grant types); with `private_key_jwt` and `<WORK_PUBLIC_URL>/oauth/jwks.json` where the server supports it, otherwise a public client with PKCE |
| DCR | the authorization server offers `registration_endpoint` and CIMD is not possible (Atlassian from a closed network; MediaWiki add-on) | registers once at approval with `application_type: web`; stores the result encrypted; registers again on `invalid_client` |

- **Order.** Pre-registered first if the administrator entered a client, then CIMD, then DCR.
- **CIMD and closed networks.** The provider fetches the metadata document itself, so CIMD needs
  that one path of the work host to be reachable from the internet. Installations without that use
  DCR, which still works but is deprecated.
- **Redirect URI.** One for all servers: `<WORK_PUBLIC_URL>/api/v1/mcp/oauth/callback`. Providers
  with an origin allowlist (Atlassian) need the work origin; providers with an exact allowlist
  (MediaWiki's `MEDIAWIKI_MCP_ALLOWED_REDIRECTS`) need this URL.

### 11.3 A person connects

1. The person presses "Verbinden" in the menu, in the card of §10.4 or in the settings. The browser
   asks `POST /api/v1/mcp/servers/{id}/connect`.
2. work-bff creates a pending sign-in: `state`, PKCE verifier (S256), the issuer, the server, and
   the browser session it belongs to. It expires after 10 minutes. This is the pattern of the
   outlook.com sign-in (`mail/microsoft.py`).
3. The browser opens the provider's authorization endpoint in a new window, with `client_id`,
   `redirect_uri`, `scope`, `state`, `code_challenge` and `resource` set to the server's URI.
4. The person signs in at the provider and agrees there. For Atlassian they choose the site.
5. The provider redirects to `/api/v1/mcp/oauth/callback`. work-bff then:
   - checks `state` against the pending sign-in and the session;
   - checks `iss` against the recorded issuer, if the provider sends it;
   - redeems the code with the verifier and `resource`.
6. work-bff stores access token, refresh token, expiry, scopes and account or site, encrypted
   (§11.4). The window closes, and the menu shows "verbunden".

Tokens never reach the browser. The window only carries the provider's pages and the redirect.

### 11.4 Tokens of a person

- **Storage.** Table `mcp_credentials` in `work-db`, one row per person and server. Tokens are
  encrypted with `WORK_MCP_CREDENTIALS_KEY` (MultiFernet; comma-separated for rotation), a key of
  their own, not the mail key.
- **Refresh.** Only one refresh runs per person and server at a time, under a lock as in
  `SessionKeeper`. A rotated refresh token replaces the old one at once.
- **A refused refresh.** `invalid_grant` deletes the tokens, and the state becomes "Anmeldung
  nötig". `invalid_client` deletes the registration and starts registration again with the next
  administrator action.
- **Use.** Tokens are used only for the person's own requests in a live session (D26).
- **Never shown.** Tokens are never logged, returned or part of an error response.
- **Deletion.** Tokens are deleted when the person disconnects, when an administrator presses
  "Alle Anmeldungen trennen", when the server is removed, and with the person's data (W1 §11.5).
- **Later.** The `CredentialStore` protocol lets the tokens move to the connection registry once it
  exists (D23, §19 question 7).

### 11.5 Reference: Atlassian

What the Atlassian organisation administrator does:
1. Under Atlassian Administration › Connectors › Atlassian MCP server › Domains, add the work
   origin `https://work.<host>`. Custom entries need the protocol and may use wildcards.
2. Decide whether `delete_jira` and `manage_jira` stay off. They are off by default at Atlassian.

What the papaia-work administrator does:
1. Add `https://mcp.atlassian.com/v2/mcp`. The discovery finds the authorization server on
   `auth.atlassian.com`.
2. Registration: CIMD where the work host is reachable from the internet, otherwise DCR.
3. Scopes: the Protected Resource Metadata lists them. Start with the reading scopes for Jira and
   Confluence plus `offline_access`, and add writing scopes only together with approved write
   tools.
4. Maximum data class: `internal`, or what the data-protection agreement with Atlassian allows.
5. Tools: approve the reading tools; approve write tools such as creating an issue one by one, and
   they always run after a confirmation card.
6. Who: everyone, or a role such as `atlassian-user`.

What people do: connect once and choose the site. Atlassian then applies the person's own Jira and
Confluence permissions to every call.

Notes:
- v1 credentials do not carry over to v2. Approve only the v2 endpoint.
- An own OAuth app of the organisation is not supported (ROVO-870), so the pre-registered option
  does not apply to Atlassian.
- API tokens: an Atlassian organisation administrator can allow them. A person can then enter their
  own token as a personal key (mode `key`, §10.5), with fewer tools.
- Service accounts with client credentials act as one shared identity and are not used for work in
  a person's name (N3).
- Atlassian publishes no official rate limits for the organisation, and some calls use Rovo
  credits. Stage 0 measures what a typical day costs.

### 11.6 Other external servers

| Provider | Registration | Note |
|---|---|---|
| GitHub's remote MCP server | pre-registered: a GitHub App (recommended) or OAuth App of the organisation; no DCR | organisations may have to approve the app; personal access tokens as personal keys |
| Microsoft (`https://mcp.svc.cloud.microsoft/admin`) | pre-registered: an app registration in the tenant with admin consent; no DCR | delegated permissions only |
| Search or crawling providers with an API key | `key`, shared | allowed only for servers that hold no personal data and receive no personal data (N3); the key is entered in the catalogue and stored encrypted |

### 11.7 Internal servers with their own OAuth

The MediaWiki add-on runs `professionalwiki/mediawiki-mcp-server`. It is its own authorization
server for MCP clients, backed by the wiki's OAuth consumer `papaia-mcp`.
- **In papaia-work** it is a server of the installation in mode `oauth`. papaia-work registers with
  DCR, and `MEDIAWIKI_MCP_ALLOWED_REDIRECTS` must list papaia-work's callback next to LibreChat's
  (§14, WORK-P24).
- **The token outlives the person.** The add-on's README says the wiki token is refreshed for up to
  30 days, also after the person was disabled in Keycloak. D26 limits that in papaia-work: without
  a live session the token is not used.
- **Later.** The target is `mediawiki-mcp-rbac`, which already accepts Keycloak tokens with its
  audience directly. With it the wiki moves to `forward` or `exchange`, and the second consent goes
  away.

## 12. Security

The numbering continues W1 §11.4.

| # | Threat | Measure |
|---|---|---|
| T14 | The person's papaia token reaches a server outside the installation, or a server that expects tokens of another issuer | `forward` and `exchange` only for internal hosts: container names or hosts in `WORK_MCP_INTERNAL_HOSTS`, an operator setting that the catalogue cannot change. Servers added by an administrator can use them only on such hosts. A server whose Protected Resource Metadata names another authorization server never receives the token. The check runs before every call, not only at approval |
| T15 | A token with many audiences is replayed from one internal server to another (`forward`) | transition only (D19); the catalogue shows the mode per server; `exchange` per server in stage 3; servers can restrict `azp` as the knowledge map already can (§14, WORK-P21); access tokens live 300 s |
| T16 | Server-side request forgery through URLs an administrator enters or metadata a server returns | `NetPolicy`: HTTPS, public addresses only for external servers, allowed ports, pinned socket, no redirects; metadata URLs are checked the same way |
| T17 | Tool poisoning or a changed tool ("rug pull") | approval with fingerprint; the model gets the approved text; changed tools are not offered; external server instructions are ignored by default (D27) |
| T18 | A provider token is stolen | encrypted with its own key; never in the browser, logs or errors; used only in a live session; revoked and deleted on disconnect; deleted with the person |
| T19 | Authorization code injection or mix-up between providers | `state` bound to the browser session; PKCE S256; `iss` checked (RFC 9207); registrations keyed by issuer; one redirect URI, with the server taken from the pending sign-in, not from the request |
| T20 | Data leaves the installation for a provider | maximum class per external server; the conversation class decides (W1 §11.3); "extern" shown in the menu and on every tool line; write tools start "aus" |
| T21 | Confused deputy at a provider | one client per installation, but each person agrees at the provider and gets their own token; no shared tokens, no service account for work in a person's name |
| T22 | Injection through results of external servers | foreign content (W1 §7.3); after foreign content no automatic writes; confirmation cards |
| T23 | A server is approved too broadly | approval per server and tool, scopes chosen by the administrator, audit with before and after, pause as a kill switch with effect on the next turn |

**Logging and co-determination**, in addition to W1 §11.5:
- Logged: connections and disconnections (person pseudonymous, server, time), refused calls with
  the reason, refused sign-ins.
- Administrators see how many people connected an external server, not who.
- Tool calls are logged without arguments or results.

## 13. Data model, API and configuration

### 13.1 Tables in `work-db`

| Table | Content |
|---|---|
| `mcp_servers` | id, short name, origin (`platform:<provider>/<id>@<version>`, `manual`), title, description, icon, URL, identity mode, audience, maximum class, instructions mode and text, approval state, health, default on, approved by and at |
| `mcp_server_access` | server, kind (`all`, `role`, `person`), value |
| `mcp_tools` | server, name, approved fingerprint, approved description and schemas, reads or writes, on or off, approved by and at, last seen |
| `mcp_oauth_clients` | issuer, registration kind, client ID, secret or key reference (encrypted), metadata, created |
| `mcp_credentials` | person, server, tokens (encrypted), expiry, scopes, account or site, connected at, last used |
| `mcp_oauth_pending` | state, PKCE verifier, issuer, server, person, browser session, expiry |
| `mcp_access_requests` | person, server or tool, reason, state, decided by and at |
| `conversation_servers` | conversation, server, optional tool subset |
| `mcp_person_defaults` | person, server, `on` or `off` |

### 13.2 API of work-bff

For people (`work-user`, session cookie, CSRF on changes):

| Method and path | Purpose |
|---|---|
| `GET /api/v1/mcp/servers` | the servers the person may use, with state (§9.4) |
| `POST /api/v1/mcp/servers/{id}/connect` | start a sign-in; returns the authorization URL |
| `GET /api/v1/mcp/oauth/callback` | end of the sign-in (§11.3) |
| `DELETE /api/v1/mcp/servers/{id}/connection` | disconnect |
| `PUT /api/v1/mcp/servers/{id}/key` · `DELETE …/key` | personal key |
| `POST /api/v1/mcp/servers/{id}/access-request` | ask for an "auf Anfrage" server |
| `GET` · `PUT /api/v1/conversations/{id}/servers` | the conversation's selection |
| `GET` · `PUT /api/v1/me/mcp-defaults` | personal defaults |

For administrators (`work-admin`):

| Method and path | Purpose |
|---|---|
| `GET` · `POST /api/v1/admin/mcp/servers` | list; add a server (§11.1) |
| `GET` · `PUT /api/v1/admin/mcp/servers/{id}` | detail; approval fields |
| `POST /api/v1/admin/mcp/servers/{id}/discover` | list tools as the administrator |
| `POST …/{id}/register` · `POST …/{id}/test-sign-in` | OAuth registration and test |
| `PUT /api/v1/admin/mcp/servers/{id}/tools/{tool}` | tool approval |
| `POST …/{id}/pause` · `POST …/{id}/resume` · `DELETE …/{id}/connections` · `DELETE …/{id}` | kill switch, resume, disconnect everyone, remove |
| `GET /api/v1/admin/mcp/requests` · `POST …/{id}/decision` | requests from people |

Public, without a session: `GET /oauth/client-metadata.json` and `GET /oauth/jwks.json` (CIMD).

### 13.3 Events

The stream of W1 §6.4 gets the tool events filled in, plus one new event:

| Event | Content |
|---|---|
| `tool.started`, `tool.finished` | server, tool, data class, "extern", outcome; arguments on request |
| `confirm.requested`, `confirm.resolved` | the confirmation card of a write tool (W1 §7.4) |
| `connection.required` (new) | server, title, provider, reason (`no_token`, `token_rejected`) |

### 13.4 Configuration

| Variable | Purpose |
|---|---|
| `WORK_ADMIN_ROLE` | realm role for *Verwaltung* (default `work-admin`) |
| `WORK_MCP_DIRECTORY_FILE` | path of `platform/services.json`; empty: not read |
| `WORK_MCP_INTERNAL_HOSTS` | hosts where `forward`, `exchange` and identity headers are allowed, in addition to container names without a dot |
| `WORK_MCP_ALLOW_EXTERNAL` | allows external servers at all (default off) |
| `WORK_MCP_CREDENTIALS_KEY` | encrypts provider tokens, personal keys and client secrets; comma-separated for rotation; without it, `oauth` and `key` are not available |
| `WORK_MCP_MAX_TOOLS` | hard limit of active tools in a conversation (default 80) |
| `WORK_TOOL_CHOICE` | automatic choice of servers for each question: `on` (default) or `off` (§10.10) |
| `WORK_KNOWLEDGE_MAP_BINDING` | binds the servers to the knowledge map: `false` (default) or `true` (§10.10.1); the other `WORK_KNOWLEDGE_MAP_*` are listed there |
| `WORK_MCP_IDLE_SECONDS` | tool lists and exchanged tokens are dropped after this time without use (default 900) |

Outgoing connections to external servers honour the standard proxy variables, as `httpx` does.

## 14. Upstream proposals (not filed)

The numbering continues W1 §13.

| ID | Repository | Proposal |
|---|---|---|
| WORK-P18 | `Fidonis/papaia` | Realm template (extends WORK-P01). Client `papaia-work` with the audience mappers `librechat` has for `mcp-qdrant`, `mcp-qdrant-ingest` and `mcp-knowledge-map` (stage 1). Later `standard.token.exchange.enabled`, one optional client scope per audience and the `downscope-assertion-grant-enforcer` policy (stage 3). `keycloak_role_sync` applies the add-ons' audience mappers to `papaia-work` as well as to `librechat`, instead of printing them as a manual step |
| WORK-P19 | `Fidonis/papaia-addons` | Add-ons with an MCP server attach their network to `papaia-work` as well as `librechat`, and ship their audience mapper for `papaia-work`. Their `exposes:` entries follow Studio's draft `addons-p01-exposes-entries.md` |
| WORK-P20 | `Fidonis/papaia` | Render `platform/services.json` (Studio's draft `core-p01-exposes-and-services-catalogue.md`, add-on API generation 7). This is the directory of W1 WORK-P07. Filed and implemented as Fidonis/papaia#435 |
| WORK-P21 | `qdrant-mcp-rbac`, `paperless-mcp-rbac`, `qdrant-ingest`, `papaia-knowledge-map`, `mediawiki-mcp-rbac` | Publish Protected Resource Metadata (RFC 9728) with the installation's issuer, and `resource_metadata` in `WWW-Authenticate`, as the MCP specification requires. An optional `azp` allowlist like the knowledge map's `OIDC_ALLOWED_AZP` (`librechat`, `papaia-work`) |
| WORK-P22 | `Fidonis/papaia` | The knowledge map takes its inventory of MCP servers from `platform/services.json`, not from the rendered `librechat.yaml`. Otherwise the inventory is lost when the `librechat` profile becomes optional (W1 D12) |
| WORK-P23 | `Fidonis/papaia-manager` | The add-on page shows per MCP server whether it is approved in papaia-work, with a link to the detail page (D25). The overlay editor stays for LibreChat only |
| WORK-P24 | `Fidonis/papaia-addons` | MediaWiki: list papaia-work's callback in `MEDIAWIKI_MCP_ALLOWED_REDIRECTS` (prompt hint and documentation). Later, move the add-on to `mediawiki-mcp-rbac` with Keycloak tokens |

## 15. Rollout

| Stage | Content | Effort | Done when |
|---|---|---|---|
| 0 — Spikes | (a) MCP client against `qdrant-mcp-rbac` (2025-11-25 fallback) and Atlassian v2 (2026-07-28); (b) Atlassian with CIMD from an origin reachable from the internet, and with DCR from a closed network, both with the domain allowlist; (c) latency of `forward` and `exchange` per call (W1 spike a) | S | a record per spike with the command that reproduces it |
| 1 — Servers of the installation | directory from `platform/services.json` (WORK-P20); approval pages; fingerprints; probe and warm-up; mode `forward` and `none`; "Werkzeuge" menu and chips; tool loop in work-engine with confirmation cards and foreign content; WORK-P18 (mappers) and the network attachment | M | §16, stage 1 |
| 2 — External servers | OAuth client (discovery, CIMD, DCR, pre-registered, PKCE, `resource`, `iss`); credential store; card `connection.required`; *Werkzeuge und Anmeldungen*; mode `key`; Atlassian as the reference; MediaWiki add-on (WORK-P24) | M | §16, stage 2 |
| 3 — One token per server | mode `exchange` per server (WORK-P18 second part, WORK-P21); directory from `platform/services.json` (WORK-P20); knowledge map inventory (WORK-P22); credentials into the connection registry once it exists | M | §16, stage 3 |

Stage 1 is the item "the existing MCP tools with the tool catalogue" of W1 phase 1. Stage 2
covers "MCP OAuth (MediaWiki)" of the parity matrix (W1 §15) and goes beyond it with external
servers.

### 15.1 State of the implementation

The part of stages 1 to 3 that lies in papaia-work is built, and the core renders the
platform services catalogue (Fidonis/papaia#435, WORK-P20):

- **Directory and approval:** the directory from the catalogue, read with papaia-kit's
  catalogue reader, the approval pages, fingerprints, the pinned server instructions and the
  approval bound to the entry's hash. papaia-work does not read LibreChat's configuration.
- **Connections:** the probe at start-up, the warm-up per person, and the modes `forward`,
  `exchange`, `oauth`, `key` and `none`; catalogue entries always use `exchange`.
- **External sign-in:** the OAuth client with discovery, pre-registered clients, CIMD, DCR, PKCE,
  `resource` and `iss`, and the credential store.
- **In the workplace:** the "Werkzeuge" menu and chips, the tool loop with confirmation cards,
  the conversation class, and *Werkzeuge und Anmeldungen*.

Of the upstream proposals, WORK-P20 is implemented in the core (Fidonis/papaia#435); WORK-P18,
WORK-P19 and WORK-P21 to WORK-P24 are untouched. Until WORK-P18 lands, the catalogue's
servers need token exchange enabled for the client `papaia-work` and an audience scope per
server by hand, and `forward` for servers added by hand needs the audience mappers on that
client.

Deviations from §13:

- **Who may use a server** is stored as `access` and `roles` on `mcp_servers`, with the persons
  allowed "auf Anfrage" in `mcp_access_grants`; there is no `mcp_server_access` table.
- **The catalogue entry** a server follows (entry id, provider, version, `content_hash`, the
  hash the approval binds to, and why it cannot be used) is kept in `mcp_servers.config`, next to
  the proposed reading or writing mark per declared tool.
- **The pending sign-in** is an encrypted cookie bound to the browser session, as for outlook.com,
  instead of the table `mcp_oauth_pending`.
- **Two further tables:** `message_tools` holds the tool lines of answers with the text of their
  results, and `pending_actions` holds the writes waiting for a decision together with the
  messages of their step.

Not yet done:

- **MCP revision 2026-07-28.** The client speaks 2025-11-25, 2025-06-18 and 2025-03-26; spike (a)
  decides the move.
- **`private_key_jwt` for CIMD.** papaia-work registers as a public client with PKCE.
- **Tests against real systems.** Everything is tested against stand-ins: the client, the OAuth
  flow and the tool loop with fakes, the interface in a browser with a stand-in server and model.
  `forward` and `exchange` against the real Keycloak and the sign-in at Atlassian are still open
  (spikes (a) to (c)).

## 16. Acceptance criteria

**Stage 1**

- [ ] A server of a core profile or an add-on appears as "neu" and is offered to nobody until a
      `work-admin` approves it.
- [ ] After approval and a restart of work-bff, a person with the right role sees the server as
      "verbunden" without another sign-in.
- [ ] Two test persons with different Qdrant grants see different collections through the same
      approved server.
- [ ] A tool with a changed fingerprint is not offered; the catalogue shows "geändert, neu prüfen".
- [ ] A conversation offers the model only the tools of the servers selected in it; a new
      conversation starts with the defaults; a paused server is gone from the next turn.
- [ ] Tests show that the person's papaia token is never sent to a host outside
      `WORK_MCP_INTERNAL_HOSTS`, nor to a server whose Protected Resource Metadata names another
      authorization server.
- [ ] A write tool runs only after a confirmation card and is never repeated automatically.
- [ ] Probes at start-up use no person's token, and a server in mode `forward` causes no OAuth
      discovery.
- [ ] The browser never holds an access token (the existing test, extended to the new routes).

**Stage 2**

- [ ] An administrator adds Atlassian's v2 endpoint by its URL. papaia-work finds the
      authorization server, registers with CIMD or DCR, and the test sign-in works.
- [ ] A person connects once; later conversations use the stored token; a refresh works without
      the person noticing; "Trennen" revokes and deletes the token.
- [ ] Atlassian's tools are not offered in a conversation whose class is above the server's
      maximum class.
- [ ] After the person is disabled in Keycloak, their Atlassian token is not used again.
- [ ] A callback with a wrong `state`, a wrong `iss` or a missing verifier is refused and logged.
- [ ] Provider tokens appear in no log, response or error (tests as for the mail module).

**Stage 3**

- [ ] A server switched to `exchange` receives a token with exactly one audience, at most 300 s
      long, with `azp` `papaia-work`.
- [ ] The directory reads `platform/services.json`; with the LibreChat source switched off,
      nothing changes for the approved servers.

## 17. Risks

The numbering continues W1 §19.

| # | Risk | Handling |
|---|---|---|
| R11 | `forward` stays longer than planned, and so does the token with many audiences | the catalogue shows the mode per server; stage 3 has its own acceptance criteria; WORK-P21 lets servers restrict `azp` meanwhile |
| R12 | Atlassian changes endpoint, registration or allowlist again | no Atlassian-specific code, only the generic OAuth client; the reference in §11.5 carries its date; spike (b) repeated before each release that touches OAuth |
| R13 | Providers issue short-lived tokens, and people have to sign in often | refresh in the background before expiry; the card of §10.4 instead of an error; measured in spike (b) |
| R14 | Too many tools make answers worse | selection per conversation, warning and hard limit, single tools switchable |
| R15 | Customers do not allow outgoing connections from the server | external servers are optional (`WORK_MCP_ALLOW_EXTERNAL`); proxy variables; servers of the installation work without the internet |
| R16 | The MCP library lags behind the specification | spike (a); a small client of its own on `httpx` as the fallback; both revisions tested against fakes |
| R17 | Pages for administrators in papaia-work go against W1 N2 | limited to papaia-work's own catalogue; linked from the manager; §19 question 1 |
| R18 | Add-ons that ship no `exposes:` yet do not appear in papaia-work | the add-ons of the catalogue add `exposes:` entries (WORK-P19); until then an administrator can add such a server by hand |

## 18. Alternatives considered

- **Token exchange from the first stage.** It needs realm changes (exchange, scopes, policy) and
  their tests before any tool works, and does not match the user expectation of R2. It is kept as
  the target (stage 3); `forward` bridges the gap.
- **One gateway service in front of all MCP servers**, doing authentication and approval for every
  consumer (papaia-work, LibreChat, Studio, Assist). It would be one place for the rules (W1 R1)
  and could be a later step. It adds a component and a hop to every call, and for now papaia-work
  is the only consumer that needs per-person OAuth to external servers. Not now; §19 question 9.
- **A shared identity at external providers** (a service account, an organisation API key). It is
  simpler to run, but every person would act with the same rights at the provider, and the
  provider's audit would show no person. Rejected for work in a person's name (N3).
- **Servers added by people themselves**, as in LibreChat. Rejected for this concept: R2 and R4
  require approval by an administrator.
- **Approval pages in the manager** over an admin API of papaia-work (W1 §12). Possible, but tool
  listing as the administrator and the OAuth test sign-in still have to happen in papaia-work's
  origin, so the work would be split across two surfaces (§19 question 1).
- **Keeping LibreChat's configuration as the only source.** This needs no catalogue, but it keeps
  the core's MCP list in a format that is going away. It is used only as the bridge of stage 1.

## 19. Open questions

1. **Where approval happens**: in papaia-work under *Verwaltung* (recommended, D25), or in the
   manager over an admin API, as W1 §12 says?
2. **Starting mode**: is `forward` (LibreChat's passthrough) right for stage 1, as D19 proposes, or
   should stage 1 wait for `exchange`?
3. **Servers of people**: should people ever be able to add their own servers (LibreChat allows it),
   or does every server stay with the administrator?
4. **Conversation kinds** (decided 2026-11-22): the menu is in every conversation, also on the
   start page and beside analyses and the mailbox (§10.2).
5. **Shared keys**: allow them only for servers that hold and receive no personal data, as proposed?
6. **Atlassian**: which Atlassian organisation and site for the reference, and who maintains the
   domain allowlist there? Is the work host reachable from the internet for CIMD, or does the first
   installation use DCR?
7. **Connection registry**: when do provider tokens and personal keys move there? Flow ADR 0108
   proposes values sealed per call; does that fit tokens that are refreshed?
8. **Bridge source** (decided 2026-11-22): no bridge. papaia-work reads only the platform
   services catalogue, which the core renders (Fidonis/papaia#435); LibreChat stays as it is.
9. **Shared rules**: should papaia-work, Studio and Assist later share one gateway or one library
   for approval, fingerprints and token handling (W1 §20 question 9)?

## 20. References

- **papaia core**: `src/ai/librechat/librechat.yaml`; `src/ai/rag/integration/ai/librechat/librechat.yaml`;
  `src/ai/knowledge-map/integration/ai/librechat/librechat.yaml`; `src/ai/librechat/.env.example`;
  `src/infra/keycloak/realm-import/papaia-realm.json.template`; `tools/lib/render_core.py`;
  `tools/lib/cli_addon.py`; `tools/lib/knowledge_map.py`; `tools/lib/keycloak_role_sync.py`;
  `docs/architecture.md` (add-on manifest); `docs/parallel-search-mcp.md`; ADR 0006.
- **papaia-addons**: `paperless/papaia-app.yaml`, `paperless/integration/`; `mediawiki/papaia-app.yaml`,
  `mediawiki/docker-compose.yml`, `mediawiki/image/mcp-proxy.conf`, `mediawiki/README.md`.
- **papaia-manager**: `src/app/core/config/overlay.py`, `src/app/routers/api_addons.py`,
  `src/app/routers/ui_config.py`.
- **MCP servers**: `qdrant-mcp-rbac/src/auth/oidc.py`; `paperless-mcp-rbac/src/auth/oidc.py`;
  `qdrant-ingest/src/mcp_app/server.py`; `papaia-knowledge-map/src/config.py`;
  `mediawiki-mcp-rbac/src/mcp_app/server.py`.
- **papaia Studio**: `docs/contracts/platform-services.md` and `platform-services.v1.schema.json`;
  `docs/upstream/core-p01-exposes-and-services-catalogue.md`, `addons-p01-exposes-entries.md`,
  `connections-p01-studio-as-consumer.md`; ADR-0070;
  `packages/core/src/papaia_studio_core/platform_services.py`;
  `deploy/papaia-addon/integration/infra/keycloak/papaia-studio-gateway.json`.
- **papaia Flow**: ADR 0012, ADR 0108; `deploy/papaia-addon/papaia-app.yaml` (`exposes:`).
- **papaia-work**: [W1 concept](concept.md); `src/work-bff/work_bff/auth/keeper.py`,
  `engine/llm.py`, `engine/prompts.py`, `mail/net.py`, `mail/microsoft.py`.
- **External**:
  - MCP specification 2026-07-28: authorization, security best practices, changelog;
  - RFC 6749, 7636 (PKCE), 8414, 8693 (token exchange), 8707 (resource indicators), 9207 (`iss`),
    9728 (Protected Resource Metadata); OAuth Client ID Metadata Documents;
  - LibreChat documentation: `mcpServers`, `mcpSettings`, MCP feature page, composer;
  - Atlassian: Rovo MCP getting started, authentication and authorization, domain allowlist,
    upgrade from v1 to v2, changelog; ROVO-870;
  - GitHub MCP server: remote server and host integration;
  - Keycloak 26.8: token exchange, MCP authorization server guide.
