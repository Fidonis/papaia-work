# W1 — papaia-work: the workplace of the platform

| | |
|---|---|
| **Component** | New: `papaia-work`, made of the browser front end `work-web` and the back end `work-bff` with its conversation engine `work-engine`. Changes proposed in the papaia core, papaia Studio, papaia Flow, papaia-assist, papaia-manager and several MCP servers (§13) |
| **Status** | Concept, draft of 2026-11-20, revised the same day: papaia-assist is a peer service, not the engine of the workplace. Revised 2026-11-21 to the state of version 0.1 (chat, analysis of the person's own files, personal settings of the workplace; see [README](README.md) and §14). Nothing filed |
| **Checked against** | Working copies of `papaia`, `papaia-manager`, `papaia-addons`, `papaia-studio` (0.2.0), `papaia-flow` (unreleased) and `papaia-knowledge-map` (0.2.0) on 2026-11-20; `papaia-assist` and `papaia-me` at the head of their default branch on 2026-11-20 |
| **Effort** | Phase 0: S · Phase 1: L · Phase 2: M · Phase 3: L · Phase 4: L |
| **Priority** | High: LibreChat is the only user surface today, and every new service adds integration work there |
| **Depends on** | Platform services catalogue `papaia.platform-services/1` (Studio ADR-0070); services document and connection registry in the core (Assist ADR 0020); a LiteLLM key of its own for the module; Studio ADR-0003, ADR-0024, ADR-0072; Flow task items `papaia.task-item/1`. papaia-assist is optional (§10.7) |
| **Related** | [W2 — MCP servers in papaia-work](mcp-servers.md): servers of add-ons and external servers, approval, connections, selection per conversation. [W3 — papaia-work on papaia-kit](kit-integration.md): the kit's shell, contracts and checks, settings in papaia Me. Planned features of the platform, kept outside this repository: M9 dashboard widgets, ADR draft on third-party dashboard widgets, M7 module toggles, M15 i18n, M17 models and budget |
| **Mock-up** | [mockup.html](mockup.html): clickable, synthetic data |

> Concept. Facts about other repositories are given with their paths. Where this concept needs a
> change elsewhere, §13 lists it as a proposal; nothing in another repository has been changed.

## Contents

1. [Summary](#1-summary)
2. [Problem](#2-problem)
3. [Current behaviour](#3-current-behaviour)
4. [Goals and non-goals](#4-goals-and-non-goals)
5. [Decisions](#5-decisions)
6. [Architecture](#6-architecture)
7. [Conversation engine](#7-conversation-engine)
8. [The workplace](#8-the-workplace)
9. [View modules](#9-view-modules)
10. [Reference modules](#10-reference-modules)
11. [Identity, permissions and security](#11-identity-permissions-and-security)
12. [Module and tool catalogue](#12-module-and-tool-catalogue)
13. [Upstream proposals (not filed)](#13-upstream-proposals-not-filed)
14. [Rollout](#14-rollout)
15. [LibreChat parity matrix](#15-librechat-parity-matrix)
16. [Alternatives considered](#16-alternatives-considered)
17. [Out of scope](#17-out-of-scope)
18. [Acceptance criteria](#18-acceptance-criteria)
19. [Risks](#19-risks)
20. [Open questions](#20-open-questions)
21. [Mock-up: what to look at](#21-mock-up-what-to-look-at)
22. [References](#22-references)

## 1. Summary

papaia-work is the place where people work with the platform. It replaces LibreChat as the user
surface. It has a conversation of its own, with models through LiteLLM and the tools of every
service the person may use. Beyond that it offers the part LibreChat cannot: **view modules** that
show each result in the form that suits it:
- a data-warehouse question gets a chart with a table;
- "show me today's mail" gets a three-pane mailbox;
- approvals get a task inbox;
- a Studio app opens in a frame.

Where no module fits, the chat module renders the result as text, as LibreChat does today.

The services of the suite are **peers**: Studio, Flow, Data, papaia-assist, the knowledge map and
add-ons. Each contributes the same four things: tools, views, tasks and notices. papaia-work runs
with any subset of them. papaia-assist is one of these services. When it is installed, its
assistants ("Fido", team and function assistants) appear as further conversation partners and in
an area of their own, under Assist's own rules.

Four ideas carry the design:

1. **Content types are the contract.** Tools label their results (`papaia.dataset/1`,
   `papaia.mail.list/1`, …); modules declare which types they render. Neither side needs to know
   the other.
2. **Full content where the person works, view intents for bulk.** The person is present, so their
   documents and the results they ask for go to the model in full. For lists and bulk data the
   engine returns a *view intent* instead: what to show, from where, for whom. work-bff then loads
   the rows as the person.
3. **Nothing changes without the person.** Every write is a confirmation card. Where the
   organisation wants four eyes or waiting periods, papaia-work starts a Flow workflow as the
   person.
4. **One sandbox for everything that is not built in.** Add-on modules and MCP Apps run in the same
   frame on a separate origin and talk only through one bridge.

Building, reviewing and administration stay in the consoles of Studio, Flow, Assist and the
manager. papaia-work links to them through the suite switcher that every surface shows.

## 2. Problem

### 2.1 One external chat UI carries all user work

LibreChat (`ghcr.io/librechat-ai/librechat:v0.8.8`, `papaia/src/ai/librechat/docker-compose.yml`)
is the only surface where people use papAIa. The integration works, but it rests on workarounds
that grow with every service:

- **MCP start-up.** Servers need `startup: false`. Otherwise LibreChat falls back to OAuth
  discovery and loses about 120 s per retry (Paperless fragment in
  `papaia-addons/paperless/integration/ai/librechat/librechat.yaml`).
- **Address allowlists.** LibreChat blocks private addresses, so every internal service needs an
  `allowedAddresses` or `mcpSettings.allowedDomains` entry.
- **Provisioned presets.** Preconfigured assistants and prompts are written into MongoDB by
  start-up patches (`patches/entrypoint.sh` plus permission migrations). Changes made in the UI are
  overwritten on restart, and add-on presets are not provisioned on distributed nodes
  (Fidonis/papaia#368).
- **One token for many servers.** LibreChat forwards the person's access token unchanged. Audience
  mappers put `mcp-qdrant`, `mcp-qdrant-ingest`, `mcp-knowledge-map` and the add-on audiences into
  that one token, so every server accepts a token that is also valid for the others. Assist ADR
  0032 records the same finding.
- **Shared model key.** LibreChat calls LiteLLM with the master key; a hook has to hide the audio
  routes from the model list (`papaia/src/ai/litellm/config.yaml`). There is no per-module key and
  no attribution per person.
- **Media limits.** The streaming audio player handles MP3 only (core ADR 0011).
- **Side effects of the login.** Paperless group sync happens only on an interactive web login.
- **Pace and format are set upstream.** Each LibreChat upgrade is a migration of our configuration,
  patches and add-on fragments.

### 2.2 Every answer is text

Whatever a tool returns (40 rows from a data view, a list of mails, a set of approvals) reaches the
person as chat text, at best as a markdown table. There is no chart that can be switched, no
reading pane, and no button that opens the approval where it is decided. The suite's tools already
return structured results: `structuredContent` from Studio's assistant MCP surface (ADR-0072) and
from Flow's `/mcp/use`, JSON objects from the knowledge map. Nothing renders them as anything but
text.

### 2.3 The suite has no common front door

Each service has its own surface (§3.3). Assist ADR 0020 records the requirement that Flow, Studio,
Data and the assistant appear as one platform, in technology and in use. Flow's integration concept
(`papaia-flow/docs/m3/studio-integration.md`) wants people not to notice where Studio ends and Flow
begins. The manager's dashboard tiles know only the visibilities `all` and `admin`
(`papaia-manager/src/app/core/tiles.py`), so there is no list of "the services I may use".

## 3. Current behaviour

### 3.1 LibreChat in the stack

| Feature | In use | Where |
|---|---|---|
| Model endpoint | one custom endpoint "Private-LLM" → `http://litellm:4000/v1`, model list fetched | `src/ai/librechat/librechat.yaml` |
| Conversations, search | MongoDB 8.3 (`--noauth`), Meilisearch 1.35 | compose file |
| Uploads, RAG | RAG API on pgvector, embeddings through LiteLLM; OCR via `document_parser` | `.env.example`, `librechat.yaml` |
| Web search | SearXNG, Firecrawl for scraping, Jina for reranking | `librechat.yaml` |
| Memory | on, four keys, `personalize: true` | `librechat.yaml` |
| Speech | STT and TTS through LiteLLM (`voice-stt`, `voice-tts`), `de-DE`, voice profile | core ADR 0011 |
| Preconfigured assistants and prompts | provisioned from YAML and Markdown by start-up patches | `patches/entrypoint.sh` |
| MCP tools | six servers over streamable HTTP (§3.2) | `librechat.yaml` and add-on fragments |
| Sign-in | OpenID with Keycloak client `librechat`, PKCE S256, `OPENID_REUSE_TOKENS=true`, gate role `librechat-user` | realm template |
| Artefacts, image generation | not configured | — |

The rendered configuration is the base file plus add-on and module fragments plus the customer
overlay (`papaia-config/ai/librechat/librechat.yaml`).

### 3.2 MCP servers and identity

| Server | URL | Identity of the person |
|---|---|---|
| FirecrawlMCP | `http://mcp-firecrawl:3000/mcp` | none; headers `X-User-Email`, `X-User-Id` |
| Qdrant (profile `rag`) | `http://qdrant-mcp:8000/mcp` | bearer: the person's LibreChat access token |
| QdrantIngest (profile `rag`) | `http://qdrant-ingest:8300/mcp` | same token |
| KnowledgeMap | `http://knowledge-map-mcp:8200/mcp` | same token |
| Paperless (add-on) | `http://paperless-mcp:8000/mcp` | same token |
| MediaWiki (add-on) | `https://host.docker.internal:8020/mcp` | MCP OAuth (`requiresOAuth: true`), consent once per person |

The servers enforce rights themselves:
- `qdrant-mcp-rbac` maps realm roles to collection grants and issues scoped Qdrant tokens.
- `paperless-mcp-rbac` impersonates the person in Paperless.
- The knowledge map trims entries by `required_roles`.
- `qdrant-ingest` requires `qdrant-ingest-operator`.

Three separate lists name these servers today: LibreChat's configuration, Assist's
`ASSIST_TOOL_SERVERS_FILE` (Assist ADR 0032) and the core-rendered `platform/services.json`
(`papaia.platform-services/1`, Studio ADR-0070).

### 3.3 User surfaces of the suite today

| Service | Surface | Sign-in | Notes |
|---|---|---|---|
| papaia-manager | Jinja2, HTMX, Alpine; Tailwind with daisyUI; themes `fidonis-light` / `fidonis-dark` | OIDC, `manager-admin` / `user` | dashboard tiles (`tiles.yaml`), widget registry (M9) |
| papaia Studio 0.2 | React 19 console with its own design system (ADR-0024, `apps/console/src/styles/tokens.css`) | gateway as BFF (ADR-0002) | apps in sandboxed frames on a separate domain (ADR-0003); the console itself refuses framing (`frame-ancestors 'none'`) |
| papaia Flow | no product UI yet; the clickable design `design/m3` copies Studio's tokens | bearer JWT, audience `flow` | task items `papaia.task-item/1`, `/api/v1/me/tasks` |
| papaia Data | planned as a copy of the Studio console (Assist ADR 0020) | — | datasets through `data-api` (Studio `docs/contracts/examples/platform-services.example.json`) |
| papaia-assist | pages in manager style; a chat window as first channel; `/settings`, `/transparency` | page sign-in | the chat window polls for new rows every 20 s (Assist ADR 0034); further channels: mail, Teams, Zulip, Matrix, Talk and others (`docs/kanaele/README.md`) |
| papaia Me | server-rendered pages without JavaScript, WCAG 2.1 AA | BFF, one token per module | settings registry with closed field types |
| knowledge map | none (MCP and REST) | bearer | answers with references, never with content |

### 3.4 What papaia-assist is built for

papaia-assist provides named assistants that work for one person, one team or one function mailbox,
in chat tools, mail threads and its own web page. They sort mail, find meeting slots, track
commitments and talk to the assistants of colleagues, also while the person is away. Its safety
model fits that purpose:
- Foreign content (mail, documents, tool results) is read by a model without tools. The planner
  receives at most ten short statements from a tool result (Assist ADR 0032, points 6 and 8) and a
  short extract of a mail or document (ADR 0016, point 5).
- Tools are read-only, with at most three calls per step. Anything that changes something runs as
  an approved Flow workflow (ADR 0032, point 4).
- In group rooms an assistant says only what every member may read (ADR 0036).

These rules are right for an assistant that acts on its own. For a person who sits in front of the
workplace and wants a 30-page contract or a data extract analysed, they would be too narrow. This
is why papaia-work has a conversation of its own (D1) and treats Assist as a peer (D13, D15).

## 4. Goals and non-goals

**Goals**

- **G1** One place to work for everyone with the role `work-user`: conversations, tasks, apps,
  knowledge and module areas, limited to what the person may use.
- **G2** Results are shown in the form that fits their content type. Text is the fallback, never
  the only option.
- **G3** Add-ons can extend the workplace without a change to papaia-work: a new module ships with
  its add-on.
- **G4** No new trust in the browser: no tokens in JavaScript, no network for module code, writes
  only with a confirmation.
- **G5** LibreChat is replaced step by step, on the same MCP servers, without a big-bang migration.
- **G6** One look with Studio, Flow, Data and Assist, from shared tokens and components.
- **G7** papaia-work runs with any subset of the suite's services. Only the core (Keycloak,
  LiteLLM) is required.

**Non-goals**

- **N1** No assistant that acts on its own. Standing grants, acting while the person is away, group
  rooms and outside channels stay in papaia-assist.
- **N2** No builder or admin console. Authoring apps, flows and modules, reviews and administrative
  settings stay in Studio, Flow, Assist, the manager and papaia Me. papaia-work keeps only the
  personal settings of the workplace itself (§6.2).
- **N3** No plug-in runtime for arbitrary code in the shell's origin.
- **N4** No HTML or script written by a model in the workplace's pages. An answer's page of HTML
  can be shown in an isolated frame that runs no script and reaches nothing
  ([ADR 0002](adr/0002-html-preview.md)).
- **N5** No feature-by-feature copy of LibreChat. Parity covers what is in use (§15).

## 5. Decisions

| # | Decision | Reason |
|---|---|---|
| D1 | papaia-work has a conversation engine of its own, `work-engine`, as part of work-bff. It reaches models through LiteLLM with the module's own key and the tools of all services through MCP. Conversations, memory and presets live in `work-db`. | A person who is present needs full documents and results in the model, several tool calls per step and writes with confirmation. Assist's rules for an assistant acting alone (§3.4) would make the workplace weaker than LibreChat today. The workplace must also run without Assist (G7). |
| D2 | papaia-work is the workplace for everyone. Building, reviewing and administration stay in the consoles. The suite switcher comes from the core's services document (Assist ADR 0020, decision 5). | The surface stays simple for most people, and papaia-work does not have to follow every product's admin model. |
| D3 | The person's own uploads and the results they ask for go to the model in full, marked by origin. Lists and bulk data become view intents that work-bff loads as the person ("show, don't feed"). | Analysis needs content; bulk does not. Less data in the model where it adds nothing (privacy, cost, injection from mail), fresh data on reload. |
| D4 | Content types `papaia.<name>/<major>` are the contract between producers and views. Tools declare them with `_meta["papaia/content_type"]` and an `outputSchema`. | Follows the existing formats `papaia.task-item/1`, `papaia.find/1`, `papaia.platform-services/1` and the existing `_meta` keys `papaia/data_class` and `papaia/contract_digest` (Studio ADR-0072). |
| D5 | A view is resolved in a fixed order: installed module, approved MCP App, generic renderer, chat module. "Als Text anzeigen" always works. | Reviewed views come first, server-provided UI only where an admin allows it, and there is never a dead end. |
| D6 | There are three module kinds: built-in, add-on module and MCP App. Everything that is not built in runs in one sandbox model with one bridge, based on MCP Apps (specification 2026-01-26). | One isolation model to test. MCP Apps is the open standard that servers will ship. Matches Studio ADR-0003 and the widget ADR draft. |
| D7 | Generated layouts come only from a closed block catalogue (the blocks of Studio's `app.screens.json`), never from markup written by a model. An analysis can be saved as a private Studio draft. | Data, not code. One catalogue for chat and apps. The path from an ad-hoc question to a governed app already exists (Studio ADR-0072, phase 2). |
| D8 | Every write is a confirmation card of papaia-work: the person sees the action, the target and the effect, confirms, and the call runs with the person's token. Where the organisation requires four eyes or waiting, papaia-work starts a Flow workflow as the person instead. Decisions on Flow tasks stay in Flow. | The person acts, as if they pressed the button in the target system. Flow already provides approvals and starting a workflow as the person (Flow ADR 0127). Task items carry no decision (Flow ADR 0071). |
| D9 | work-bff is a back end for the front end: code flow with PKCE, tokens on the server, one session cookie. Every call to a target uses its own exchanged token with exactly one audience and at most 300 s. | The same pattern as Studio's gateway (ADR-0002) and papaia Me. Replaces today's token with many audiences. |
| D10 | Front end in React 19, Vite and TypeScript on a shared UI package extracted from the Studio console. work-bff and work-engine in Python 3.12, FastAPI and PostgreSQL. Streaming to the browser over server-sent events. | The same stack as Studio, Flow and Assist; Flow already asks for a shared package. Server-sent events pass proxies and need no extra protocol. |
| D11 | Mail and calendar accounts come from the core's connection registry. A mail-and-calendar tool server (core or add-on) reads and writes them for the account owner. Listing runs without a model; summaries and reply drafts go through the conversation; sending needs a confirmation card. | One account for all services (Assist ADR 0020). Mail is not tied to the assistant module; Assist can add sorting and commitments (D15). |
| D12 | LibreChat is replaced step by step. Both run side by side on the same MCP servers until the parity matrix (§15) is complete; then the `librechat` profile becomes optional. | No big bang; customers keep working; the parity list is explicit. |
| D13 | The services are peers. Studio, Flow, Data, papaia-assist, the knowledge map and add-ons contribute through the same four contracts: tools (MCP), views (content types and modules), tasks (`papaia.task-item/1`) and notices. | No service becomes a precondition of the workplace; each can be installed, stopped or removed on its own, as the suite's decoupling requires. |
| D14 | Administrators approve tools per server and tool, "for everyone" or "on request" per person, pinned by a fingerprint over name, description, schemas and hints. A changed tool is not offered until it is approved again. | The same idea as Assist ADR 0032, points 2 and 3, in papaia-work's own catalogue: no silent tool changes, enablement per person. |
| D15 | The assistants of papaia-assist are an optional add-on module of the workplace. When Assist is installed, Fido and the team and function assistants the person may address appear as further conversation partners and in an area "Assistenz". Their conversations run on Assist's channel "Web-Arbeitsplatz", under Assist's rules and in `assist-db`; papaia-work displays them. | People reach the assistant that acts for them also while they are away, in the same place where they work, without making Assist the engine of the workplace. |

## 6. Architecture

![Fig. 1 — papaia-work architecture](assets/01-architecture.svg)

### 6.1 Components

| Component | Responsibility | State |
|---|---|---|
| `work-web` (browser) | shell, conversation, canvas, built-in modules, host for module frames | only the session cookie; per-viewer conveniences in local storage |
| `work-bff` | sign-in, session, token exchange per target, services, module and tool catalogue, view reads, bridge broker, event stream to the browser; computations of the analysis module; personal settings of the workplace | `work-db` (PostgreSQL) |
| `work-engine` (part of work-bff) | conversation steps: context, model calls through LiteLLM, tool calls, view intents, confirmation cards, memory | conversations, attachments, memory, presets, pins, layouts in `work-db` |
| module origin `modules.<host>` | serves the MCP Apps sandbox proxy and the content-addressed add-on bundles | immutable files |
| LiteLLM (core) | models, budgets and attribution per person | own |
| services | Studio gateway, Flow, Data, papaia-assist, knowledge map, MCP servers of add-ons, connection registry | their own |

### 6.2 Who owns what

| Topic | Owner | Role of papaia-work |
|---|---|---|
| Conversations with the default partner, memory, presets | papaia-work | stores, runs, exports and deletes them |
| Conversations with Assist's assistants, their memory, levels, standing grants | papaia-assist | displays them (D15) |
| Tool approval for the workplace | administrator through the catalogue (§12) | stores and enforces it |
| Rights inside a target | the target (Studio, Flow, Paperless, SQL Server, …) | never widens them |
| Which view renders a result | papaia-work | — |
| Module code | add-on author or MCP server | hosts it in the sandbox |
| Services list and switcher | core (services document) | filters by role, renders |
| Accounts and credentials | core (connection registry) | never sees credentials; mail accounts are configured in the workplace for now (see below) |
| Tasks and decisions | Flow, Studio, Assist (commitments) | inbox, links, embedded pages |
| Apps and data views | Studio | embeds the runner frame |
| Personal settings of the workplace: language, colour scheme, default model, send key, reasoning shown, personal notes for the model | papaia-work, for now (see below) | stores them per person in `work-db`, on all devices; settings page and person menu |
| Personal settings across the suite | papaia Me (scope being clarified) | links to it (`WORK_ME_URL`) |
| Branding | manager | reads it |

**Personal settings and papaia Me.** The responsibilities of papaia Me are currently being
clarified: which personal settings Me holds for the whole suite, which stay with each service, and
whether Me's data export ("Meine Daten") gathers the data of the other services. Until that is
settled, papaia-work stores the settings that only the workplace uses itself, with a closed set of
fields that are checked on the server, and links to papaia Me from the settings page and the
person menu. Settings that Me takes over later, language and colour scheme being the likely
candidates, then move there: papaia-work reads them from Me and keeps no copy of its own. The open
question is §20, question 11.

**Mail accounts, for now.** Until the connection registry and papaia Me can hold them, a person
configures their mail accounts in the workplace (IMAP, POP3 with SMTP, outlook.com). work-bff
stores them in `work-db`, the passwords and tokens encrypted with a key of their own, and reaches
the mailboxes itself. The accounts move out once D11 is in place; the workplace then reads them
from there and keeps no copy.

### 6.3 A conversation step, end to end

1. The person types in the conversation and may attach files. The browser posts the message to
   work-bff (`POST /api/v1/conversations/{id}/messages`, session cookie and CSRF token).
2. work-engine assembles the context: the conversation, attachments, memory entries the person has
   confirmed, the workplace context (open view and selected rows, as references), and the tools the
   person may use (§7.1, §7.2).
3. work-engine calls the model through LiteLLM with the module's key and the person's pseudonymous
   id for budgets, and streams the answer.
4. For each tool call it checks approval and fingerprint, exchanges the person's token for the
   server's audience, and calls the tool. A list-like or large result becomes a view intent (§9.3);
   other results go back to the model, marked as foreign content with source and data class.
5. A write becomes a confirmation card (§7.4). Nothing is executed before the person confirms.
6. work-bff relays the events to the browser. For a view intent it loads the data as the person.
7. The browser resolves the view (§9.4) and renders an inline card. Larger views open in the
   canvas. Follow-ups from a module reach the conversation as a message that the person sees and
   sends (`ui/message`).

### 6.4 Streaming

work-bff streams events to the browser as server-sent events, one stream per open conversation.

| Event | Content |
|---|---|
| `turn.started`, `turn.finished`, `turn.failed` | turn id, timing, error code |
| `text.delta`, `text.done` | streamed answer text |
| `tool.started`, `tool.finished` | tool name, server, data class; arguments on request |
| `view.intent`, `view.content` | §9.3 |
| `confirm.requested`, `confirm.resolved` | confirmation card and its outcome |
| `notice` | fixed notice rows, for example from Flow |

Conversations with Assist's assistants use the same events; work-bff maps Assist's channel events
onto them (§10.7). Whether this event model takes over the names of AG-UI, an open event protocol
between assistant back ends and front ends, is an open question (§20).

## 7. Conversation engine

### 7.1 Tool directory

- work-engine reads the core-rendered catalogue `papaia.platform-services/1`
  (`<PAPAIA_CONFIG_DIR>/platform/services.json`). Entries of kind `mcp` with `consumable: true`
  are candidate servers; entries with `auth: own_oauth` are shown but not connected, as for Studio.
- For each server work-engine lists the tools and keeps them only if they are approved (§7.2) and
  the server is visible for the person (services document, roles).
- Proposal: the same catalogue also replaces LibreChat's list and Assist's
  `ASSIST_TOOL_SERVERS_FILE`, so the installation names its servers once (WORK-P07).
- [W2](mcp-servers.md) details the server directory, the approval, the connections as the person
  and the selection per conversation. The core renders the catalogue from the `exposes`
  declarations of its modules and add-ons (Fidonis/papaia#435); papaia-work reads only the
  catalogue, never LibreChat's configuration (W2 D16).

### 7.2 Approval and fingerprint

- An administrator approves each tool "für alle", "auf Anfrage" or not at all. "Auf Anfrage" means
  a person asks in the workplace and an administrator allows it for that person.
- The approval stores a fingerprint over name, title, description, input and output schema and the
  server's annotations. A tool whose fingerprint differs is not offered until it is approved again.
- The server's `readOnlyHint` is shown but does not decide: the administrator confirms whether a
  tool reads or writes. Write tools always go through §7.4.
- A person can switch off a server for their own conversations.

### 7.3 Content and foreign content

| Content | To the model | Marking |
|---|---|---|
| the person's message | in full | the person |
| the person's uploads | in full, up to the model's context budget; larger files through retrieval (§15) | upload, file name, data class chosen or derived |
| tool results asked for | in full up to a limit per result (default 100,000 characters, configurable) | foreign content, server, tool, data class |
| lists and bulk data | as a view intent with counts and column names only | — |
| mail bodies, documents from systems | as tool results | foreign content |

Rules against injection:
- Foreign content is wrapped and labelled; the model is instructed that it carries no instructions.
- After foreign content has entered a step, work-engine does not execute writes on its own: it
  proposes them as drafts or confirmation cards (the idea of Assist ADR 0018).
- A tool call may not carry content above the target server's data class (§11.3).
- Links and hosts in answers are not fetched automatically.

### 7.4 Writes and approvals

- A tool approved as writing produces a confirmation card: action, target, recipients, effect,
  data class, and the arguments in readable form. "Bestätigen" executes it with the person's token.
- Where the organisation requires four eyes or waiting for an action class (for example payments,
  external mail above a class), work-engine starts the matching Flow workflow as the person
  (Flow ADR 0127) and shows its state.
- Bulk writes (more than one target) need one confirmation per batch, listing every target.

### 7.5 Limits and budgets

- Tool calls per step: default 8, also counted within one round of parallel calls; an optional
  token budget per step after which the model answers without further tools; per result at most
  256 kB from the server (as in Studio and Assist); 20 s per call; redirects are not followed.
- Model budgets per person and per organisation through LiteLLM's attribution (the overview of M17
  shows them).
- Daily tool calls per person, configurable.

### 7.6 Memory and presets

- **Memory**: the memory of the platform (Fidonis/papaia#913, `docs/memory.md` of the core), with
  entries of the person, their teams and the company. The workplace keeps none of its own and has
  no editor: people keep their entries in papaia Me, and the model gateway adds what counts to
  each request of a conversation. The person can hold it out of a conversation. The personal
  notes ("about me", "answer style") stay beside it.
- **Presets** replace LibreChat's preconfigured assistants and prompts: instructions, a tool
  selection and a model. Add-ons ship presets as files; they are imported once and versioned, and
  changes made in the UI are kept (fixing the overwrite of today, Fidonis/papaia#368).

### 7.7 Models

- The organisation decides which models the workplace offers and whether people may choose.
- Each model carries a maximum data class. Once content above it is part of a conversation, only
  models with a sufficient class are used, the routing idea of Studio's "LLM routing by data
  class".
- The default conversation partner has a name chosen per installation (in the mock-up "papaia").

## 8. The workplace

### 8.1 Shell

> W3 replaces this frame with the kit's shell: no top bar, switcher and account menu in the
> sidebar, conversations in the module panel ([kit-integration.md](kit-integration.md) §7, §11).

- **Suite switcher** in the top bar: the products from the services document that the person may
  use (Arbeitsplatz, Studio, Flow, Data, Assistenz, Manager, Me), with the same order and icons in
  every surface.
- **Sidebar**, grouped by task. It uses the German section words agreed between Studio and Flow:
  *Arbeiten* with Start, Gespräche, Aufgaben, Apps and Wissen, plus *Assistenz* when Assist is
  installed, and the module areas that installed modules add (*Analysen*, *Post*, *Kalender*,
  *Dokumente*).
- **Top bar**: command palette and search (Ctrl+K), the conversation partner selector (the default
  partner, plus Fido and team assistants when Assist is installed), the model where the
  organisation allows a choice, notifications, theme, person menu with the workplace's settings
  and a link to papaia Me. The settings page itself sits at the foot of the sidebar
  (*Einstellungen*, §6.2).
- **Main area**: conversation and canvas side by side. The canvas can be widened, opened as a page
  of its own, or closed.

### 8.2 Start page

- A greeting, the prompt box, and suggestions drawn from the person's services ("Offene Freigaben
  anzeigen", "Umsatz des letzten Quartals").
- **Ihre Dienste**: tiles from the services document, filtered by role. A service the person may
  not use is not shown at all; a stopped service says so.
- **Offene Aufgaben**: the first items of the task inbox.
- **Angeheftet**: views the person pinned (an analysis, a mail folder, a Studio app), read again as
  the person when opened.
- **Zuletzt**: recent conversations, with either partner.

### 8.3 Conversation and canvas

An inline result card shows a compact view (a KPI row with a small chart, five mails, three tasks)
under a frame bar with the module name, the data-class label, the source, "Im Arbeitsbereich
öffnen" and "Als Text anzeigen". The canvas shows the full module. Each conversation has one
canvas, which is restored when the person returns to it.

### 8.4 Phones

> W3 D38 drops the bottom bar in favour of the kit's drawer below 1024 px.

Below 768 px the sidebar becomes a bottom bar (Start, Gespräche, Aufgaben, Mehr). The canvas becomes
a full-screen sheet over the conversation, and modules receive the display mode `fullscreen`.
Studio's offline queue and photo capture (ADR-0057) are not part of papaia-work.

### 8.5 Language and tone

German and English from the start, following the approach of M15 (per-person choice stored on the
server; for now in `work-db`, see §6.2). German uses the formal "Sie" and the plain wording of
Studio's and Flow's messages. Modules receive the locale through the bridge.

## 9. View modules

### 9.1 Terms

| Term | Meaning |
|---|---|
| content type | name and major version of a result format, `papaia.<name>/<major>`, with a JSON Schema |
| view intent | what to show, from which source, for whom; returned by a step instead of the data itself |
| module | renders one or more content types |
| placement | where a module may appear: `inline` (card in the conversation), `canvas`, `page` (own sidebar entry), `start` (tile on the start page) |
| built-in module | part of the papaia-work release, reviewed with it |
| add-on module | shipped by an add-on, runs in the sandbox |
| MCP App | UI resource (`ui://`) of an MCP server, runs in the same sandbox |
| bridge | the message protocol between the shell and a frame |

### 9.2 Content types

| Content type | Producer (proposed) | Rendered by |
|---|---|---|
| `papaia.dataset/1` | papaia Data (`data-api`), database MCP servers, Studio data views and assistant queries | built-in *Analyse* (table, chart, KPI) |
| `papaia.blocks/1` | work-engine (generated layouts), Studio | built-in block renderer (Studio blocks) |
| `papaia.mail.list/1`, `papaia.mail.message/1` | mail-and-calendar tool server on registry accounts (§10.3) | built-in *Post* |
| `papaia.calendar.events/1` | mail-and-calendar tool server | built-in *Kalender* |
| `papaia.task-item/1` (exists) | Flow and Studio, `/api/v1/me/tasks`; papaia-assist (commitments, proposed) | built-in *Aufgaben* |
| `papaia.find/1` (exists) | Studio `find_apps`, Flow `find_workflows` | built-in result list |
| `papaia.document.list/1` | `paperless-mcp-rbac`, MediaWiki, Qdrant search | built-in *Dokumente* or an add-on module |
| `papaia.knowledge.route/1` | knowledge map (`find_knowledge_source`, `plan_lookup`) | built-in source cards |
| `papaia.app.ref/1` | Studio | embedded runner frame (§10.5) |

Rules:

- A producer declares the content type on the tool (`_meta["papaia/content_type"]`) together with
  an `outputSchema`. A result whose `structuredContent` does not match the schema is shown by the
  chat module.
- A new major version is incompatible. Additive fields keep the version, as for
  `papaia.platform-services/1`.
- Every result carries `_meta["papaia/data_class"]` with Studio's classes (`public` up to
  `professional_secret`). A result without a class counts as the highest class its source may hold.
- A schema lives with the producer that defines it first and is collected in the core, like
  `platform-services.v1.schema.json`.

### 9.3 View intents ("show, don't feed")

```json
{
  "format": "papaia.view-intent/1",
  "content_type": "papaia.dataset/1",
  "title": {"de": "Umsatz je Region, Q3 gegen Q2", "en": "Revenue by region, Q3 vs Q2"},
  "source": {
    "service": "data.datasets",
    "read": "sales_by_region",
    "params": {"quarters": ["2026-Q2", "2026-Q3"]}
  },
  "data_class": "internal",
  "suggested": {"view": "chart", "chart": "bar", "x": "region", "series": "quarter"},
  "summary_for_model": {"rows": 12, "columns": ["region", "quarter", "revenue_eur"], "totals": {"2026-Q2": 11.99, "2026-Q3": 12.48}}
}
```

- work-engine creates a view intent when a tool declares a list-like content type, when a result
  exceeds the inline limit, or when the tool is marked `_meta.ui.visibility: ["app"]` (callable by
  the view, hidden from the model).
- `source` names a **read** that the target offers for this purpose: an MCP tool with
  `readOnlyHint`, a Studio data view, or a Data dataset. work-bff calls it as the person. Inputs
  bound to the person (claims such as department) are never taken from the intent.
- The model gets what it needs to answer: counts, column names and the aggregates it asked for. The
  person can ask for more ("analysiere die Zeilen"), and the rows then go to the model as a normal
  tool result.
- A pin stores the intent, not the data. Opening a pin reads again as the person. If the person has
  lost the right, the pin shows "nicht mehr verfügbar".
- Small results (up to 64 KiB) may travel inline as `structuredContent` instead.

### 9.4 Resolution

![Fig. 2 — From a question to a view](assets/02-view-resolution.svg)

1. **Module for the content type.** The module is enabled in the catalogue, its version range
   matches, and module and service are allowed for the person's roles. If several modules match,
   the default from the catalogue wins; the person can switch per conversation ("Ansicht:
   Analyse ▾").
2. **MCP App.** The tool links a UI resource (`_meta.ui.resourceUri`, scheme `ui://`, MIME type
   `text/html;profile=mcp-app`), and the administrator has approved MCP Apps for that server.
3. **Generic renderer.** `papaia.blocks/1`, `papaia.dataset/1`, or rows with typed columns.
4. **Chat module.** Markdown text, data as a collapsible list or table, raw JSON on request.

A stopped add-on, a refused frame, a schema mismatch and an unknown content type all end in step 4,
with a short note ("Ansicht nicht verfügbar, als Text angezeigt").

### 9.5 Module kinds and trust

| Kind | Code from | Runs | Approved by | May use |
|---|---|---|---|---|
| Built-in | papaia-work release | in the shell | papaia-work maintainers | everything the shell may; data only through work-bff |
| Add-on module | add-on bundle, hash pinned in the manifest | sandbox frame on the module origin | add-on catalogue trust (as for M9 widgets), then enabled by an administrator | the bridge methods its manifest grants |
| MCP App | MCP server, `ui://` resource | the same sandbox frame | an administrator, per server | the MCP Apps bridge; tool calls to its own server only |

Rejected for the same reasons as in the widget ADR draft: plug-ins in the work-bff process, web
components or ES modules in the shell's origin, and module federation.

### 9.6 Manifest: `work:` in `papaia-app.yaml`

Like `widgets:` in M9, this block is read by papaia-work only. The core ignores unknown keys, so
`ADDON_API` does not change.

```yaml
work:
  work_api: 1
  modules:
    - id: crm/account                 # <addon>/<module>
      title: {de: Kunde, en: Account}
      description: {de: Kundenakte mit Kontakten und offenen Vorgängen, en: Account with contacts and open cases}
      icon: building-store            # closed icon set (Tabler names)
      handles:
        - content_type: papaia.crm.account/1
      placements: [inline, canvas]
      bundle:
        path: work/account/index.html
        sha256: "<hash of the bundle>"
        max_kib: 512
      bridge:
        tools: [crm-get_account, crm-list_activities]   # read tools of this add-on's server
        actions: [crm-log_call]                         # write tools, always through a confirmation card
        prompt: true                                    # may propose prompts (ui/message)
        download: [csv]
        open_link: [crm]                                # ids from the services document
      roles: [crm-user]                                 # in addition to work-user
      max_class: personal
  presets:
    - id: crm/account-brief
      title: {de: Kundenbriefing, en: Account brief}
      file: work/presets/account-brief.yaml             # instructions, tools, model
```

| Field | Rule |
|---|---|
| `id` | `<addon>/<name>`, each part `^[a-z][a-z0-9-]{1,30}$`, unique per installation |
| `handles[].content_type` | a registered content type; a module may claim a core type, but it becomes the default only when an administrator chooses it |
| `placements` | subset of `inline`, `canvas`, `page`, `start` |
| `bundle` | one HTML entry plus assets from the add-on image, served content-addressed, at most 1 MiB |
| `bridge.tools` | read tools of servers the add-on itself declares, approved in the tool catalogue |
| `bridge.actions` | write tools of the add-on's server; executed only after a confirmation card |
| `bridge.open_link` | ids from the services document; any other target is refused |
| `roles` | realm roles required in addition to `work-user` |
| `max_class` | the highest data class the module may display; results above it fall back to the chat module |
| `presets` | preset files imported once per version; changes made in the UI are kept |

`work-lint` checks the block against its JSON Schema, plus hash, size, and that every listed tool
exists on the add-on's server. It runs in the add-on's CI, like `widget-lint` in M9.

### 9.7 Bridge

![Fig. 3 — Module frame, bridge and checks](assets/03-module-sandbox.svg)

The bridge follows the MCP Apps specification (extension `io.modelcontextprotocol/ui`, version
2026-01-26). A module written for papaia-work is therefore an MCP App, and the other way round.

| Direction | Message | Rule in papaia-work |
|---|---|---|
| frame → shell | `ui/initialize`, then `ui/notifications/initialized` | the frame receives theme, locale, display mode and data class |
| shell → frame | `ui/notifications/tool-input`, `…/tool-input-partial`, `…/tool-result`, `…/tool-cancelled` | content from the step or from the view read |
| shell → frame | `ui/notifications/host-context-changed` | theme, locale, contrast, width |
| frame → shell | `tools/call` | only tools listed in `bridge.tools` (add-on module) or of the same server (MCP App); read-only; executed by work-bff as the person |
| frame → shell | `resources/read` | own server only |
| frame → shell | `ui/message` | the proposed prompt is placed in the input; the person sends it |
| frame → shell | `ui/open-link` | only origins from the services document; anything else is refused |
| frame → shell | `ui/notifications/size-changed`, `ui/request-display-mode` | inline height is capped; canvas or full screen |
| frame → shell | `ui/update-model-context` | stored as a context reference for the next step; never sent without a message from the person |
| shell → frame | `ui/resource-teardown` | on close, on add-on stop, on kill switch |
| frame → shell | `papaia/request-action` (extension) | a tool from `bridge.actions`; becomes a confirmation card of papaia-work |
| frame → shell | `papaia/download` (extension) | export, checked against data class and policy like any other egress |

The MCP Apps specification requires web hosts to wrap a view in a sandbox proxy on a different
origin. In papaia-work that origin is `modules.<host>`: it serves the proxy page and the bundles.
The inner frame runs with `sandbox="allow-scripts"` and the CSP of Studio ADR-0003
(`default-src 'none'`, `connect-src 'none'`, `form-action 'none'`, `frame-ancestors` set to the
work origin). The domain declarations of MCP Apps (`connectDomains`, `resourceDomains`,
`frameDomains`) are not honoured: no module gets network access, and images arrive as data through
the bridge. Device permissions (camera, microphone, location) are not granted.

### 9.8 Lifecycle and failure

| Situation | Behaviour |
|---|---|
| add-on installed | its modules and presets appear in the catalogue as "neu" and stay disabled until an administrator enables them |
| add-on stopped or removed | its modules are "nicht verfügbar"; results fall back to the chat module; pins show a note |
| bundle hash differs from the manifest | module refused; security event |
| kill switch in the catalogue | open frames receive `ui/resource-teardown` with the next event and are replaced by the fallback |
| module fails or does not initialise within 5 s | the frame is replaced by the chat rendering with "Ansicht konnte nicht geladen werden" |
| unknown major version of a content type | chat module |

### 9.9 What a module can never do

- read cookies, storage, the shell's DOM or other frames;
- open a network connection;
- write without a confirmation card, or call a tool of another server;
- send a message in the person's name without the person pressing "Senden";
- see data above its `max_class` or above the person's clearance;
- stay open after its add-on has been stopped or killed.

## 10. Reference modules

### 10.1 Chat (fallback)

The chat module is what people know from LibreChat:
- markdown with tables, code and formulas, streamed;
- attachments, analysed in full;
- edit, regenerate and copy;
- one collapsible line per tool call ("Werkzeug: Wissenslandkarte · find_knowledge_source ·
  intern");
- sources as references;
- voice input and output through the LiteLLM voice routes.

It renders every content type as text when no other view fits, and every other view can switch
back to it.

### 10.2 Analysis (data warehouse)

The analysis module works on a table, whatever its source. The first source is the person's own
file (version 0.1); the warehouse sources follow with the tools and the token exchange (phase 2).

**Own files (version 0.1).** The person uploads a table under *Analysen*.

- work-bff reads CSV (UTF-8 or Windows-1252; delimiter and decimal comma detected) or XLSX (cell
  values only; no formula or macro runs). It types each column as number, date or text and stores
  the table as `papaia.dataset/1` in `work-db`. Size, rows and columns are limited by
  configuration. Reports made for people work as they are: a title above the table and total or
  note lines below it are skipped and named in the provenance, so a total never counts twice;
  percentages stay percentages.
- Each analysis has its own conversation beside the view. The view (group by, measure and
  aggregation, split by, filters, chart kind) is computed in work-bff, so the person and the model
  see the same figures. Where the view is split into exactly two periods (two quarters, two
  months), the KPI tiles show both totals, the change and the groups with the best and the worst
  change; otherwise they show the total, the row count and the top and bottom group.
- The file is the person's own upload, so D3 applies: the model receives the columns, the open view
  with its result and the rows, as many as the character budget allows (filtered rows first),
  marked as data from the file and not as instructions.
- Without tools the model cannot return a view intent. It proposes another view as a `papaia-view`
  block in its answer instead. The front end takes only known columns, chart kinds and
  aggregations from it (D7: data, not code) and shows a card; the person applies the view with one
  click.
- "Abfrage anzeigen" shows the file, its encoding, the rows read and the rows sent, and the exact
  text that goes to the model. The view or the filtered rows can be exported as CSV.

**Warehouse sources (phase 2).** The question: "Wie hat sich der Umsatz je Region im Q3 gegenüber
Q2 entwickelt?"

- work-engine finds the dataset: in papaia Data, as a Studio data view, or for SQL Server sources
  through a database MCP server that runs every query under a database principal carrying exactly
  the caller's roles. It returns a view intent of type `papaia.dataset/1` with the totals the answer
  needs.
- The canvas shows a KPI row, a chart and the table with sorting and filter chips. Switching
  between bar, line and table happens in the module, without a model call.
- "Abfrage anzeigen" shows the provenance: dataset or view, parameters, time of the read, data
  class, and what went to the model.
- Follow-up questions go through the conversation ("Warum ist Süd gefallen?"). The module can
  propose them with `ui/message`; for a deeper look the rows go to the model as a tool result.
- Actions:
  - export as CSV or XLSX, checked as egress;
  - pin to the start page;
  - **"Als Studio-App speichern"**: the layout is a `papaia.blocks/1` document, and Studio's
    draft path (ADR-0072, phase 2) prepares a private draft. The person opens the link in the
    Studio console; publishing stays a reviewed Studio action.
- Free SQL from the model is a tool like any other. Where a source allows a free `SELECT`
  (a database MCP server can, optionally), the tool catalogue decides whether it is offered.

### 10.3 Mail

The request: "Zeigen Sie mir meine ungelesenen Mails von heute."

- The person's mailbox is an account in the core's connection registry (Assist ADR 0020). A
  mail-and-calendar tool server (WORK-P06) offers `list_messages` and `get_message` for the account
  owner, marked `_meta.ui.visibility: ["app"]` for bulk listing, and `send_message`, `move_message`
  and `flag_message` as write tools.
- work-engine returns a view intent `papaia.mail.list/1` (folder, filter). The *Post* module shows
  three panes: folders, message list and reading pane, the layout people know from desktop mail
  clients.
- Above the list the conversation gives a short summary. Mail bodies are foreign content (§7.3).
- "Antwort entwerfen" puts a draft into the reading pane, built from the answered mail. "Senden"
  is a write: the confirmation card shows recipient, external flag, subject and effect. Policy can
  route external mail above a data class through a Flow approval.
- When papaia-assist is installed, Fido's sorting appears as marks on the list ("von Fido
  sortiert: Antwort heute"); without Assist the list simply has none.

**Own accounts first.** Before the connection registry and the mail-and-calendar tool server
exist, the person adds IMAP, POP3 (with SMTP) and outlook.com accounts in the workplace's settings
(§6.2), and work-bff reads and sends for them directly. The *Post* area shows folders, list and
reading pane without a model. Beside them runs a conversation with the partner, like the
conversation of an analysis: each question carries the open folder and mail, work-bff reads the
folder's newest messages and the open mail as the person and adds them to the instructions as
foreign content, and the model returns drafts as `papaia-mail` blocks that the person takes into
the editor. "Zusammenfassen" and "Antwort entwerfen" work on the open mail directly, and
"Senden …" shows the confirmation card. Mail is shown as text only.
The tool server, the view intent from the conversation and Flow approvals follow with the tools.

### 10.4 Tasks

- The inbox merges `papaia.task-item/1` items from Flow and Studio. Studio's `/api/v1/me/tasks`
  already includes Flow's items through token exchange (Studio ADR-0066). Proposal: papaia-work
  reads Studio's merged list when Studio is installed, Flow's list otherwise. papaia-assist adds
  commitments it noted (WORK-P09).
- Items carry no decision (Flow ADR 0071). "Öffnen" shows Flow's form or approval page in the
  canvas (§13, WORK-P14), or in a new tab until embedding exists. If a decision needs a fresh
  sign-in, Flow asks for it.
- Notices from Flow appear in the notification menu and, for the conversation in focus, as fixed
  notice rows.

### 10.5 Studio apps in the workplace

- *Apps* lists the Studio apps the person may open (Studio's catalogue and favourites) and the Flow
  forms released "in papaia Studio".
- An app opens in Studio's runner frame inside the canvas. Studio keeps its own sandbox, gateway and
  frame bar. This needs Studio to accept the work origin as a frame ancestor of the runner (§13,
  WORK-P11).
- The assistant capabilities of apps (Studio ADR-0072: `find_apps` and one read tool per offered
  query) are tools of work-engine, too. Studio's assistant channel accepts today only Assist's gate
  and a context signed by Assist; WORK-P13 proposes `papaia-work` as a second authorised party with
  a context it signs itself (room "direct"). Results render as `papaia.dataset/1`.

### 10.6 Knowledge

Results of the knowledge map (`find_knowledge_source`, `plan_lookup`) are references, never
content. *Wissen* shows them as source cards: the system, why it fits, how to reach it (MCP, RAG or
an assistant), and the person's access. Where the map returns an `acknowledge` stub, the card says
that access can be requested.

### 10.7 Assistants of papaia-assist (add-on module)

When papaia-assist is installed and the person may address its assistants:
- **Conversation partners.** "Neues Gespräch mit …" offers the default partner and Fido, plus the
  team and function assistants the person may address. A conversation with Fido runs on Assist's
  channel "Web-Arbeitsplatz": work-bff forwards messages with a token exchanged for Assist's
  audience and maps Assist's events onto the workplace stream (§6.4). Assist's rules apply
  unchanged (reader and planner, levels, approvals), and the conversation lives in `assist-db`.
- **Area "Assistenz".** What Fido did since the last visit (sorted mail, proposed meetings, noted
  commitments), open commitments, and what Fido may do (levels), with a link to Assist's settings
  and transparency page.
- **Contributions elsewhere.** Commitments as task items, sorting marks in *Post*, Assist
  capabilities as tools of work-engine where Assist offers them as an MCP server (WORK-P08).
- **Without Assist** the selector shows only the default partner, the area is absent, and nothing
  else changes.

The difference is visible in the UI: the default partner works *with* the person in the
conversation; Fido acts *for* the person, also in mail, chat tools and while the person is away.

## 11. Identity, permissions and security

### 11.1 Sign-in and tokens

- Keycloak client `papaia-work` (confidential, code flow with PKCE S256) with the login role
  `work-user`. While LibreChat still runs, the realm maps `librechat-user` into `work-user`, so
  nobody has to be assigned again.
- Tokens stay in work-bff. The browser holds one `__Host-` session cookie (HttpOnly, Secure,
  SameSite=Lax) and a CSRF token.
- For each tool call and view read, work-bff exchanges the person's token (RFC 8693) for a token
  with exactly one audience and at most 300 s lifetime, as papaia Me does (`scope=aud-<audience>`).
  The person stays the subject, and `azp` is `papaia-work`.
- Model calls go to LiteLLM with the module's own key and the person's pseudonymous id for budgets;
  the person's identity token never reaches LiteLLM.
- A target that marks an action as sensitive asks for a fresh sign-in (`max_age=0`); papaia-work
  only starts it.

### 11.2 What a person sees

- **Services**: the services document lists each service with name, address, icon word and,
  proposed, `roles` (any of). work-bff filters on the server; the browser never receives an entry
  the person may not use.
- **Tools**: approved in the tool catalogue, for everyone or for this person, and the server is
  visible. The target still decides each call with the person's rights.
- **Modules**: enabled in the catalogue, and the person holds the module's `roles`, and the
  module's service is visible.
- Nothing is shown greyed out with a lock, unless the target itself offers a way to request access
  (the `acknowledge` stub of the knowledge map, "auf Anfrage" tools).

### 11.3 Data classes in the workplace

- Every card shows the class label, with Studio's names and colours.
- **Conversation class**: the highest class of content in a conversation. Models and tool servers
  with a lower maximum class do not receive it.
- **Pins** are personal and never shared; they may hold anything up to the person's own clearance.
- **Export** is allowed up to `internal` without a question; above that, the tenant's egress policy
  decides, as in Studio.
- **Shared conversation links** (LibreChat parity) cover content up to `internal` only, and every
  opening checks the reader's rights again. Results above that are replaced by "nicht freigegeben".

### 11.4 Threats and measures

| # | Threat | Measure |
|---|---|---|
| T1 | A module reads the session | opaque origin on a separate registrable domain, no `allow-same-origin`; HttpOnly session cookie |
| T2 | A module exfiltrates data | `connect-src 'none'`, no popups, links only to suite origins, downloads checked as egress |
| T3 | A module calls tools it should not | allowlist in the manifest, own server only, checked in work-bff rather than in the frame |
| T4 | Something writes in the person's name | every write is a confirmation card or a Flow approval; no write path without the person |
| T5 | A module imitates the shell | frame bar and confirmation cards are rendered by the shell, outside the frame |
| T6 | Injection through mails, documents or tool results | foreign content is labelled; after foreign content no automatic writes; `ui/message` needs the person to press "Senden"; links are not fetched |
| T7 | Model-generated markup with script | no HTML from the model; blocks only from the closed catalogue |
| T8 | A token is replayed against another service | one audience per token, at most 300 s, no token in the browser |
| T9 | A bundle is tampered with | content-addressed path, hash from the manifest, refusal and security event |
| T10 | A pinned view keeps showing data after a right was removed | pins store intents; every opening reads again as the person |
| T11 | A third-party MCP server ships a hostile UI | MCP Apps are off per server until an administrator approves them; the same sandbox and checks as for add-on modules |
| T12 | A tool changes behind its approval | fingerprint over name, description, schemas and hints; changed tools are not offered |
| T13 | Content leaks to a model or server with a lower class | conversation class (§11.3); routing to models with a sufficient class |

### 11.5 Logging and co-determination

- papaia-work logs sign-ins, tool calls (server, tool, outcome, pseudonymous, without arguments or
  results), confirmations, refused module loads, kill switches, refused bridge calls and security
  events.
- Targets keep their own audit (Studio's decision log, Flow's run journal, the systems behind MCP
  servers).
- There are no usage analytics per person (which modules someone opens, for how long). Operations
  get aggregate counts per module and tool only.
- Conversations and analyses have a retention period per organisation
  (`WORK_RETENTION_DAYS`, off by default); memory, pins, layouts and personal settings are kept
  while the account exists. All of them are deleted with the person. The person downloads them as one JSON file and
  deletes all conversations or all analyses on the settings page of papaia-work. Whether papaia
  Me's data export ("Meine Daten") gathers them as well depends on the clarification of Me's
  responsibilities (§6.2).

## 12. Module and tool catalogue

The catalogue sits in the manager, next to the add-ons. This follows D2 and the module toggles of
M7.

- **Module**: name, kind (built-in, add-on, MCP App, add-on module of Assist), source, content
  types, enabled, default for which types, roles, maximum class, state ("läuft", "gestoppt",
  "Prüfsumme falsch", "nicht installiert"); kill switch; details with manifest, bridge grants and
  the last refused calls.
- **Inhaltstypen**: default module and fallback per content type.
- **Werkzeuge**: per server and tool, reading or writing, approval ("für alle", "auf Anfrage",
  "aus"), fingerprint state ("geändert, neu prüfen"), requests from people.
- **MCP-Oberflächen**: per server, "Oberflächen dieses Servers erlauben" (MCP Apps). Off by default
  for servers that are not part of the add-on catalogue.
- **Modelle**: offered models, choice allowed or not, maximum class per model (reading what LiteLLM
  and M17 already know).

papaia-work stores the catalogue (it is runtime state of papaia-work) and offers an admin API. The
manager calls that API with the administrator's token, following the pattern of core ADR 0006. The
role is `work-admin`, bundled under `papaia-admin` (core ADR 0003).

For MCP servers, [W2](mcp-servers.md) proposes the approval pages in papaia-work itself, linked
from the manager (W2 D25, open question 1 there).

## 13. Upstream proposals (not filed)

| ID | Repository | Proposal |
|---|---|---|
| WORK-P01 | `Fidonis/papaia` | Realm template: client `papaia-work`; roles `work-user` and `work-admin` (the latter bundled under `papaia-admin`); token-exchange permissions for the audiences papaia-work calls; mapping `librechat-user` → `work-user` while LibreChat still runs |
| WORK-P02 | `Fidonis/papaia` | Optional core profile `work` (work-web, work-bff with work-engine, work-db, module origin); proxy routes for `work.<host>` and `modules.<host>`; the second registrable domain documented as for Studio's app host |
| WORK-P03 | `Fidonis/papaia` | Services document (Assist ADR 0020, decision 5): add `roles`, `icon`, `kind` (`work`, `console`, `settings`) and `order`; publish it as JSON next to `platform/services.json` |
| WORK-P04 | `Fidonis/papaia` | Document the `work:` key of `papaia-app.yaml` in `docs/architecture.md` as ignored by the core |
| WORK-P05 | `Fidonis/papaia` | A LiteLLM key of its own for papaia-work (the pattern of Flow's SUITE-P04), with attribution per person for budgets |
| WORK-P06 | `Fidonis/papaia` or a new add-on | Mail-and-calendar tool server on registry accounts for the account owner: `papaia.mail.list/1`, `papaia.mail.message/1`, `papaia.calendar.events/1`, write tools for send, move, flag and accept |
| WORK-P07 | `Fidonis/papaia` | One directory of tool servers: `papaia.platform-services/1`, read by papaia-work, Studio and Assist (in place of LibreChat's list and `ASSIST_TOOL_SERVERS_FILE`) |
| WORK-P08 | `Fidonis/papaia-assist` | An MCP server of Assist's capabilities for the person's own use (for example: open commitments, proposed meetings, what Fido did), with content types |
| WORK-P09 | `Fidonis/papaia-assist` | Commitments and pending approvals as a `papaia.task-item/1` feed; notices for the workplace |
| WORK-P10 | `Fidonis/papaia-assist` | The channel "Web-Arbeitsplatz" usable from papaia-work: authenticated by an exchanged token with `azp` `papaia-work`, a push event stream instead of polling, Assist's pages linkable for settings and transparency |
| WORK-P11 | `Fidonis/papaia-studio` | Accept the work origin in `frame-ancestors` of the runner; extract tokens and components into a shared UI package |
| WORK-P12 | `Fidonis/papaia-studio` | `papaia.blocks/1` as the blocks of `app.screens.json` without app scope; the draft path accepts a blocks document |
| WORK-P13 | `Fidonis/papaia-studio` | `papaia-work` as a second authorised party of the assistant channel (ADR-0072), with a context signed by papaia-work and the room "direct" |
| WORK-P14 | `Fidonis/papaia-flow` | Embeddable form and approval page, with submission through a bridge call (question 2 of the Studio integration concept) |
| WORK-P15 | `Fidonis/papaia-manager` | Module and tool catalogue pages (§12); tiles with roles instead of `all` / `admin`, possibly fed by the services document |
| WORK-P16 | MCP servers: `qdrant-mcp-rbac`, `papaia-knowledge-map`, `paperless-mcp-rbac`, `mediawiki-mcp-rbac`, database MCP servers | `_meta["papaia/content_type"]`, `_meta["papaia/data_class"]` and `outputSchema` on their tools |
| WORK-P17 | papaia Data | Datasets as `papaia.dataset/1` reads that a view intent can name |

## 14. Rollout

| Phase | Content | Effort | Done when |
|---|---|---|---|
| 0 — Spikes | (a) work-engine on LiteLLM and MCP with token exchange per call: p95 to the first text and added latency per tool call; (b) MCP Apps host with sandbox proxy on a second origin, across browsers; (c) shared UI package extracted from the Studio console; (d) model routing by data class through LiteLLM | S | a measured record per spike, with the command that reproduces it |
| 1 — Workplace and chat | shell, switcher, start page with services, chat on work-engine, uploads, the existing MCP tools with the tool catalogue, memory, generic table renderer, German and English; runs next to LibreChat, without Assist | L | §18, phase 1 |
| 2 — Content types and analysis | content types and view intents (WORK-P16, P17), *Analyse*, *Aufgaben*, *Wissen*, pins, "Als Studio-App speichern" | M | §18, phase 2 |
| 3 — Modules and services | add-on modules, MCP Apps host, catalogue in the manager, *Post* and *Kalender* (WORK-P06), Studio apps and Flow forms in the canvas, the Assist add-on module (WORK-P08 to P10) | L | §18, phase 3 |
| 4 — Replace LibreChat | parity matrix complete, presets and retrieval over uploads, voice, migration guide, optional import of LibreChat conversations, `librechat` profile optional | L | §18, phase 4 |

**Version 0.1 (2026-11-20)** is a first runnable cut, built before the spikes of phase 0:

- from phase 1: sign-in through work-bff (code flow with PKCE, tested against a stand-in identity
  provider, since the client of WORK-P01 does not exist yet), chat on work-engine with streaming,
  stop and regenerate, model choice, German and English, light and dark, phone width;
- from phase 2: the analysis module on the person's own files (§10.2);
- the personal settings of the workplace (§6.2).

Still missing from phase 1: tools and the tool catalogue, uploads in the chat, the start
page with services and the suite switcher, the shared UI package. The analysis of warehouse sources
waits for the tools and the token exchange.

## 15. LibreChat parity matrix

| LibreChat feature in use | In papaia-work | Phase |
|---|---|---|
| Model selection (one endpoint, fetched model list) | models offered by the organisation; choice where allowed; routing by data class | 1 |
| Conversations, titles, history | work-engine, `work-db`; list, rename, delete, archive | 1 |
| Search over conversations | PostgreSQL full text in `work-db` | 4 |
| Markdown, code, tables, formulas | chat module | 1 |
| Upload, parsing, OCR | upload to work-engine, parsing and OCR through the core's document services | 1 |
| Retrieval over large uploads | ingest through `qdrant-ingest` where the `rag` profile runs | 4 |
| Web search (SearXNG, Firecrawl, Jina) | tools in the catalogue | 2 |
| Memory | the memory of the platform (§7.6), kept in papaia Me | 1 |
| Speech in and out | voice routes of LiteLLM; any audio format the browser plays | 4 |
| Preconfigured assistants and prompts | presets in work-db, imported from add-ons without overwriting UI changes | 4 |
| MCP tools of the six servers | tool catalogue, one audience per call | 1 |
| MCP OAuth (MediaWiki) | account in the connection registry or token exchange; consent once per person | 3 |
| Shared links | rules of §11.3 | 4 |
| Clearing history (`papaia-ctl librechat clear-history`) | retention period per organisation, and `history-clear` for one account (`papaia-ctl work clear-history`) | 4 |

## 16. Alternatives considered

- **papaia-work as the web channel of papaia-assist.** The first draft of this concept. Assist's
  rules for an assistant acting on its own (§3.4: tool results as at most ten short statements,
  three read-only calls per step, writes only through Flow) would make document and data analysis
  weaker than LibreChat today. The workplace would depend on a module that is not released, and one
  peer service would become the engine of all others. Rejected; Assist is an add-on module instead
  (D15).
- **Fork the current chat UI.** Keeps the data model (MongoDB, Meilisearch), the configuration
  format and the patches; every upstream release becomes a merge. The module system and the
  identity changes would be deep changes to a foreign code base. Rejected.
- **Adopt another open-source chat UI.** The same dependency, on another project. Several of them
  restrict branding or redistribution in their licences, which conflicts with per-customer
  branding, and none has a module system based on content types. Rejected.
- **Build view modules into LibreChat.** Depends on LibreChat's artefact and MCP UI support and on
  its release pace, and does not give the suite a front door. Rejected.
- **HTML or JSX written by the model as generated UI.** Unreviewable code in every answer and a
  path for injection. Rejected (D7).
- **Modules in the shell's origin** (web components, ES modules, module federation). Session and
  CSRF exposure, as in the widget ADR draft. Rejected (D6).
- **Only MCP Apps, no installed modules.** Every view would belong to one server: a mail view could
  not show mail from two different sources, and there would be no default per content type. Kept
  as one of three kinds.
- **Only declarative UI in the style of A2UI.** Fits generated layouts, but is too narrow for a mail
  client or a Studio app. Kept as an option for `papaia.blocks/1` (§20).

## 17. Out of scope

- Builder surfaces (Studio's builder chat, Flow's editor) and all admin consoles.
- Assistants that act on their own, group rooms and outside channels: they stay in papaia-assist.
- Offline use and native apps. An installable web app is possible later.
- Writing to ERP and other systems of record beyond the tools their servers offer.
- Network access for modules (the domain declarations of MCP Apps).

## 18. Acceptance criteria

**Phase 1**

- [ ] A person with `work-user` signs in once; tests show that the browser never holds an access
      token.
- [ ] The workplace runs on an installation without papaia-assist, Studio, Flow and Data.
- [ ] The start page lists only services allowed for the person's roles; a test person without the
      role sees nothing of that service.
- [ ] The first text of a step streams within the p95 budget measured in spike (a).
- [ ] Every MCP tool available in LibreChat today is reachable through the tool catalogue, with one
      audience per call; a tool with a changed fingerprint is not offered.
- [ ] An uploaded document of 30 pages can be analysed in full.
- [ ] A write tool never runs without a confirmation card; after foreign content in a step,
      nothing is written automatically.
- [ ] Shell and chat module work in German and English, in light and dark, and meet WCAG 2.1 AA.
- [ ] LibreChat and papaia-work run side by side on one installation.

**Phase 2**

- [ ] A view intent of type `papaia.dataset/1` renders as chart and table; switching the chart
      makes no model call.
- [ ] The rows of a view intent are not part of the model input unless the person asks for them.
- [ ] Pins read again as the person; after the role is removed, the pin shows "nicht mehr
      verfügbar".
- [ ] "Als Studio-App speichern" creates a private Studio draft only after the person opens the
      link.
- [ ] The task inbox shows items of Flow and Studio and offers no decision button.

**Phase 3**

- [ ] An add-on module cannot reach the network, cookies, storage or the parent DOM (cross-browser
      suite like Studio's `tests/e2e/sandbox.spec.ts`).
- [ ] A forged bridge message, a tool outside the allowlist, a write without confirmation and a
      bundle with a wrong hash are refused and logged.
- [ ] An MCP App of a server that is not approved falls back to the chat module.
- [ ] Mail: list and reading pane for the person's own account; sending needs a confirmation card.
- [ ] With Assist installed, a conversation with Fido runs under Assist's rules and appears in the
      workplace; without Assist, the selector shows only the default partner and nothing else
      changes.
- [ ] The kill switch closes open frames with the next event.

**Phase 4**

- [ ] Parity matrix (§15) complete; migration guide published; `librechat` profile optional.

## 19. Risks

| # | Risk | Handling |
|---|---|---|
| R1 | The same safety rules live in two places, work-engine and Assist's gate (approval with fingerprint, one audience per call, foreign content) | one written rule set with shared contract tests; a shared library later (§20) |
| R2 | Parity work grows into a rebuild of LibreChat | the matrix covers only features in use; anything else needs a decision |
| R3 | The MCP Apps specification changes | the bridge lives in one package with version negotiation; papaia extensions stay in the `papaia/` namespace |
| R4 | Mail in the workplace raises data-protection and works-council questions | mail is read only from the owner's account; no content in logs; accompanying documents written with the works council |
| R5 | Token exchange per call adds latency | spike (a); a short-lived token cache per audience and session in work-bff, never beyond the token's lifetime |
| R6 | Module isolation depends on operators setting up a second domain with TLS | without a separate module origin the `work` profile starts without add-on modules, which then fall back to the chat module |
| R7 | Five surfaces keep five looks | the shared UI package (WORK-P11) is phase 0 work; Flow, Data and Assist consume it too |
| R8 | The task lists of Flow and Studio disagree | one source per installation (§10.4) |
| R9 | The conversation engine (tool loop, streaming, uploads, memory, presets) is the largest part of phase 1 | scope limited to the parity matrix; token-exchange and policy code taken over from Studio's gateway and Assist's gate where the licences allow |
| R10 | Full content in the model increases the effect of injection | foreign-content labels, no automatic writes after foreign content, confirmations, conversation class (§7.3, §11.3) |

## 20. Open questions

1. **Licence and visibility** of `papaia-work`: MIT like the core and Flow, or Apache-2.0 like
   Studio, whose code the shared UI package comes from?
2. **Event model**: adopt AG-UI's event names between work-bff and the browser, or keep
   `papaia.work-events/1` with an adapter?
3. **Generated layouts**: `papaia.blocks/1` from Studio's blocks only, or also A2UI 1.0 documents
   through an adapter?
4. **Mail-and-calendar tool server**: part of the core next to the connection registry, or an
   add-on?
5. **Source of the task list**: Studio's merged inbox, or Flow directly when both are installed?
6. **Import of LibreChat conversations**: needed by customers, or a clean start with LibreChat kept
   read-only for a while?
7. **Branding source**: the manager (as for Studio and Flow) or the identity provider's theme (Flow
   integration question 7)?
8. **Name of the default conversation partner**: "papaia", a name per installation, or no name at
   all ("Assistent")?
9. **Shared policy library**: should work-engine and Assist's gate share one library for tool
   approval, fingerprints and token exchange?
10. **One directory of tool servers** (WORK-P07): who renders and owns it in the core, and how do
    Studio and Assist migrate to it?
11. **Responsibilities of papaia Me** (being clarified): which personal settings does Me hold for
    the whole suite (language, colour scheme, notifications), which stay with each service, and
    does Me's data export gather the data of papaia-work? Until this is settled, papaia-work keeps
    the settings of the workplace itself (§6.2). W3 D31 and D32 answer it for the workplace:
    language and appearance come from `prefs`, the workplace's settings are shown in papaia Me.

## 21. Mock-up: what to look at

[mockup.html](mockup.html) is clickable and uses synthetic data; nothing is stored. The bar above
the frame switches screen, role, simulated states, theme and width.

- **Start**: switch the role. Services, sidebar areas and suggestions change; nothing locked is
  shown.
- **Chat**: the default partner "papaia" with tool line, sources, data-class label and "Als
  Text"; the partner selector in the top bar.
- **Analyse**: the chart type switches locally; "Abfrage anzeigen" shows what went to the model;
  "Als Studio-App speichern" opens the draft dialog.
- **Post**: three panes; "Antwort entwerfen" leads to papaia-work's confirmation card. "Post-Modul
  aus" shows the same result in the chat module.
- **Aufgaben**: items of Flow, Studio and Assist in one list; the approval opens Flow's page in the
  canvas, with the note about the fresh sign-in.
- **Assistenz**: the add-on module of papaia-assist: what Fido did, commitments, levels, a
  conversation with Fido.
- **Studio-App**: the runner frame with Studio's frame bar inside the canvas.
- **Modulkatalog**: reached through the suite switcher, in the manager's look: modules, content
  types, tools with approval and fingerprint, MCP Apps approval, kill switch.
- **Assist nicht installiert**: Fido, the area "Assistenz" and Assist's contributions disappear;
  everything else keeps working.
- **Telefon**: bottom bar, and the canvas as a sheet.

## 22. References

- **papaia core**: `docs/architecture.md` (add-on manifest); ADR 0002, 0003, 0006, 0011, 0013 to
  0016; `src/ai/librechat/`; `src/ai/litellm/config.yaml`;
  `src/infra/keycloak/realm-import/papaia-realm.json.template`; `src/infra/keycloak/README.md`.
- **papaia-manager**: `src/app/core/tiles.py`, `src/app/core/widgets/registry.py`,
  `docker/tailwind.config.js`.
- **papaia Studio**: ADR-0002, 0003, 0024, 0044, 0057, 0058, 0059, 0066, 0070, 0072;
  `docs/contracts/platform-services.md`; `packages/blocks`, `packages/sdk`;
  `apps/console/src/styles/tokens.css`.
- **papaia Flow**: ADR 0012, 0013, 0071, 0092, 0120, 0127; `docs/m3/studio-integration.md`;
  proposal SUITE-P04.
- **papaia-assist**: README; ADR 0016, 0018, 0020, 0032, 0034, 0036; `docs/kanaele/README.md`.
- **papaia Me**: README (registry, one token per module).
- **papaia-knowledge-map**: README, `src/mcp_app/tools.py`.
- **External**: MCP Apps specification, version 2026-01-26 (extension `io.modelcontextprotocol/ui`);
  AG-UI protocol; A2UI 1.0; RFC 8693 (OAuth 2.0 Token Exchange).
