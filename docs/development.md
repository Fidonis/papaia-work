# papaia-work — project context

This document provides structural and architectural context for contributors and automated tooling working in this repository.

---

## What this project does

papaia-work is the workplace of the papAIa platform: one place where people work with models and, later, with the tools and views of the suite's services. It replaces LibreChat step by step. The design is in [concept.md](concept.md), the clickable mock-up in [mockup.html](mockup.html), what version 0.1 contains in the [README](../README.md).

It has two components:

- **work-web**, the browser front end (React 19, Vite, TypeScript, TanStack Query), served by nginx;
- **work-bff**, the back end for the front end (Python 3.12, FastAPI, SQLAlchemy) with the conversation engine, the analysis computations and the connections to the person's mailboxes, on PostgreSQL (SQLite in development).

The browser only ever talks to work-web. nginx serves the front end's build and the kit's files and forwards everything else to work-bff, which writes every document, signs people in, holds their tokens and calls LiteLLM.

---

## Repository layout

The layout follows the other papaia repositories: code in `src/`, tests in `tests/`, images and compose files in `docker/`, documents in `docs/`. Each component has a directory of the same name in `src/` and `tests/`.

| Path | Purpose |
|---|---|
| `src/work-bff/work_bff/main.py` | App factory: routers, middleware, start-up |
| `src/work-bff/work_bff/config.py` | All settings (`WORK_*` environment variables), pydantic-settings |
| `src/work-bff/work_bff/errors.py`, `error_handlers.py` | Error answers: the table that translates internal codes into the kit's envelope codes, and the exception handlers |
| `src/work-bff/work_bff/db.py` | Tables: conversations, messages, analyses, preferences, start pages, mail accounts, their conversations, POP3 read marks, sessions; MCP servers, their tools, grants and requests, people's credentials, OAuth registrations, the selection per conversation, people's defaults, tool lines of answers and writes waiting for a decision |
| `src/work-bff/work_bff/migrations/` | Versioned migrations of work-db: the runner with the version table `schema_version` and the lock (`__init__.py`, `model.py`), the frozen schema of 0.4.1 and 0.5.0 as the first revision (`baseline.py`) and one file per later revision (`m0001_add_messages_edited_at.py`, …) |
| `src/work-bff/work_bff/tracing.py` | [Traces of answers](#traces-of-answers) for the telemetry add-on: spans, their names and outcomes, and the sender; `trace_content.py`: the [content](#content-in-debug) they hold in debug; `trace_mode.py`: their mode for the installation; `trace_debug.py`, `trace_central.py`: [debug of one's own conversations](#debug-of-ones-own-conversations) and [of all](#debug-of-all-conversations); `ratings.py`: the [ratings of answers](#ratings-of-answers); `trace_deletions.py`: [deletions at the receiver](#deletions-of-traces) |
| `src/work-bff/work_bff/auth/` | OIDC client (`oidc.py`: code flow with PKCE, refresh, userinfo, logout tokens), server-side sessions (`sessions.py`), keeping a session in step with the identity provider (`keeper.py`), the guards (`deps.py`: session, the API's role and CSRF header, the frame's forms with `pk_csrf`), dev sign-in, sign-out, back-channel logout (`routes.py`) |
| `src/work-bff/work_bff/frame/` | The kit's frame: route table (`pages.py`), texts (`texts.py`, `messages/`), shell input (`shell.py`), module panel (`panel.py`), language, appearance and time zone (`preferences.py`), the routes the frame expects (`routes.py`), every document (`documents.py`) and the front end's files it links (`assets.py`: the Vite manifest or Vite's dev server) |
| `src/work-bff/work_bff/engine/` | Conversation engine: system prompt, LiteLLM client (with tool calls), turns (context budget, streaming, stop, the tool loop, confirmation of writes and the step after the decision), what a step gets of earlier ones (`history.py`), the `ToolBox` protocol and the framing of tool results (`tools.py`) |
| `src/work-bff/work_bff/mcp/` | MCP servers (concept `docs/mcp-servers.md`): types and fingerprints (`model.py`), the streamable-HTTP client (`client.py`), where traffic may go (`net.py`: internal hosts, `ExternalTransport` with public addresses only), the server directory and its reconciliation (`directory.py`), OAuth for servers with their own authorization server (`oauth.py`), people's credentials (`credentials.py`), the service with probe, warm-up, identity per mode, calls and sign-in (`service.py`), the tools of a conversation for work-engine (`toolbox.py`), the automatic choice of servers for a question (`choice.py`) |
| `src/work-bff/work_bff/analysis/` | Reading uploads into `papaia.dataset/1` (`dataset.py`), views and KPIs (`views.py`), the text the model gets (`context.py`) |
| `src/work-bff/work_bff/mail/` | Mail: `Mailbox` protocol and models (`model.py`), IMAP (`imap.py`), POP3 (`pop3.py`), SMTP (`smtp.py`), outlook.com through Graph (`graph.py`, sign-in in `microsoft.py`), network policy and pinned sockets (`net.py`), reading and building messages (`text.py`), accounts and token refresh (`service.py`), prompts for summary, reply draft and the mailbox conversation (`assist.py`) |
| `src/work-bff/work_bff/api/` | REST and SSE routes: conversations, analyses, mail, MCP servers for people (`mcp.py`) and for administrators (`mcp_admin.py`), me and settings, meta; `schemas.py` and `mcp_schemas.py` hold the request and response models |
| `src/work-bff/work_bff/me/` | The module API for papaia Me (personal-area contract, version 2): the declaration (`personal-settings.yaml`, `declaration.py`), the check chain and the error body (`access.py`), groups and values (`groups.py`), stored answers of `Idempotency-Key` (`idempotency.py`), undo (`undo.py`), summary, export and erasure (`data.py`, `work-export-1.json`), the routes (`api.py`) |
| `src/work-bff/work_bff/preferences.py` | Personal settings: closed model, load and save |
| `src/work-bff/work_bff/dashboard.py` | The start page: closed widget kinds with their places on the grid, the default layout, load and save |
| `src/work-bff/work_bff/widgets.py` | The widgets the platform catalogue declares: who has one, the call as the person, the bounded answer and its links |
| `src/work-web/src/App.tsx` | Routes and the effects that apply language and colour scheme |
| `src/work-web/src/main.tsx`, `src/work-web/src/mount.tsx`, `src/work-web/src/dev-preamble.ts` | The build's entry, which loads the stylesheets and mounts the front end (`mountWork` in `mount.tsx`: into `#work-root`, which work-bff writes into the main region of the kit's frame, or the specimen page's sections); the React refresh preamble the document loads before it while developing with Vite |
| `src/work-web/src/frame/` | The front end inside the kit's frame: matching a path against work-bff's route table, `pkShell.update` and the status region (`bridge.ts`), keeping the frame in step with the router, the takeover of the frame's links, the header actions of pages the router opened and the reaction to `pk:preferences` (`FrameBridge.tsx`), the rows of the module panel (`ConversationPanel.tsx`, `panel.ts`, taking over written children in `own.ts`), the kit's symbols (`Icon.tsx`: the kit's icon markup with the sprite as the frame serves it under `/_kit/<version>/`, and the list of symbols the workplace draws), the kit's loading and "not found" states, actions menu, dialog of a deletion and the sign-out form (`parts.tsx`), the split view with the side panel beside a view (`side-panel.tsx`) |
| `src/work-web/src/api/` | Fetch client with CSRF, correlation id and the error envelope, SSE reader, TanStack Query hooks, types |
| `src/work-web/src/lib/errors.tsx` | Failures as people read them: texts rebuilt from code and class, with the reference |
| `src/work-web/src/lib/properties.ts` | Custom properties set through the CSSOM for values that change continuously (a widget's place on the start page, a chart's tooltip), instead of style attributes |
| `src/work-web/src/features/start/` | Start page: greeting and prompt box, the widget grid (`DashboardGrid.tsx`: dragging, resizing, keyboard, stacked on narrow screens), the pure grid functions (`grid.ts`), the widget kinds (`kinds.ts`), the widgets (`widgets/`), catalogue and settings dialogs, saving and pinning (`store.ts`) |
| `src/work-web/src/features/chat/` | Conversation view, composer, Markdown rendering; tool lines, confirmation and sign-in cards (`ToolLines.tsx`); the conversation panel beside a view (`ChatPanel.tsx`: open on the right, closed to a button in the bottom right corner) |
| `src/work-web/src/features/analysis/` | Analyses list, analysis page, canvas (controls, KPIs, tables), SVG chart, formatting helpers |
| `src/work-web/src/features/mail/` | Mail area: page with folders, message list, reading pane and the conversation beside them, compose with confirmation card, draft card, helpers (`mailText.ts`) |
| `src/work-web/src/features/settings/` | Settings page (without papaia Me), the page *Konten und Anmeldungen* (`/connections`, `ConnectionsPage.tsx`) with mail accounts (`MailAccounts.tsx`) and tools and sign-ins (`ToolSettings.tsx`) |
| `src/work-web/src/features/tools/` | The tools menu and chips in the composer (`ToolsMenu.tsx`), the sign-in window at a provider (`connect.ts`) and the page it returns to (`ConnectedPage.tsx`, `/verbindung`) |
| `src/work-web/src/features/admin/` | *Verwaltung › Anbindungen freischalten* (`/admin/integrations`): servers, adding one, requests (`ToolsAdminPage.tsx`), one server with approval, sign-in and tools (`ServerAdminPage.tsx`) |
| `src/work-web/src/features/profile/` | Profile page: the person as the identity provider knows them |
| `src/work-web/src/i18n/` | Texts in German (`de.ts`, the source) and English (`en.ts`) |
| `src/work-web/src/styles/` | Design tokens (`tokens.css`: the variables of version 0.1 on the kit's tokens) and component styles |
| `src/work-bff/pyproject.toml`, `uv.lock` | The back end's uv project: dependencies, mypy and pytest settings (`testpaths` points at `tests/work-bff`) |
| `src/work-web/package.json`, `vite.config.ts`, `tsconfig.json` | The front end's npm workspace: dependencies, Vite and Vitest (`test.dir` is `tests/work-web`), TypeScript (`@/` is `src/work-web/src/`) |
| `tests/work-bff/` | pytest suite with a fake LiteLLM (`conftest.py`), a fake identity provider (`test_oidc.py`) and fake mail servers (`mailfakes.py`) |
| `tests/work-web/` | Vitest suite, laid out like `src/work-web/src/`; imports the modules as `@/…` |
| `docker/work-bff.Dockerfile`, `docker/work-web.Dockerfile` | The two images, built from the repository root (`.dockerignore` at the root); both build the front end in the same stage `web` (checked by `tests/work-bff/test_images.py`): work-web serves its files, work-bff carries its manifest |
| `docker/nginx/` | nginx template of work-web: the files it serves, forwarding to work-bff, Content Security Policy and the other headers, upload limit |
| `docker/docker-compose.yml`, `docker/.env.example` | work-web, work-bff and PostgreSQL as containers |
| `docker/docker-compose.papaia.yml` | Override for running beside a local papaia stack: joins `papaia-net`, mounts the stack's local CA |
| `docker/platform/` | Standalone stand-in for `<PAPAIA_CONFIG_DIR>/platform`, where the core renders `services.json` |
| `docs/` | Concept (`concept.md`, figures in `assets/`), the concept for MCP servers of add-ons and external servers (`mcp-servers.md`), the concept for building on papaia-kit (`kit-integration.md`) with its before-and-after mock-up (`kit-mockup.html`), clickable mock-up (`mockup.html`), the API of work-bff (`work-bff.md`) |
| `vendor/papaia-kit/<version>/`, `kit.lock` | The pinned release of papaia-kit: its wheel (a path source of work-bff), its npm package and the release's `SHA256SUMS`; `kit.lock` names version, commit and checksums (checked by `tests/work-bff/test_kit_lock.py`) |
| `license-exceptions.toml`, `words-baseline.toml` | Exceptions and verified entries for the kit's license check; places the kit's word check accepts, each with its reason |
| `scripts/kit-ts.sh`, `src/work-web/tsconfig.kit.json`, `src/work-web/kit-probe.ts` | Type check of the kit's TypeScript sources with the front end's compiler and settings |
| `scripts/serve-specimen.py` | Test server of the workplace for the browser checks (specimen page and the pages of `ui/pages.yaml`) with a fixed person, synthetic data and the headers nginx adds in production; local only |
| `scripts/browser-tools.sh`, `scripts/browser-check.sh`, `scripts/browser/`, `ui/a11y-known.yaml` | The browser checks (see "Browser checks of the kit"): the kit's `pk-conform`, `pk-audit` and design review and the Content Security Policy check `scripts/browser/csp-check.mjs`, their tools in the pinned versions, the run against the test server, the accepted accessibility findings |
| `tests/fixtures/` | Markup and texts both test suites compare against: the panel body work-bff writes for fixed conversations, the kit's dialog of a deletion and its specimen content, the sources of the kit's fixed texts the front end copies (`kit-texts.json`) |
| `docs/adr/` | Decision records of this repository |
| `package.json`, `package-lock.json`, `eslint.config.js` | npm workspace root: ESLint for `src/work-web` and `tests/work-web`, the forwarding scripts (`npm run dev`, `build`, `typecheck`, `test`) and the `katex` override |
| `ruff.toml` | ruff for all Python: `src/work-bff`, `tests/work-bff`, `scripts` |

---

## Architecture

### Request flow

1. The browser opens a page. nginx forwards it to work-bff, which writes the document (`frame/documents.py`). Without a session the answer is `303` to `/auth/login?next=<path and query>`.
2. work-bff runs the OIDC code flow with PKCE, keeps the tokens in its session table, sets one session cookie and returns to `next`. The document links the front end's build; nginx serves those files itself. The front end asks `GET /api/v1/me`, whose response carries the CSRF token, the person's settings and the models on offer.
3. Every request that changes something sends the CSRF token in `X-CSRF-Token`.

### Documents and the front end's files

work-bff answers `GET` and `HEAD` of every path outside `api/`, `auth/`, `oauth/`, `_kit/` and `assets/` (and of the route table's pages below `_kit/`) with a document, after every other route:

- **No session**, or one the identity provider has ended: `303` to `/auth/login?next=<path and query>` (`Cache-Control: no-store`). `next` is the path exactly as sent, still encoded; one longer than 2048 characters or with anything but printable ASCII, and anything `auth/routes.py: safe_next` refuses (`//host`, a backslash, no leading slash), returns to `/` instead. The sign-in checks `next` again.
- **A session without `WORK_USER_ROLE`**: the state "Kein Zugang" (403) in the kit's frame: the person's name and roles, the switcher of the catalogue, the footer and the account menu with *Abmelden*, no navigation row but the kit's own first one, no panel and no front end; the page's title and the kit's state pattern (`state_page`, with the request's correlation id) carry the kit's texts (`no_access_texts`, the module "Arbeitsplatz", the contact from the catalogue's `branding.contact.name`). Nothing is stored for it; the sign-in still refuses people without the role, so such a session only exists when the role was taken away during it.
- **A page of the route table** (`frame/pages.py`, the same paths as `ui/pages.yaml`): the kit's frame, `render_shell` with the shell input of `frame/shell.py` (see "The kit's frame" below). Pages of the administration need `WORK_ADMIN_ROLE`, the pages of mail the mail module.
- **Any other path**, and such a page without its right: the state "Nicht gefunden oder nicht erlaubt" in the frame (404) with the request's correlation id as reference, without the front end.
- **An old path** (`frame/pages.py: moved_to`), before the session is looked at: `308` with `Cache-Control: no-store` to the new path, the parameter and the query taken over as sent (a query with anything but printable ASCII is dropped). `/verwaltung/werkzeuge` and `/verwaltung/werkzeuge/<id>` of version 0.1 move to `/admin/integrations` and `/admin/integrations/<id>`; of the old paths of the kit's administration map (`contract/admin-map.yaml`, `redirects`) `/admin/connect` moves to `/admin/integrations`, and `/admin/audit` to the manager's audit log filtered on the workplace while the catalogue names the manager's target `audit` (otherwise it is no page). The map's other old paths lead to places the workplace does not have and stay unknown paths.
- No inline script and no inline style anywhere, so `script-src 'self'` and `style-src 'self'` hold. The front end writes no style attribute: what takes a few values is a class or a data attribute (the width of the conversation beside a view in steps of 2rem, folder depths, series colours), what changes continuously (a widget's place on the start page while it is dragged, a chart's tooltip) a custom property set through the CSSOM (`lib/properties.ts`). KaTeX's formulas and the alignment of Markdown tables reach the page the same way, through React.
- **The build's files** (`frame/assets.py`) come from the Vite manifest (`build.manifest: true`, entry `src/main.tsx`): the entry's `file` as module script and the stylesheets of the chunks it imports and its own (`css`, at most four). work-bff reads `WORK_WEB_MANIFEST` once at start-up and does not start without it; every name must be a `.js` or `.css` file directly below `assets/`. They go into the frame's head through the shell input's `assets` (after the kit's own stylesheet and scripts, with the kit's `theme-sync.js`); the kit's head has no place for `modulepreload`, the entry imports its chunks itself.
- **Images.** Both Dockerfiles build the front end in the same stage `web` (same base image digest, same commands, compared by `tests/work-bff/test_images.py`): work-web copies `assets/` and `favicon.svg`, work-bff only `.vite/manifest.json` to `/opt/work-web/manifest.json`. Build both images from the same commit and run them together; a work-bff of another build links files work-web does not have. work-web also carries the kit's `css`, `js`, `fonts` and `icons` from the vendored wheel under `/_kit/<version>/`, checked against the digest in `kit.lock` first.
- **nginx** (`docker/nginx/default.conf.template`) serves `/assets/`, `/_kit/<version>/`, `/favicon.svg` and `/favicon.ico` (the same symbol; the kit's frame links none) itself (the first two cached as immutable) and forwards everything else to work-bff: documents, `/api` (streams unbuffered), `/auth`, the kit's routes below `/_kit/`, `/me`, `/help` and `/oauth/client-metadata.json`. It adds the security headers to every answer: the Content Security Policy (`form-action 'self'` and the origin of `WORK_OIDC_ISSUER`, because the sign-out form ends at the identity provider), `Referrer-Policy: same-origin` (the forms' `303` back reads `Referer`), `X-Content-Type-Options` and `Permissions-Policy` (the microphone for the workplace's own pages, for dictation; camera and location for none). `/api/v1/dictation` takes a recording of at most 5 MB and passes it on unbuffered. Where work-bff sets its own policy or referrer policy (the page after signing out, the logo), nginx adds none.

### Development with Vite

Vite's dev server takes the place of nginx (`appType: "custom"` in `src/work-web/vite.config.ts`): people open Vite, which answers its own paths (`/@…`, `/src/`, `/node_modules/`, the files of `public/`) and forwards everything else to work-bff, documents included. work-bff then links Vite's modules instead of the manifest: `/@vite/client`, `/src/dev-preamble.ts` (the React refresh preamble as a file) and `/src/main.tsx`. The ports below are examples:

```bash
# Terminal 1: work-bff with src/work-bff/.env from .env.example
# (WORK_LISTEN_PORT=8400, WORK_PUBLIC_URL and WORK_WEB_DEV_URL both http://localhost:5173)
cd src/work-bff
uv run papaia-work-bff

# Terminal 2: Vite at the repository root, forwarding to WORK_BFF_URL
# (default http://localhost:8400)
npm run dev        # open http://localhost:5173
```

On other ports set `WORK_LISTEN_PORT`, `WORK_PUBLIC_URL` and `WORK_WEB_DEV_URL` for work-bff, and `WORK_BFF_URL` and `npm run dev -- --port <port>` for Vite. `WORK_WEB_DEV_URL` must be the origin of `WORK_PUBLIC_URL`: the browser opens Vite, so redirects and the sign-in's return address point there; work-bff refuses to start otherwise. The kit's files come from work-bff itself (`/_kit/0.6.0/…`). No Content Security Policy is sent in development; nginx in work-web adds it. A production build (`npm run build`, with `WORK_WEB_MANIFEST`) runs in the containers, where nginx serves its files.

### Sessions and the identity provider

A session (`web_sessions`) holds the person's subject, name, address and roles in plain columns, the identity provider's session id (`sid`) and the time its access token runs out (`refresh_at`, 30 seconds early), and the tokens with the profile claims encrypted in `tokens`. When a request finds `refresh_at` passed, `auth/deps.py: session_principal` hands the session to `SessionKeeper`, which refreshes it once per session (a lock per session) and stores the new tokens, roles and names. A refused refresh token (`invalid_grant`) ends the session (401 `session_ended`); an unreachable identity provider keeps it and is asked again after a minute. `POST /auth/backchannel-logout` checks the logout token (signature, issuer, audience, event, no nonce) and deletes the sessions of its `sid`, or of its `sub` without one. Whenever a session ends here (signed out, back-channel logout, ended by the identity provider, expired), `SessionStore.on_end` tells `McpService`, which drops the person's exchanged tokens and tool lists. `GET /api/v1/me/profile` reads the userinfo endpoint with the session's access token, checks its `sub`, keeps only the closed set of profile claims (`oidc.py: profile_claims`) and falls back to the stored copy when the identity provider does not answer.

### A conversation turn

`POST /api/v1/conversations/{id}/messages` stores the message and streams the answer as server-sent events. `engine/turns.py` builds the context within a character budget: the system prompt (base text or the operator's override, the personal notes while switched on, and for an analysis conversation the analysis context), then as many earlier messages as fit. The answer is stored when it ends, also when it is stopped.

**Earlier tool results** (`engine/history.py`).

- **What is kept.** The text of a tool result as the model received it, also an error the tool reported, stays with its tool line (`message_tools.result`, the name the model called in `call_name`). The workplace's own notes about a call that was declined, did not run or did not answer are not kept.
- **What later steps get.** The calls of each earlier answer (one assistant message with `tool_calls`, then their `tool` messages, then the answer's text), each result between the markers of foreign content as in the step that made the call (`engine/tools.py: frame`). An answer that ended after its calls without a text (paused at a write that was not decided, or stopped) gets a short note in place of the text, as some model services refuse a question right after a tool result. Answers that failed, and answers outside the character budget of the messages (the arguments of their calls count there), bring no calls.
- **Budget.** `WORK_CONTEXT_RESULT_CHARS` (default 120,000 characters, above the limit of one result): the newest results are sent while they fit; the first that does not fit is left out, and so is every older one; a single result above the whole budget is left out on its own. A left-out call stays with a note in place of the result: for a reading call that the model can call the tool again, for a writing call, which ran, that it must not repeat it unless the person asks.
- **Without a tool to call.** Where a step may call none (no server on, or the conversation's class above every server), the request still names the tools of the earlier calls, with `tool_choice: none`, and the instructions carry the rule for foreign content. A model without tools gets no earlier calls and is told so.
- **Writes and class.** A writing call waits for the person's confirmation in every step, also one that follows on from an earlier result. The class of a stored result is part of the conversation's class ([Data class of model requests](#data-class-of-model-requests)).
- **Stored data.** The results are kept in work-db in plain text, like the messages, until the conversation is deleted or the answer is removed (regenerate, or the edit of an earlier message), and are part of the person's export and erasure.

**Limits of an answer.** At most `WORK_MCP_MAX_CALLS` tool calls run (default 8), also when the model asks for more than are left in one go: the first ones run in their order, each further one gets a note that the limit is reached in place of a result, and the next model call may call no tool (`tool_choice: none`). `WORK_TURN_TOKEN_BUDGET` does the same once the model calls of the answer used that many tokens. It is checked after each model call, so the call that passes the budget and the final answer come on top. The tokens stored with the answer and sent in `turn.finished` are the sum over all its model calls, the choice of tool servers included; a model service that reports no usage has no budget. After a decision on a write a new answer starts, with limits of its own.

**Editing an own message** (`POST …/messages/{message}/edit`) keeps one line of messages, without branches: the message keeps its place with the new text (`messages.edited_at`), every later message is deleted with what hangs on it (`ON DELETE CASCADE`: tool lines, waiting writes), and the answer is written again. A conversation title derived from the old text is derived anew; one the person chose stays. The class of the conversation does not drop, a waiting write expires, and a write that ran stays done at its server: its audit row is kept, and the front end names it before it sends (`features/chat/editLosses.ts`). It runs under the lock of a step, so not while an answer is being written, and `last_message_id` must still be the newest message (`409` otherwise), so nothing the person has not seen is removed. Nothing is deleted when the request is refused (halt, class of the route, journal). The edit is a deletion: `require_effect` with `edit_message`, one audit row with the number of removed messages, and a line of the [erasure journal](#erasure-journal).

### Analysis

An upload (`POST /api/v1/analyses`, raw body) is read by `analysis/dataset.py`: CSV or XLSX, header found below title lines, total and note lines left out, columns typed as number, date or text, percentages kept as fractions with the format `percent`. The view is computed in `analysis/views.py`, never in the browser, so the person and the model see the same figures. `analysis/context.py` writes the text the model gets for the analysis conversation; "Abfrage anzeigen" shows exactly that text.

### Mail

Each person adds accounts under *Einstellungen*: IMAP or POP3 with an optional SMTP server, or outlook.com through the sign-in at Microsoft (`/api/v1/mail/oauth/microsoft`, code flow with PKCE, the pending sign-in bound to the browser session). The accounts are stored in `work-db` (`mail_accounts`) for now; they move to papaia Me and the core's connection registry later (concept D11), and `MailService` with the `Mailbox` protocol is the seam for that. Passwords and tokens are encrypted with `WORK_MAIL_CREDENTIALS_KEY` (`SecretBox`), never returned and never logged.

Every request opens its own connection (IMAP and POP3 in a worker thread), signs in, works and signs out; nothing is cached. Folder, message and attachment ids are the protocol's own, wrapped into URL-safe base64 path segments. Saving an account signs in to its servers first. Mail is returned as text (HTML converted in `mail/text.py`). Sending (`POST /api/v1/mail/accounts/{id}/send`) is confirmed in the front end; an answer is threaded (In-Reply-To, References or Graph's `createReply`). Summaries and reply drafts (`…/assist`) send the one mail to the model, wrapped between markers with a random tag and labelled as foreign content.

Each account has a conversation beside its mailbox (`mail_conversations`, created by `POST /api/v1/mail/accounts/{id}/conversation`, left out of the conversation list like analysis conversations, deleted with the account). Its questions carry `mail` (open folder and mail as opaque ids); `api/mail.py: mail_context` reads the folder's newest messages and the open mail as the person (without marking it read) and `mail/assist.py: mailbox_context` frames them as foreign content for the instructions. Drafts come back in `papaia-mail` blocks, which the front end reads as data (`parseMailDraft`) and shows as a card. Other conversations of a person with mail accounts get a short note that points to the *Post* area.

### MCP servers

The concept is `docs/mcp-servers.md` (W2). `McpService` (`mcp/service.py`) is created at start-up:
it reconciles the server directory (`directory.py`; papaia-work never reads LibreChat's
configuration; servers an administrator adds live only in work-db) and then probes the approved
servers without a token every minute. It reconciles again within a minute of a new catalogue
version and every `WORK_MCP_RECONCILE_SECONDS`.

- **Directory.** The source is the platform services catalogue `platform/services.json`
  (`WORK_MCP_DIRECTORY_FILE`), read only through the kit's `ServicesReader`, the one reader in
  `AppState.catalog` that the frame uses too. The reader checks schema, size and every entry's
  `content_hash` and keeps the last valid version while the file is invalid; with no valid
  version since the start the directory is left as it is, and a file missing since the start
  marks the catalogue's servers as removed. `read_catalogue` takes the entries of `kind: mcp`: `address`
  is the URL, the mode is always `exchange` with the entry's `audience` (the administration
  refuses another mode or audience for them with `PK-ACCESS-001`), title and description German
  first, the origin `platform:<provider>/<id>@<version>`, the operations with `via: tools` as
  the proposal for the tool review (`read` and `check` reading, the other effects writing) and
  their highest `data_class_max` as the proposed maximum class. The entry is kept in
  `McpServer.config["catalogue"]`.
- **Entries that cannot be used** (`config["catalogue"]["blocked"]`): `not_approved` when `azp`
  is present without `WORK_OIDC_CLIENT_ID`, `no_person` when `identity` lacks `person`, `stopped`
  for `state: stopped`. The administration shows the reason; `McpService.offered` leaves such a
  server out for people (menu, defaults, selection, tool calls), and `identity` refuses before any
  exchange (`WORK-MCP-003`, or `WORK-MCP-101` with 503 for a stopped module). Without `azp` (a
  core before 1.15.0, or no approved pairing for the audience) the exchange is tried: an
  identity provider that refuses it, because the client has no exchange right for the audience,
  answers `WORK-MCP-003` as well.
- **Approval.** A server is offered to nobody until a `work-admin` lists its tools as themselves
  (`POST …/discover`, which stores what the server sent) and approves it; each tool is approved
  on its own, also when the catalogue proposes it. `McpTool.fingerprint` is the approved
  definition, `seen_fingerprint` what the server sent last; a tool is offered only while both
  match, and the model gets the approved text. A tool of a catalogue server that its entry does
  not declare is shown as `undeclared` and never offered. The server's instructions are pinned at
  approval (`instructions_hash`); a change sends the server back to review. So does a changed
  catalogue entry: the approval binds to `approval_hash`, the kit's `content_hash` of the entry
  without `state` and `azp`, so that stopping and starting a module or a changed client pairing
  does not suspend it (a pairing without the workplace's client still blocks the server). The
  value is computed in `work_bff/mcp/directory.py` until a later papaia-kit release brings it
  as `papaia_kit.catalog.approval_hash` (Fidonis/papaia-kit#71).
- **People.** `person_servers` lists the approved servers a person may use, with the tools listed
  as the person and cached per person and catalogue version for `WORK_MCP_IDLE_SECONDS`.
- **Identity** (`McpService.identity`): `forward` sends the session's access token (refreshed
  through `SessionKeeper` when due; only for servers added by hand), `exchange` a token for the
  server's audience alone (see "Token exchange" below), `oauth` the person's provider token from
  the credential store (refreshed under a lock per person and server), `key` the administrator's
  or the person's key, `none` nothing or identity headers. `forward`, `exchange` and identity
  headers only go to internal hosts (`net.is_internal_url`) and never to a server whose Protected
  Resource Metadata names another issuer.
- **Token exchange** (`auth/exchange.py`, the kit's `papaia_kit.exchange`): the kit builds every
  request, RFC 8693 with exactly one audience per token (`audience=<server audience>`,
  `scope=aud-<audience>`; there is no scope of the administrator's choosing any more), and checks
  the issued token. The token endpoint is the one of the identity provider's discovery document.
  Tokens are cached per person and audience, bound to the session's access token and never beyond
  their own lifetime, and dropped when one of the person's sessions ends. A refusal because the
  session's token is no longer active (`invalid_token`, `invalid_grant`) answers
  `PK-IDENTITY-001` (class `identity_revoked`), an expired session token `PK-AUTH-001`. Any
  other refusal of the exchange itself (the kit's reason `exchange_refused`: an OAuth error
  other than `invalid_token`, `invalid_grant` and `invalid_client`, as Keycloak answers when the
  client lacks the scope `aud-<audience>`; in the papaia stack a missing pairing) is the internal
  code `exchange_refused`: `WORK-MCP-003` (403), the person's server state "unavailable", and one
  warning in the log naming the audience. A server that answers the person's own listing with
  403 (the module checks its rights itself, and the person has no role for it) is left out of
  the person's servers, as the catalogue's `visible_for_roles` leaves the module out of the
  switcher: no state "gestört", no default in new conversations, and a saved selection that
  still holds it drops it. A rejected client secret (`invalid_client`) and an
  identity provider that fails or cannot be reached answer `WORK-AUTH-101`. The client authenticates with `WORK_OIDC_CLIENT_SECRET` as HTTP
  Basic, the kit's fallback: `private_key_jwt` needs a signing key and its registration at the
  identity provider, which work-bff does not have yet.
- **Calls.** Every listing and call opens its own MCP session (`client.py`: initialize, request,
  close; JSON or event-stream answers up to `WORK_MCP_MAX_RESULT_BYTES`). External servers and
  their authorization servers go through `ExternalTransport`: HTTPS, public addresses only, pinned.
  Servers of the installation get the request's correlation id as header and in `tools/call` also
  as `_meta.correlation_id`. Tool calls of a conversation to servers of the platform catalogue
  name the class of the model's route in `X-Papaia-Route-Class`
  ([mcp-servers.md](mcp-servers.md#103-what-the-model-receives)); a refusal by the server
  (`class_exceeded`) becomes `PK-CLASS-001`. A widget of the start page names the class of its
  operation instead ([mcp-servers.md](mcp-servers.md#106-widgets-of-the-start-page)).
- **Conversations.** `conversation_servers` holds the selection; a new conversation gets the
  defaults. `_toolbox` in `api/conversations.py` builds the `McpToolBox` from the selected,
  connected servers the conversation's data class allows
  ([Data class of model requests](#data-class-of-model-requests)); the step's tool loop is in
  `engine/turns.py: stream_turn`. Reading tools run at once; the first writing tool of a step is
  stored as a `PendingAction` with the step's messages, and `POST …/actions/{id}` continues the
  step after the person's decision (`prepare_resume`). A waiting write expires when the person
  sends another message. A confirmed write is checked against the platform halt and leaves a
  caller row (see "Correlation id, audit rows and the platform halt").
- **OAuth** (`oauth.py`): Protected Resource Metadata, authorization server metadata, registration
  keyed by issuer (`mcp_oauth_clients`), code flow with PKCE, `resource` and the `iss` check. The
  pending sign-in is an encrypted cookie bound to the browser session; the callback takes the
  server from it, never from the request.

### Start page

The start page shows the greeting and the prompt box, and below them the person's widgets on a
grid of 12 columns and rows of 64 px (`DashboardGrid.tsx`). The layout comes from
`GET /api/v1/me/dashboard`: the person's own (`dashboards`, one row per person) or the default
from `dashboard.py: default_dashboard`, which adds the mail widget only while the mail module is
on. `PUT` replaces the whole layout and `DELETE` goes back to the default. work-bff accepts only
the closed set of kinds with their own fields; places must stay on the grid and must not
overlap, at most 24 widgets.

Places are free: `grid.ts` keeps a moved or resized widget where it was put and moves the
widgets it lands on down, in reading order; gaps stay until "Lücken schließen" (`compact`).
While editing, the page works on a draft that "Fertig" saves; outside editing a note or a chosen
analysis is saved at once. A widget stores what to show (an analysis id, an account and folder),
never data: it reads again through the normal API as the person, and shows "Nicht mehr
verfügbar" when the analysis or account is gone (concept §9.3). New kinds need a model in
`dashboard.py`, an entry in `kinds.ts`, a component in `widgets/` and texts in both languages.

The kind `catalog` (`entry`, `widget_id`) stands for every widget an entry of the platform
catalogue declares (`widgets.py`, `widgets/CatalogWidget.tsx`). Who has one, the call as the
person, the answer's shape and the links are `docs/mcp-servers.md` §10.6. `GET /api/v1/me/widgets`
lists the person's widgets without asking a module, and
`GET /api/v1/me/widgets/{entry}/{widget_id}` reads one. A change to these checks changes what a
widget may do without a confirmation: `tests/work-bff/test_catalog_widgets.py` holds each of them.

### Data class of model requests

Every chat request to LiteLLM names the data class of what it carries in the header `x-papaia-data-class`, exactly once and never in the body (`engine/llm.py`, `engine/classes.py`). The value is one class of the platform's scale (`public` < `internal` < `partner_contact` < `personal` < `employee` < `confidential` < `special` < `professional_secret`, papaia ADR 0031), lower case as the gateway takes it. The core's model gateway refuses a request above the class of its route before any model sees it.

- **The class of a request** is the highest of: `WORK_TEXT_DATA_CLASS`, for what a person types (messages, personal notes); `WORK_FILE_DATA_CLASS`, for uploaded files and tables (files attached to messages and the conversation beside an analysis); `WORK_MAIL_DATA_CLASS`, in the conversation beside a mailbox and in the mail assistant; the class of every tool result the model received, that is the class the server names for the result (`_meta` `papaia/data_class`) or else the `data_class_max` of the operation, also for an error text of the server; and the class the conversation already holds. The workplace's own notes to the model (a declined write, the halt, a server that is not available) raise nothing, and neither does the model's answer.
- **The class of a conversation never drops.** work-bff keeps it in the table `conversation_classes` (a table of its own, from the time before versioned migrations; it goes with the conversation) and raises it in the transaction that stores a tool result, so the next call of the same step already carries it. A regenerated answer keeps the class the removed one had raised, and a lower setting later does not lower a conversation. Conversations from before the table count their stored tool lines. A conversation with messages but no stored class was written by 0.1.0 and not continued since (every later release stores the class in the transaction that stores a message): it counts the former one class of what people put in, `WORK_INPUT_DATA_CLASS`, else `professional_secret`, so no conversation loses its class in an upgrade. `GET /api/v1/conversations/{id}` returns it as `data_class`; `turn.started`, `turn.finished` and `turn.failed` carry the class of the step's calls.
- **Which servers a conversation offers** follows the same class (concept W2 §11.3): a server whose maximum class is below it is left out, at the start of a step (`offered_tools`) and again before every model call of it (`engine/turns.py`). A result that raises the class withdraws the server from the calls after it, and a call the model still makes to it is not run. Reading calls the model asked for together run, since their arguments were written before any of their results. A writing call is chosen after them: no confirmation is asked for a server below the class the results left behind. A confirmed write is checked once more, against the server as it is declared then: if the server no longer takes the conversation's class (it was lowered, a class setting was raised, or the write has been waiting since before 0.6.0), the write is not run and its line shows as not run. Once a step holds tool calls and no server is left, the tools stay named with `tool_choice: none`. The selection is not changed: the chips and the menu name the server and the reason (`features/tools/ToolsMenu.tsx`).
- **What else brings content into a conversation** joins `conversation_class` (`api/conversations.py`): an attached file answers in `holds_files` (`engine/classes.py`), a tool's or a search's result is a `MessageTool` row, which raises the class when it is stored.
- **Defaults**: typed text is `internal`, files and mail are `professional_secret`, the class the core declares for the workplace's aliases (`src/infra/work/exposes.yaml` in papaia). `WORK_INPUT_DATA_CLASS` is one class for typed text and files: it applies to each of the two that is not set itself. An empty value counts as not set (not for mail), and a value off the scale stops the start.
- **Effect on model routes**: with the defaults a route declared only up to `internal`, for example one of an external provider, receives conversations of typed text. A conversation that holds a file, mail or a higher tool result keeps that class, and such a route still refuses it. `WORK_INPUT_DATA_CLASS=professional_secret` keeps the classes model requests had up to 0.5.0; every server below that class is then offered in no conversation.
- **Web search**: what a person types can reach a search query. Where web search is on, people must not type content above `internal`, or the operator raises `WORK_TEXT_DATA_CLASS`, which also withdraws the servers below the new value.
- **Refusals**: the gateway's code comes in the response header `x-papaia-error-code` and in the body (`error.provider_specific_fields.error.code` with the pinned LiteLLM, or `detail.error.code`); only the code tells the refusals apart, never the status or the words. `class_exceeded` becomes `PK-CLASS-001` (403), `invalid_data_class` `PK-INPUT-001` (422) and `route_class_unknown` `WORK-CHAT-003` (503). Where the platform catalogue's `models` block names the class of the chosen model's route (`max_class`), work-bff refuses a request above it with `PK-CLASS-001` itself, before it stores the message or calls the model: in a new message, a regenerated answer and the mail assistant. The step that follows a confirmed write has no such check, since the write already ran; the gateway decides.
- **Model ids are the core's aliases.** The module key reaches `papaia-chat` and the further models of the operator, and work-bff looks up the class of a route under the model id, so there is no mapping: `WORK_MODELS` names aliases or stays empty (then the list is what the key reaches), and `WORK_DEFAULT_MODEL` is an alias such as `papaia-chat`. Persons read the name of the model behind it (`names` of `/api/v1/models`, `engine/names.py`; `useModelName` in the front end).
- **work-web**: `/api/v1/models` returns `route_classes` (the class of each offered model's route the catalogue names), `text_class` and `mail_class`. The model choice marks a model whose route is below the conversation's class (`lib/dataClasses.ts`), and a refusal by class names the class of the request after what happened ("Datenklasse der Anfrage: …", texts `dataClass.*`): from `turn.failed`, from the conversation for a stored answer or a refusal before the stream, and from the two settings in the mail assistant.

### The memory of the platform

`work_bff/engine/memory.py` (Fidonis/papaia#913; `docs/memory.md` of the core). The workplace stores
no memory. A model request for an answer of a conversation carries three headers for the model
gateway, which takes them out again and adds the entries. No other request has them: not the
[automatic choice of tool servers](mcp-servers.md#1010-automatic-choice-of-servers), the search
vectors of files, dictation and reading aloud, or the assistant of a single mail.

- `x-papaia-person-token`: a token of the person for the audience `papaia-memory` alone, exchanged
  from the session's access token (the same exchange as for the tool servers) and asked for with
  each request of a step. The core sets the right for it; until then the exchange is refused, the
  log says so, and the request goes on without the memory. While the identity provider cannot be
  reached, no token is asked for during 30 s, so that not every step waits for it;
- `x-papaia-module-key`: the proof in `WORK_MEMORY_KEY_FILE`, read for each request. The core writes
  the file only while its profile `memory` is on, so switching it needs no restart;
- `x-papaia-conversation`: the id of the conversation, the origin of what is learned.

Without the file, without a token (the development sign-in) or where the person switched the memory
off for the conversation (`conversations.without_memory`), a request is as it was without the
memory. When the service is away, the gateway answers without the entries. Token and proof go into
no log, not into work-db (the session keeps its token encrypted, as before) and to no tool server;
`tests/work-bff/test_memory.py` proves it.

The gateway keeps a tool call from carrying entries above what the tool may be told, and knows a
tool server by the front of the tool names alone, with the class the catalogue declares for the
entry of that name. Where that is more than a tool takes in the workplace (a class lowered in the
administration, a writing operation that declares less than its server, a server added by hand
under the name of an entry), the model gets that tool as `x_<server>__<tool>`: the gateway knows
no such name and treats the server as public. The
built-in tools (calculations, search in files) are not in the gateway's list, so their calls are
made again without the entries.

The gateway may learn from the last message when it is the person's. The text of a file stands in
that message, so the request then starts it with `Attached document(s):`, the mark `papaia-memory`
learns nothing from. Mail beside a conversation and analyses stand in the instructions, tool
results, the passages found in files among them, in messages of their own.

An answer does not say that it knew entries or that one was proposed: the gateway does not tell.

### Correlation id, audit rows and the platform halt

These come from papaia-kit ([kit-integration.md](kit-integration.md) §8).

- **Correlation id** (`correlation.py`): every request keeps a valid `X-Papaia-Correlation-Id` or gets a new one, returns it in the response and sends it on every call to LiteLLM and to MCP servers on the internal network.
- **Audit rows** (`audit.py`): every write, send and delete leaves one `papaia.audit/1` row in the outbox table `audit_outbox` of work-db, in the transaction of the effect, naming the operation and the object, never contents. The kit's writer works through a small adapter on the SQLAlchemy connection, so work-db keeps its drivers. With `WORK_AUDIT_CERT_FILE` a loop delivers the outbox to papaia-audit. The workplace's own effects are `role: server` rows (catalogue entry `work`).
- **Caller rows** (`mcp/audit.py`): one operation produces a row at the calling module and one at the server. A writing tool of an MCP server, run after the person confirmed it, therefore leaves exactly one `role: caller` row, written after the call returned in a transaction of its own: `effect: write`, result `allowed`, or `error` with the tool line's envelope code; the person's identity without token times (those belong to server rows, so the row is built without `Principal.audit_fields()`); the request's correlation id; `object_ref` `{"type": "mcp_server", "id": <server id>}`. Neither arguments nor results reach the row, and reading tools leave none.
  - `catalog_id` is the id of the server's entry in `platform/services.json`. A server an administrator added has no entry and is recorded under `work`, named by `object_ref`; so is an entry id the kit's request rule (`[a-z][a-z0-9_-]{0,62}`, up to four parts separated by dots) does not take.
  - `operation` is the tool's name when it already follows the kit's rule `[a-z][a-z0-9_]{0,63}`, so the row names the operation as the server's own row does. Any other name becomes its lower-case form with each run of other characters as `_` (`t_` in front when it does not start with a letter), cut to 55 characters, followed by `_` and the first eight hex digits of the SHA-256 of the original name: `createPage` becomes `createpage_` plus eight digits, and different names stay apart. A result shaped like a credential (the schema's token rule) becomes `t_` and sixteen hex digits.
- **Platform halt** (`guard.py`): `require_effect` before every write, send and delete and `require_model` before every model call. Routes whose effect runs through a service (sending mail, deleting mail accounts, the administration of integrations) declare `audited(...)` as a dependency: the halt check before the route, one row after it succeeded. While the core's halt is active (or its file cannot be read) they refuse with the kit's envelope `PK-HALT-001` (HTTP 503); a refused write, send or delete leaves one `denied` row. Reading stays possible. In a step, a confirmed writing tool asks `require_effect` under the server's catalogue entry before it runs: a refusal leaves the `denied` row and shows as the tool line's error `PK-HALT-001`, without a call to the server. Every model call of the step, also each one after a tool, asks `require_model` (`stream_turn(check_model=…)`); a refusal ends the step with `turn.failed` and `PK-HALT-001`. The decision on a write (`POST …/actions/{id}`) has no check of its own, so a refused write is recorded; reading tools are not checked.

### Traces of answers

`work_bff/tracing.py`. With `WORK_TRACES_URL` each answer is sent as one trace to the receiver of the platform's telemetry add-on, as OTLP over HTTP with JSON. Without it nothing is measured, stored or sent.

- **Modes** (`work_bff/trace_mode.py`, `api/telemetry.py`). *Verwaltung › Telemetrie* (`/admin/telemetry`) sets one mode for the installation; the page, its API and the link to it exist only with `WORK_TRACES_URL`. `quality`, the default, sends what this section describes. `off` sends nothing: what waits in the queue is dropped, a request under way is cut off, and the traces of answers that are being written or wait for a confirmation end without another span. What the receiver already has stays there. Every change writes one audit row (`set_trace_mode_off`, `set_trace_mode_quality`) and begins a new **period**; a trace goes on only in the period it began in (`messages.trace_period`), so switching on again applies to new answers alone. The mode stands in the one row of `trace_settings`, read at the start and then held by the process. A temporary release beside the mode is a table of its own (debug of [one's own conversations](#debug-of-ones-own-conversations) and [of all](#debug-of-all-conversations)): the mode stays what applies once the release has ended.
- **Spans.** `work.turn` for the answer, and as its children `chat` for each model call (also that of the [automatic choice of tool servers](mcp-servers.md#1010-automatic-choice-of-servers)) and `execute_tool` for each tool call the model asked for, also one that did not run. **Limit:** model calls outside an answer of a conversation are not reported: the summary or the reply draft of a single mail, the vectors of files, dictation and reading aloud.
- **Fields.** Mode, outcome, the model alias, the tokens the model service reported, the tool and, for every outcome but `ok`, an error code. No title, no person, no id of a conversation, and content only [in debug](#content-in-debug). An error is a code of the workplace or the name of an error class, never a text.
- **Names.** A model is named by its alias at the gateway, also one the operator chose: do not name an alias after a person. A tool is named where the platform catalogue declares it, or a built-in one. The same holds for the tools of catalogue entries the operator wrote: do not name one after a person. Everything else is `other`: a model that is not configured, a tool of a server added by hand, a tool name the model made up. Which names are shown is decided by the receiver.
- **Outcomes.** `ok` for `complete` and `done`, `failed`, `stopped`, and `refused` for a write that was declined or expired, for the limits of an answer, and always for the platform halt and the data class. An answer ended by an unexpected error is stored as `stopped`, but sent as `failed` with the class of the error.
- **One trace per answer**, over the confirmation of a write too: the step after the decision goes on with the trace of the paused answer, and `work.turn` is sent when that ends. When the person goes on without deciding, the next question ends it; after a restart, the start ends the traces of answers that were cut off. After a crash the model or tool call that was going on is missing in the trace: a span is sent when its call ends. The trace of a write that waits has no `work.turn` yet, and never gets one when its conversation is deleted.
- **Ids.** The trace id is drawn at random and continues nothing. It stands with the answer (`messages.trace_id`, with the id and the start of `work.turn`), so that the workplace can name the trace later. Spans leave only once the answer is stored: a request that is refused before sends nothing. The link between a trace and a person exists in work-db alone and goes with the answer; the browser and the person's export do not get it.
- **Sending.** In the background, from a queue of 2,048 spans. What does not fit is dropped, and so is a batch the receiver does not take within 10 s; the log says so once per outage. Only https, no proxy of the environment, no redirect, and with `WORK_TRACES_CA_FILE` no other CA. A CA file that cannot be used switches the traces off and is logged as an error; the workplace starts all the same. *Verwaltung › Telemetrie* says so while the CA file or the secret file cannot be used.
- **One process.** The mode, the releases of debug and the locks of running answers are held in memory, so work-bff always runs with one worker, whatever `WEB_CONCURRENCY` says.
- **Sign-in.** With `WORK_TRACES_SECRET_FILE` every request signs in with HTTP Basic as `work`. The file is read for each request, so a new secret needs no restart; while it cannot be used nothing is sent. Without the setting requests carry no sign-in, and the start logs a warning. The secret is never logged, and an address with credentials stops the start, because addresses are logged.
- **The memory of the platform** is not reported: the gateway does not tell what it added.

`tests/work-bff/test_traces.py` checks every trace against the schema of the trace contract and its reference rule (`tests/work-bff/tracecontract.py`).

#### The notices of debug

`api/debug.py`, `features/debug/`. **Debug begins for an answer only where its notice was on the page when the person sent the message.** So nothing is recorded that was not announced before.

- **The proof.** Each notice has the id of its release. Once its words and the sentence above them stood together for two seconds at a stretch completely in the visible part of the window, with nothing over them, in a tab that is shown (`features/debug/shown.ts`), a new message, an edit and a new answer name it in the header `X-Papaia-Debug-Notice`, several with commas. The ids are taken when the person sends, not once the files are uploaded. `trace_debug.start` begins debug only under a release that is named; any other answer is measured as in `quality`. That holds for a page opened before, an older version of the page, and a second window. `NOTICE_SHOWN` in `trace_debug.py` and `trace_central.py` says that the workplace has the notices; with `False` the API answers 404 and no release has an effect. It is no setting. What was read counts as long as the same notice says the same beside the same conversation. Another release, another statement (files can be read now, for example), another case, another conversation or view, a new load and half an hour in the background, by the clock, begin anew. The notice still has to be on the page when the person sends. For the first question of a new conversation that of the page it was written on counts. **Limit:** somebody else at the same signed-in device has not read it. The header is no secret and gives no right: it only lets debug begin that is on anyway. A step that goes on after a decision belongs to the answer it began with.
- **One notice** stands above every page, before the first input and without a way to close it: what it means ("Was Sie schreiben, wird aufgezeichnet und ist für Zuständige lesbar."), and the cases that apply: all users with the end, all of one's own conversations, this conversation. Everything else is folded, the only place where people are told: what is recorded, also the instructions to the model with what they hold, who can read it, that it is deleted after 14 days at the latest (the period of the receiver), in backups only when they expire, whether single conversations can be left out (`can_exclude`), the number, the time that is left, and the ways to end debug or to leave the conversation out.
- **What people write** has the class of `WORK_TEXT_DATA_CLASS`, `internal` by default. So it can be read under debug of all conversations too, personal things included. An installation that does not want that raises `WORK_TEXT_DATA_CLASS` to `personal`, with the effect on models and tool servers named under [data class of model requests](#data-class-of-model-requests).
- **What the notice says is readable** comes from work-bff (`readable` in `GET /api/v1/debug`, `trace_content.readable`): it follows from `WORK_TEXT_DATA_CLASS`, `WORK_FILE_DATA_CLASS`, `WORK_MAIL_DATA_CLASS` and the limit of the release, and the page names nothing of its own. Where files are `internal`, for example, it does not say that they are redacted. The traces judge the texts by the same functions, and a test compares both for every class below, at and above the limits.
- **The switch** for one's own stands in the notice while there is one, otherwise folded below the composer: for this conversation unless the person chooses all. After the end it says why it ended, and whether debug of all goes on. Another window finds the switch with its next look.
- **Small windows.** With the notice, the composer is in view and a third of the window is left for the messages, also at 320 × 640; `scripts/browser/notice-check.mjs` measures it.
- **Open pages** ask `GET /api/v1/debug` every 30 s while they are visible, and at once when they become visible again. So a notice comes up, and goes after an end by hand, within 30 s plus the answer; one that ends by time goes to the second, by the time left that work-bff names and not by the clock of the browser. Until it comes up, the page names nothing and nothing is recorded. While work-bff does not answer, the last state stays until its end.
- **Reading them is no activity of the person**: it does not prolong the session, and an ended session does not take the page to the sign-in.
- **The second person** gets a line above every page while a request waits for them, with a link to *Verwaltung › Telemetrie*. The workplace sends no message: they see it when they open it.

#### Content in debug

`work_bff/trace_content.py`. Under a release of debug, `chat` holds the messages a model call got and what came out of it (`gen_ai.input.messages`, `gen_ai.output.messages`), and `execute_tool` the arguments and the result (`gen_ai.tool.call.arguments`, `gen_ai.tool.call.result`). The workplace judges every text before it leaves. One that may not be shown is replaced by the notice of the contract, which names its level; the rest of the span stays. `papaia.data_class` is the highest class of what is still shown, or, with nothing left, of what was replaced, and `papaia.redaction.reason` says why.

- **The class of a text** is that of where it came from: of a message of the person the class of typed text when it was written (`messages.data_class`), of the text of files and of mail theirs, of a tool result the class the server named, else the highest its server may hold. A class off the scale is not known. The instructions of a step are judged in parts, for the traces alone: `internal` is what the organisation wrote (the rules with the date, `WORK_SYSTEM_PROMPT`, its templates, the approved notes of servers); at least `personal` what a person wrote about themselves or for their own work (about themselves and the answer style in the settings, a template of their own, the name and instructions of a project), and also the table of an analysis, the files of a project and an open mailbox, which have the class of files or of mail if that is higher. The class a model request names is not touched by this.
- **What the model wrote**, its answer and the arguments of its tools, has at least the highest class of everything it saw in that call, also of what is replaced. Otherwise an answer could repeat a text that is hidden next to it. The result of a tool has at least the class of its arguments, which it may repeat. The class is kept with the answer and holds when it comes back as history, and with a write that waits for a decision.
- **The memory of the platform.** The gateway adds its entries and does not tell which, so the class of an answer it went along with is not known, and the answer is replaced. That holds for the rest of the conversation, whose history has the answer in it. To see answers, switch the memory off for a conversation before its first answer. The entries themselves are never sent, in no mode: the workplace does not get them.
- **From before the release** (`no_release`): messages, answers and tool results that were not written under this release, also where they are sent along as history. Each message keeps the release it was written under (`messages.trace_debug_id`). Answers from before the receiver was configured have no known class: without one the workplace does not keep it. So do answers from before migration 0016, so an answer that has one in its history is replaced too: a new conversation shows more.
- **Never sent:** pictures and files (of a file only the text read from it, with the class of files), `data:` addresses and long runs of encoded bytes inside a text, what the model thought before its answer, titles, the key the workplace adds to a write, and names of tools and ids of calls the model made up.
- **Credentials** (`work_bff/trace_credentials.py`): passwords, tokens, keys, codes and cookies are left out of every text, whatever its class, for debug of one's own and of all alike. First the names of fields decide, in JSON also within a text, and the names of columns in tables of JSON, CSV and Markdown, whose whole column goes; in a list the value goes that follows its name, as in headers and the arguments of a program, unless the list names columns or fields; then patterns for text, XML, addresses, headers and keys. In place of the value stands `(credential left out)`, which changes no class. Where one is suspected that cannot be told from the rest, the whole text is replaced (`data_class`, level unknown), and the answer that saw it counts as unknown. What was found is looked for word by word in all texts of the answer and the history sent along, from 6 characters on, also in those from before it got its name: in debug the content of an answer is made when it ends or waits for a decision, so after a crash its calls are missing. The values are kept in memory alone. The model gets everything unchanged.
  A message that holds a credential without what names it is kept as of an unknown class (`messages.data_class`; no class the model gateway is asked with follows from it): once the naming text no longer goes along as history, nobody would find it. While it is in the history, the answers after it are replaced; a new conversation shows them again. Nothing of the credential is stored for this.
  Beside a name like "Passwort" any word that is not among the usual ones (`_FOLLOWS`) counts as a value: better a word too many than a password. Where the sentence goes on behind a value, its first such word is also looked for by itself, from 6 characters on and whatever it looks like, so now and then an ordinary word is left out of the whole answer. In the headers `Authorization`, `Cookie` and `Set-Cookie` each value counts by itself in the same way, without the kind of sign-in, the names and attributes such as `Path` or `lang`. **Limits:** of several ordinary words the later ones when they are repeated alone, other words for it ("Losung: …"), a login without a name, an ordinary word behind a name in a list that by its own name holds those of columns or fields (`"fields": ["password", …]`), an answer from before debug was switched on that repeats one whose name no longer goes along, a value sent in a message of its own after the question for it, one the person types again later without its name when what named it no longer goes along, one that gets its name only after the decision on a write, and one the model changes, for example backwards or in pieces. No pattern finds every one. The work is split between messages and pieces; beyond about 2 million characters or 200 values of an answer its class counts as unknown.
- **Memory.** The texts of all answers under way may take 64 MiB in debug, those of one answer a quarter of it. Beyond that the texts of this answer are replaced (`data_class`, level unknown); its measurements stay, and the log says so once per answer. The same holds after an error while texts are looked through: the log names its kind alone, and what the person gets and what is stored stay as they are. In both cases, and beyond the 2 million characters or 200 values above, every message this answer saw is kept as of an unknown class, because nobody can say any more which one repeats a credential. An answer that has ended or waits for a decision holds nothing.
- **Length.** A field holds 65,536 characters. Longer texts are cut before they are encoded, the longest first and never inside a character; with very many messages the oldest are left out, and a remark says how many. At most the newest 400 messages and about 131,000 characters of a call are looked at for this, because it holds up the one process. That bounds what is recorded, never the class: the answer counts with everything the model saw. What waits to be sent is limited to 32 MiB, beyond which a span goes without content, and a request to 3 MiB.
- **Right before sending** the workplace asks again, for every request with content: the release stands by its real end and by work-db, `approvals.four_eyes` read anew where one person released it alone, the conversation was not [taken out](#deletions-of-traces), and the platform is not halted. Of a conversation that is no longer in work-db, whatever process removed it, no span leaves at all. Otherwise all content of the span is replaced, with `no_release`, `excluded` or `halted`; so it is when one of these cannot be read. Switching debug off and deleting a conversation also replace what waits at once and cut off a request that carries such content. **Limit:** what ends by itself while a request is being sent, for at most 10 s, is not called back.
- **What debug of all shows.** With the highest class `internal`, answers show only where the model saw nothing above it. An answer is replaced for everybody who wrote about themselves or the answer style in the settings, in a conversation with a template of their own, a project, a file (by default the highest class), a mailbox or an analysis, after a tool result above `internal`, and always where the memory of the platform is on. What stays is the question, the rules, the measurements and the error codes. To look at an answer, use debug of one's own, which shows up to `personal`.
- **Errors and logs.** An error while content is made or judged is logged by its class and costs the content, never the answer. No text of a conversation is logged. With a receiver of traces the log therefore names the error of a model service or of a JSON-RPC answer by code and status alone: its words may repeat what was sent. Without a receiver they stay in the log as before.

`tests/work-bff/test_trace_content.py` puts a marker into one source at a time and looks for it in everything that is sent and in every log line down to `DEBUG`.

#### Debug of one's own conversations

`work_bff/trace_debug.py`, `api/debug.py`. A person switches debug on for one of their conversations or for all of them. The spans of answers that begin afterwards have the mode `debug` and name the release: scope `own`, until when content may show, the highest class `personal` and the number of the conversation. They hold the [content](#content-in-debug) of the calls.

- **Who.** The signed-in person, for their own conversations; no role gives access to another person's.
- **End.** After 24 hours, by hand, or with a change of the trace mode. By hand also while the platform is halted; switching on is refused then. The end is set when it is switched on and never moves: switching on again leaves it as it is. All conversations under "all" share its end. The spans do not say it, because it would show which conversations belong to one person and lead to the audit row of the switch: with the scope `own`, `papaia.debug.expires_at` is the next full hour after the end of the span plus one hour. The workplace alone knows the real end and asks it for each span. What has ended is written down within a minute and does not come back when the clock is set back. Deleting a conversation ends its debug also for an answer under way. While the mode is `off` it cannot be switched on, and switching the traces on again does not bring it back.
- **Not in hindsight.** An answer belongs to the release it began under (`messages.trace_debug_id`); one that was being written or waited for a confirmation stays in `quality`. Each span asks whether the release still stands: after its end the rest of an answer is sent as in `quality`.
- **Number.** Eight digits, drawn at random for each conversation and each time it is switched on, never derived and never given twice while it is kept. The person passes it on to have the trace found; the trace names nobody. It is in no audit row. Under "all" a conversation gets its number with its first answer, or when it is switched on by itself.
- **All and one.** Switching off one conversation also takes it out of "all", which goes on for the others; each conversation comes under "all" once. Switching off "all" ends all debug of the person's.
- **Kept** in `trace_debug_own` until 14 days after the end (a check each minute removes older rows, without a receiver until none is left), so that the number can still be read; before that it goes with the conversation and with the person's data. Like the ids of the traces it is not in the person's export.
- **Never in the way of an answer.** An error here is logged by its class, and the answer is measured without debug.
- **Audit.** `set_own_debug_on` and `set_own_debug_off`, naming the conversation or the setting `own_debug`.

#### Debug of all conversations

`work_bff/trace_central.py`, `api/telemetry.py` (`…/debug`), the second card of *Verwaltung › Telemetrie*. An administrator asks for it with a reason; once released, the spans of answers that begin afterwards have the mode `debug` with the scope `central`, the end and the highest class of `WORK_TRACES_CENTRAL_MAX_CLASS`. They hold the [content](#content-in-debug) of the calls.

- **Four eyes.** `approvals.four_eyes` of the platform decides, read from the platform catalogue through papaia-kit (`four_eyes_required`, `review_decision`); the workplace has no setting of its own. While it is on, always in the security profile `kritis`, a second person releases the request, and the person who asked is refused with `PK-REVIEW-SELF`. While it is off, the administrator's request releases itself, and the audit row carries `selbstfreigabe`. Without a catalogue, or when its file cannot be used, a second person is needed, also where the last valid catalogue said `off`.
- **The second person** holds `WORK_CONFIRM_ROLE`, by default the platform's role `papaia-confirm` ("Bestätigung"), which the core puts into the workplace's tokens, and `WORK_USER_ROLE` to sign in. They get the page with this card alone. Where the setting is empty or names the administrators' or everybody's role, there is no central debug; the start logs it, and the page says so.
- **End.** After 7 days, less a minute for clocks that differ, or 3 when it is released within 3 days after work-db was made; the end is set with the release and never moves. By hand by an administrator or the second person, also while the platform is halted; asking and releasing are refused then. With a change of the trace mode; `off` allows neither request nor release. And what one person released alone ends once four eyes are on, for answers under way within 30 seconds (the kit's reader looks at the file that often), and does not come back when they are off again. The same when the setting cannot be read; the page names the one or the other.
- **Highest class.** `WORK_TRACES_CENTRAL_MAX_CLASS`: `internal`, or `personal` once the organisation has settled that with its data protection. Any other value counts as `internal`, and the start logs it. A release keeps the class it was released with: a higher setting counts for the next one, a lower one from the restart on. The receiver has a limit of its own; content shows only where both allow it.
- **Requests.** While one waits or a release runs, another one is refused. A request lapses after 7 days and with a change of the trace mode. Its reason should name nobody; it is forgotten 90 days after the end, and with the data of the person who wrote it. Both also hold where the receiver was taken away: what is open then ends at its time.
- **Debug of one's own goes first** where both apply, because only its traces hold the number the person passes on.
- **Audit.** `request_central_debug`, `approve_central_debug` (also refused ones), `decline_central_debug`, `end_central_debug`, and as rows of the service `lapse_central_debug` and `end_central_debug_expired`, `…_four_eyes`, `…_unreadable` and `…_mode`. They name the request, not its reason. `trace_debug_central` keeps the requests; the names in it go with the data of the person.

### Deletions of traces

`work_bff/trace_deletions.py`. With `WORK_DELETIONS_SECRET_FILE` the traces of a deleted conversation are deleted at the receiver (`POST /v1/deletions`), and people can take a conversation out of debug of all.

- **No id is lost.** `conversation_traces` has a row for each trace from the start of its answer on. When a conversation goes, the database itself empties `conversation_id` (`ON DELETE SET NULL`), in the same transaction and whoever deletes it: the person, the erasure of a person, the retention period, the mail module or a command of the core. A row without a conversation is a deletion to send. The same happens in the transaction that removes answers of a conversation that stays, a new answer in place of the last one or an edit, for answers that began under debug (`measures_only` is false, also where nobody knows). With them goes the old text of an edited message: it stands only in the traces of answers after it, because earlier answers never saw it. The trace of an answer that began without debug holds measurements alone, also when debug begins while it is written. It stays with its rating, which tells why the answer was replaced, and goes with the conversation. So deleting in the workplace neither waits for the receiver nor fails with it.
- **Twice.** A background task sends what is due, up to 1,000 ids in a message, until the answer is 200, and five minutes later once more in the same way; only then the row goes. The step stands in work-db and outlives a restart. A receiver that is away is asked again after 1 s up to 5 minutes; a message the receiver does not delete for any other reason (pending, an error, too long an answer) goes behind the others and is sent in smaller and smaller parts, so that one trace never holds up another. What fails again and again is tried on and never forgotten; the log says how many traces that are. Deletions by other processes are found within 30 s.
- **Nothing follows.** Right before sending, spans and ratings of traces without a conversation are dropped, also of an answer still being written. When work-db cannot be asked, spans are dropped, which the log says once per outage, and ratings wait.
- **Taken out of debug of all** (`POST /api/v1/conversations/{id}/debug/exclusion`): what was recorded of the conversation is deleted, its later answers show with their measurements and replaced content (`excluded`), also an answer that waited for a decision. It cannot be taken back: later answers carry the history. Taking out a conversation again deletes what debug of one's own has recorded of it since, whether that is still on or not. Its answers so far can no longer be rated. Debug of one's own ends for it as well, and "all" does not cover it any more, now or later. The person can switch it on again for this very conversation only; the switch says that it was left out, and nothing from before shows (`no_release`). The administration can switch it off (*Verwaltung › Telemetrie*, `trace_settings.exclusion`); then the notice says so, and what was taken out stays out.
- **The mode "Aus"** and the platform halt do not stop deletions.
- **Access and erasure.** The export of a person (`papaia.work-export/1`) names, only where there is some, the ids of the traces of each conversation (`traces`), that it is left out (`debug_excluded`), debug of their own (`debug`) and what they did themselves about debug of all (`debug_of_all`), never what somebody else did. The records behind the ids are at the receiver; the operator looks them up there. The storage declaration keeps its categories: the ids and the rating belong to `conversations`, debug to `settings`, so the receipt of the erasure stays as it is. `tests/work-bff/test_export_telemetry.py` fails for a new table, or a new column of these, that is neither exported nor left out for a reason.
- **Backups.** A backup of the receiver still holds deleted traces until it expires. The telemetry add-on repeats the deletions after its own backup is restored. After a backup of work-db is restored, the erasure journal deletes the conversations again, and with them the traces that work-db knows.
- **After a restore of work-db** the backup does not know what was switched off, ended or taken out since. So `post-restore` (`trace_mode.after_restore`) switches the traces off, which ends every debug, and takes every conversation of the backup out of debug of all. *Verwaltung › Telemetrie* says so with the time, until an administrator chooses a mode. Nothing of that happens where no receiver is set and work-db holds nothing of the add-on. The sessions end first and in any case. None of this keeps the core or the workplace from going on: `post-restore` notes what is due (a row in `erasure_state`, or the file `.traces-after-restore` in `WORK_ERASURE_LOCAL_DIR` where work-db does not take it) and succeeds. What failed is done at the start, and then tried again every minute. Until it is done, the traces of the process are held: nothing is sent, no debug and no mode can be switched on (`409`, `traces_held`), and the page says why. Deletions at the receiver go on. A process that runs beside the command takes the mode over before it sends anything, when the page of the administration is opened, and at least every minute. **Limits:** the core runs `post-restore` only with its profile `lifecycle`; a database that is restored without the core (`papaia-ctl`) is not noticed. Where neither the row nor the file can be written, only the log says so, and debug of the backup goes on until its own end. Traces from after the backup are not known to the restored work-db: when their conversation is deleted later, they stay at the receiver until their period ends, 14 days for debug and up to 90 days for measurements alone.
- **Limits.** What the memory of the platform took from a text is not part of this: it is kept and deleted there. Without the receiver or the secret the rows wait, also those of conversations deleted meanwhile; the start logs how many there are, and the page says it while there is a receiver. They are sent once both are set again. If the receiver is given up for good, its data has to be deleted there. A receiver that is replaced gets the deletions of the earlier one and answers 200, because it does not have these traces.
- **Audit.** `exclude_from_debug`, `set_debug_exclusion_on` and `set_debug_exclusion_off`.

### Ratings of answers

`work_bff/ratings.py`. With `WORK_RATINGS_SECRET_FILE` beside `WORK_TRACES_URL` a person can rate the answers in their conversations with a thumb up or down, change the rating and take it back (`PUT /api/v1/conversations/{id}/messages/{message}/rating`). Without one of the two settings, and in the mode "Aus", there are no thumbs and the route answers 404.

- **Which answers.** Finished ones (`complete`) with a trace of the current period: as for the traces, switching on again applies to new answers alone. Where a write had to be confirmed, two stored messages are one answer with one trace; the later one has the thumbs, and none while the write waits. An answer generated again or for an edited question is a new one and begins without a rating; that of the removed answer stays at the receiver unless the answer began under [debug](#deletions-of-traces).
- **What leaves.** `{"trace_id": …, "rating": "up" | "down" | "withdrawn"}` to `/v1/ratings` of the receiver: no person, no conversation, no content. It signs in as `work` with the secret for ratings, which is read for each request; the address and the CA are those of the traces.
- **What stays.** `messages.rating`, for the person's own view. It is in the person's export and goes with the conversation; at the receiver it goes with the [deletion of the trace](#deletions-of-traces). A rating writes no audit row, which would name who rated, and does not change the conversation's place in the list or its retention.
- **Sending.** In the background, one after the other, the newest rating of a trace alone; up to 1,000 wait in memory. While the receiver is away or the secret cannot be used, they are sent again after 1 s up to 5 minutes. One the receiver fails on (500) goes behind the others; one it refuses is dropped, and so is one nobody took for an hour. *Verwaltung › Telemetrie* says when the secret cannot be used. A restart loses what waits, and the receiver does not tell whether it found the trace. So the page thanks and never says "saved". "Aus" drops what waits and cuts off the request under way.
- **The platform halt** does not stop it: an answer can be rated, and the rating passed on, also while the platform is halted. It runs no tool and no model and deletes nothing.
- **Front end.** `features/rating/Thumbs.tsx` knows neither conversations nor the API and takes its texts from outside, so that it can move to papaia-kit; `features/chat/AnswerRating.tsx` ties it to an answer. The kit's sprite has no thumb yet, so the component draws it itself: the one exception to D37 in [kit-integration.md](kit-integration.md), until the sprite has both symbols.

### Errors

Every error answer of work-bff is the kit's envelope `error.v1` (`application/problem+json`): a code (`PK-*` of the kit or `WORK-<AREA>-<NR>` of the workplace), its class, the status and the request's correlation id; title, message and hint come from the kit's catalogue in the language of `Accept-Language`, which work-web sets to the person's language.

- **One translation table** (`errors.py`): routes, `MailError`, `McpError`, `LLMError`, `TurnError` and `DatasetError` keep their internal codes. `TABLE` translates source, internal code and path into envelope code and status; the handlers in `error_handlers.py` use it for every exception, for the framework's own answers (route not found `PK-ACCESS-001`, method not allowed and validation `PK-INPUT-001`) and for unexpected failures (`PK-INTERNAL-001`). Internal codes and details (a mail server's reply; the model service's error text, but not [with a receiver of traces](#content-in-debug)) are logged with the correlation id and never sent.
- **Path-dependent codes** are translated where the path is known (`WorkError.of(..., path=...)`): a mail connection failure while an account is saved (`WORK-MAIL-002`) or while it is used (`WORK-MAIL-101`), a model failing on the list (`WORK-CHAT-101`) or on a call (`WORK-CHAT-003`), a JSON-RPC error of a tool call (`WORK-MCP-004`) or of a listing (`WORK-MCP-101`), an issuer mismatch at discovery (`WORK-MCP-005`) or on the return from a sign-in (`WORK-AUTH-002`).
- **Only the workplace's own session answers 401** (`PK-AUTH-001`). A token refused by an integration is `WORK-MCP-102` (403), so work-web does not start a new sign-in.
- **A tool call a server of the installation refuses with an HTTP status** is shown with the code of the error envelope in the body, if it is one of `PK-ACCESS-001`, `PK-CLASS-001`, `PK-HALT-001`, `PK-IDENTITY-001`, `PK-INPUT-001`, `PK-RATE-001`, `PK-UPSTREAM-001` (`mcp/toolbox.py`). Only the code is taken, never the body's text; without one, and from a foreign server, the status decides (`WORK-MCP-102`, `WORK-MCP-101`).
- **The module API for papaia Me** (`/api/me/…`) answers with the error body of the personal-area contract instead (`status`, `code` such as `stale` or `step_up_required`, `correlation_id`, and where they apply `module_code` with the kit's code, `etag`, `max_age` and the field errors), since papaia Me reads it; see [Personal settings in papaia Me](#personal-settings-in-papaia-me).
- **Streams, stored answers and redirects**: `turn.failed` carries `code`, `class`, `correlation_id` and the `data_class` of the refused call, `tool.finished` carries `error`, `error_class` and `correlation_id`, `connection.required` carries `code` and `class`; stored answers and tool lines carry code and class (rows from before the envelope hold internal codes and are translated when read). A sign-in at a provider that did not complete returns with the code and `ref=<correlation id>` (`/verbindung?result=…`, `/connections?mail=…`).
- **work-web** (`api/client.ts`, `lib/errors.tsx`): every request carries `X-Papaia-Correlation-Id`; error bodies are checked with `parseEnvelope`, and an answer without an envelope (a proxy's page) gets the kit code of its status. Views show a failure only through `displayTextFor`: what happened with its consequence, what to do and, where the id is known, `Kennung: …`; received texts are never shown. A refusal by class (`PK-CLASS-001`) also names the data class of the request ([Data class of model requests](#data-class-of-model-requests)). A tool line shows the first part while collapsed and the whole message when open. Behaviour still follows the status (401: new sign-in, 403 on `/api/v1/me`: no access, 404: not found, below 500: no retry) and the event `connection.required`.

### The kit's frame

Every page stands in the frame of papaia-kit ([kit-integration.md](kit-integration.md) §6): work-bff writes it with the document, work-web renders only the content inside it. work-bff has the route table, the texts and the shell input (`frame/`), and the routes the frame expects (`frame/routes.py`); nginx and the Vite dev server forward `/_kit/` and `/me` to it.

- **The shell input** (`frame/shell.py`, `papaia.shell-input/1`, checked by the kit before rendering): module `work` ("Arbeitsplatz" / "Workplace", symbol `work`); the platform catalogue from `AppState.catalog` (the kit's `ServicesReader` on `WORK_MCP_DIRECTORY_FILE`) as plain JSON, or none, in which case `WORK_INSTALLATION_NAME` is the branding (a catalogue the kit refuses is left out with a warning); the person's name and roles (control characters removed, labels cut at 200 characters, roles the shell cannot show left out); language, language setting and appearance from the `PreferenceSource`; the sidebar from the cookie `pk_sidebar`; the session's CSRF token in every form; title, primary action and "Weitere Aktionen" from the route table; the navigation (*Arbeiten*: *Analysen*, *Post* with mail, *Konten und Anmeldungen*, *Einstellungen* without papaia Me in the catalogue; *Verwaltung* for `WORK_ADMIN_ROLE`), whose current row is the page's own or none; and the panel.
- **The group *Verwaltung*** has the entries and the wording of the kit's administration map (`contract/admin-map.yaml`, the same in every module; `tests/work-bff/test_frame.py` compares the texts): *Anbindungen freischalten* / *Enable integrations* at `/admin/integrations` (the page of one server below it, `/admin/integrations/<id>`, marks the same row), then *Audit-Log (in Manager)*, the manager's target `audit` of the catalogue with `?module=work` (the kit's `entry_url`); the kit adds "(in Manager)" and the manager's symbol, and the row is left out while the catalogue names no such target. The workplace has no emergency stop and no administration settings of its own, so the map's rows *Not-Aus* and *Einstellungen* do not appear.
- **The way back** (`?from=<module>:<target>:<key>`, kit `contract/pages.md` §1). A link from another module names its object; work-bff resolves the value with the kit's `resolve_from` against the catalogue and puts `page.back` into the shell input, so the page header shows "Zurück zu <module>" in the kit's breadcrumb, linking the object in that module. A stopped module gets the same text without a link. Any other value (unknown module or target, a key the target's pattern does not take, a slash, an address) and every value without a catalogue are ignored: no breadcrumb, no message. Once the router opened another address, the front end does the same with the kit's `resolveFrom` (`src/work-web/src/frame/breadcrumb.ts`) on the user interface entries `GET /api/v1/frame` hands over (`catalog`, read again with the kit's `readCatalog`), and writes or removes the breadcrumb with the kit's markup.
- **The page list** `ui/pages.yaml` (`papaia.pages-part/1`, kit `contract/pages.md` §3) lists every page of the route table with its kinds, the test person, whether it needs another module, its target and primary action, the state "Kein Zugang", and the guided paths (`leitweg`); `signed_off_by` names the product owner's sign-off, which is still open. `tests/work-bff/test_frame.py` checks it with the kit and against the route table, `tests/work-bff/test_ui_entry.py` its targets against the catalogue entry and its group *Verwaltung* against the administration map (`unmapped_admin_pages`).
- **The panel** (`frame/panel.py`): the person's newest 50 conversations with the filter of the conversation list (`db.listed_conversations`: no conversations of analyses or mailboxes), grouped by the kit's `panel_period` in `WORK_TIME_ZONE`, each with the actions rename and delete (links to `/c/<id>/rename` and `/c/<id>/delete`, the dialog page of pattern 5), "Alle" linking `/c`; the row of the conversation the page shows is current. Without script these rows stay and every link works.
- **The panel in the front end** (`src/work-web/src/frame/ConversationPanel.tsx`, `panel.ts`). Once the first list of conversations (`GET /api/v1/conversations`, the cached list every page shares) arrives, the front end owns the children of `[data-pk-panel-body]`: the rows work-bff wrote go in a layout effect, before the browser paints, and the front end renders the kit's markup there (`h3#pk-panel-g<n>` per group, rows with `aria-current`, the actions menu with `panelRowActionsLabel`), grouped with the kit's `panelPeriod` in the zone `GET /api/v1/frame` names (`time_zone`) and the labels of `panelGroupLabel`, at most 50 rows. A new conversation, a new title (the person's or the partner's), a deletion and a new answer (the conversation moves to *Heute*) change the cached list, and the panel follows without a new document; the groups follow midnight. `pkShell.update({panelCurrent})` and the front end mark the same row. `tests/fixtures/panel-body.de.html` is the body work-bff writes for the conversations of `panel-conversations.json`; the front end's rows for the same data must equal it (pytest and vitest).
- **Announcements.** A change of the list is said in the frame's status region only when the person made it: the pages that create, rename or delete a conversation open the next page with an announcement in the router's state, which the bridge shows as a toast of tone `success` in `#pk-toasts [role=status]` after `pkShell.update` said the page's title (renaming and deleting an analysis do the same). Titles the partner gives, new answers and changes from another tab are not announced.
- **Renaming and deleting** (`features/chat/ConversationPages.tsx`) load no new document: the cached list and conversation change, then the router opens the conversation or the start page. `/c/<id>/delete` is the kit's pattern 5 (`DestructiveDialog` in `frame/dialog.tsx`, the markup of `tests/fixtures/delete-dialog.de.html`); the route table marks it as `dialog`, so the bridge leaves the focus on "Abbrechen" instead of moving it to the title.
- **The main region** holds `#work-root` with the kit's loading state (pattern 7, shown after 0.3 s); React mounts there (`mountWork` in `src/mount.tsx`, called by the entry `src/main.tsx`; each mount has a query cache of its own and takes it away again with its tree) and its first render replaces the loading state.
- **The bridge** (`src/work-web/src/frame/`). `GET /api/v1/frame` gives the route table in the person's language; the front end matches a path against it as work-bff does (`{name}` is one segment). After each change of route it calls `window.pkShell.update({title, navCurrent, panelCurrent, focus})` (the kit's `shell.js`); a title that comes with the data (a conversation, an analysis, a server, the result of a provider's sign-in) follows through `useFrameTitle` without moving the focus. Plain clicks on links of the frame's navigation and panel to a page of the route table open in the router (no modifier, no other target; the switcher, brand, footer and account menu stay with the browser), and the drawer closes with `pkShell.closeDrawer({focus: false})`. Once the router opened another page, the front end owns `.pk-actions` of the page header and renders that page's primary action and "Weitere Aktionen" there with the kit's markup (a page of the route table as a router link, a download such as the text export as a plain link).
- **The specimen page** `/_kit/specimen` (the kit's `contract/specimen.md`, checked in a browser by the kit's `pk-conform` and `pk-audit`). work-bff writes the frame with the workplace's navigation, exactly the kit's `specimen_panel(lang)` as the panel (the kit's reference images of a module with a panel compare it, so the person's conversations never appear there) and the kit's reference content `specimen_body(lang)`, followed by the hidden element `#work-specimen`; `check_specimen_markup` finds every hook once in that HTML (`tests/work-bff/test_specimen.py`). The contract asks a module to show its own components: where the workplace has them in the kit's markup, the front end renders them into the section under the same hook (`frame/SpecimenParts.tsx`: the actions menu in `menu-open`, the dialog of a deletion in `dialog-destructive`, a list of conversations in `list`, the badges, a date and a number of pattern 9 in `datetime` and `number`, the four toasts and the inline messages, and the states empty, loading, skeleton and error); `mountWork` renders that tree synchronously, so the sections are the front end's before the page has loaded, which is when the browser check reads it. The toast with an undo action keeps the kit's markup, since the workplace offers no undo; buttons, fields, cards, tiles, the count, the description list and the other dialogs stay the kit's, since no component of the workplace sets them apart (`tests/work-web/frame/SpecimenParts.test.tsx`, on `tests/fixtures/specimen-body.de.html`). `scripts/serve-specimen.py PORT` runs work-bff for the browser checks on `127.0.0.1` (SQLite in a temporary folder, the development sign-in of the kit's reference person, synthetic conversations, the kit's reference catalogue and test branding, the build under `/assets/`) and writes a Playwright storage state with the session.
- **One `h1`.** The page header carries the only `h1`; headings inside the pages start at `h2` (`tests/work-web/App.test.tsx` checks the sources).
- **Language and appearance** change through the frame's forms only. `theme-sync.js` (`assets.theme_sync`) switches the appearance without reload; a language change answers `303` back and the next document is in the new language, whose `<html lang>` the front end reads at start. The event `pk:preferences` (another module changed the setting, read from the cookie `pk_ui` once the core service `prefs` is in use) makes the front end take the language and load `/api/v1/me` and the route table again.
- **Styles.** The kit's stylesheet comes first and lives in cascade layers; work-web's stylesheets are not layered and win, so their rules on elements are scoped to `:where(#work-root)` and their class names are none the kit uses. `tokens.css` maps every colour, font and radius of version 0.1 onto the kit's tokens, and the stylesheets use no other (§15 of the concept); `tests/work-web/tokens.test.ts` scans `src/work-web/src` for colour, font and radius literals and style attributes, with an allow list that gives a reason for each entry (only the pill radius `999px`, the value of the kit's own pills). Symbols come only from the kit's sprite, through `Icon` (`frame/Icon.tsx`): the kit's `svg.pk-icon` with `aria-hidden`, the sizes `sm`, `md` and `lg` (`data-pk-size`), `spin` for the turning symbol and `label` for a symbol that stands alone; `tests/work-bff/test_web_symbols.py` checks every name against the sprite of the pinned kit. `#work-root` fills the room below the page header, so the pages of version 0.1 keep scrolling inside it.

- **Forms of the footer and the account menu.** `POST /_kit/sidebar` (`pinned`, `collapsed`) sets the cookie `pk_sidebar` (one year, HttpOnly, SameSite=Lax, Secure with `WORK_COOKIE_SECURE`, `Domain=` `WORK_COOKIE_DOMAIN` when set, else host-only). `POST /_kit/appearance` (`light`, `dark`) and `POST /_kit/language` (`browser`, `de`, `en`) store the person's choice. Each form is `application/x-www-form-urlencoded` and carries `pk_csrf`, the session's CSRF token (`auth/deps.py: form_principal`: compared in constant time, no further fields, no role needed). A missing or wrong token answers `WORK-AUTH-001` (409), a field or value the form does not have `PK-INPUT-001` (400), no session `PK-AUTH-001`.
- **The `303` back.** To the `Referer` when it is a page of the origin of `WORK_PUBLIC_URL`, else to `/`; never to another origin (`//host`, another host, port or scheme, a backslash). Over HTTPS the kit decides (`return_target`); plain HTTP in development gets the same rules in `frame/routes.py: back_target`.
- **Preferences** (`frame/preferences.py`). The routes, the documents and `GET /api/v1/frame` ask a `PreferenceSource`. With `WORK_PREFS_URL` it is `PlatformPreferences` (`frame/platform_prefs.py`, on the kit's `papaia_kit.ui.prefs`): the sign-in reads the person's values (`load_on_login`), every document and the route table compare the etag of the cookie `pk_ui` with the session's values (`current_preferences`) and read `prefs` again when they differ, or once the values are a minute old (`REREAD_AFTER`: the core sets host-only cookies, so the `pk_ui` of papaia Me or the manager never reaches the workplace without `WORK_COOKIE_DOMAIN`; a `pk_ui` that still names the etag the values were read for, such as the workplace's own older cookie, is no reason to read again), and the forms write with `write_preferences` (`PUT` with `If-Match`, one retry after a stale etag), set `pk_ui` (for `WORK_COOKIE_DOMAIN` when set) and put one `papaia.audit/1` row per attempt into the outbox, with the field name only. Every call carries the person's token exchanged for the audience `papaia-prefs` (the exchange of `auth/exchange.py`, cached per person and dropped when a session ends). The values are held per session in memory and read again after a restart. A failing `prefs` never breaks a page: the values last read, else `LocalPreferences`, and no new call for that session for 30 seconds. A form whose exchange is refused, or which `prefs` refuses (403/404: the pairing `papaia-work -> papaia-prefs (rw)` is missing), answers `PK-PREFS-001` (403) and stores nothing in work-db; `prefs` not reachable answers `PK-UPSTREAM-001` (503). The personal settings (`GET`/`PATCH /api/v1/me/settings` and the `settings` of `GET /api/v1/me`, `api/me.py`) answer `locale` and `theme` from the same source with the same fallback, and a `PATCH` of them goes through `PlatformPreferences.set_settings` (one `PUT` with both fields, `system` allowed) before any other setting is stored in work-db; a refusal stores nothing of the request. The module API for papaia Me declares neither field and leaves both alone; the exports keep showing what work-db holds. Without `WORK_PREFS_URL`, `LocalPreferences` reads and writes `locale` and `theme` of the personal settings (the frame's `browser` is `auto` there), resolves `browser` from `Accept-Language` and takes the zone from `WORK_TIME_ZONE`.
- **Signing out.** The account menu (and the button on the profile and settings pages, the same form) posts `POST /auth/logout` with `pk_csrf`: the session ends and the answer is `303` to the identity provider's end-session endpoint with `post_logout_redirect_uri=<WORK_PUBLIC_URL>/_kit/signed-out`, or to `/_kit/signed-out` without identity provider or endpoint. The identity provider's client must allow `<WORK_PUBLIC_URL>/_kit/signed-out` as post-logout redirect. A post without the form ends nothing (`PK-INPUT-001`).
- **The page after signing out.** `GET /_kit/signed-out` needs no session: the kit's page in the language of `Accept-Language`, filled with the installation's name (the catalogue's `branding.name`, else `WORK_INSTALLATION_NAME`) and the checked logo up to 256 KiB, under `default-src 'none'` with the hash of its one stylesheet (`csp_style_source`), `img-src data:` and `form-action 'none'`.
- **Logo.** `GET /_kit/brand/logo` serves `brand-logo` next to the catalogue (`WORK_MCP_DIRECTORY_FILE`, read with the kit's `ServicesReader`) only while its SHA-256 equals `branding.logo_sha256`, it has at most 512 KiB and is PNG or SVG without script; otherwise, and always without a catalogue, 404. Its own CSP keeps an SVG from running anything.
- **The kit's files.** `GET /_kit/0.6.0/{css,js,fonts,icons}/<name>` serves the stylesheets, scripts, fonts and symbols of the installed wheel (`ui_dist_dir()`), only names on the list built from that folder, cached as immutable. It serves local development and the browser checks; in the images nginx serves them.
- **`GET /me`** ("Mein Bereich" without a catalogue): `303` to `WORK_ME_URL`, else to `/settings`.
- **`/settings` and `/profile`** with papaia Me in the catalogue (a `ui[]` item `me` of one of its services): `308` to Me's page of the workplace (`<Me>/groups/papaia-work`) and to Me's account page (`<Me>/account`), `Cache-Control: no-store`; `/api/v1/me` names both as `me_pages`, so the front end leaves for them as well. Without papaia Me both stay the workplace's pages.

### Front-end components

The kit ships markup and classes, no React components. work-web writes its controls, fields, messages, cards, menus, dialogs, toasts, states, tables and lists in that markup, with the class names from `classes` of `@papaia/kit` and the kit's fixed texts; its own stylesheets only place and size them (the tests of `tests/work-web/frame/` check the markup by role and name).

- **`Button`** (`frame/controls.tsx`): `button.pk-btn` with `data-pk-variant` (`primary`, `secondary` by default, `ghost`, `danger`; one primary action per view) and `data-pk-size="sm"` for the small button. `icon` puts a symbol of the sprite before the label; `type` is `button` unless given, so a button in a form never submits it by accident; `busy` disables it and sets `aria-busy`. A router link that looks like a button takes the same class and attributes.
- **`IconButton`**: a symbol alone (`data-pk-icon-only`), ghost and small unless said otherwise, named by `aria-label` (`label`).
- **`Field`**: a field of the kit's pattern 2, `div.pk-field` with the label above the control and tied to it by `id`, then the hint and the error as paragraphs whose ids the control's `aria-describedby` names (the error first, which also sets `aria-invalid`). A required field says "(Pflicht)" / "(required)" in its label and gets `required` and `aria-required`. The control is a render function that receives these attributes, so the field fits an `input`, a `select` and a `textarea` alike.
- **`Check`**: a check box inside its label in a field of its own, the hint below it and linked; a setting that is on or off keeps `role="switch"` on the same box.
- **`Notice`**: the inline message `div.pk-alert` with `data-pk-tone` (`info`, `success`, `warning`, `error`), the tone's symbol, the text and at most one or two buttons after it. An error is announced at once (`role="alert"`), the other tones politely (`role="status"`); a result line the page shows after an action of its own passes `role="status"` also in red.
- **`Badge`**: `span.pk-badge` with a tone (`neutral` by default) and an optional symbol, for states such as "Verifiziert" or the state of an MCP server (`stateTone` in `features/admin/ToolsAdminPage.tsx`).
- **Cards.** A card is `.pk-card`; its heading and one action sit in `.pk-card-head`, the content of a widget in `.pk-card-body`. The sections of the settings, the profile and the help, the forms of the administration, the parts of an analysis and the widgets of the start page are cards. The widgets keep their place on the free grid of the start page (`DashboardGrid`).
- **Tiles.** The widget *Dienste* lists the modules as the kit's tiles (`ul.pk-tiles`, `li.pk-tile` with `.pk-tile-symbol`, the link `.pk-tile-link` in `h3.pk-tile-name`, `.pk-tile-go` and `p.pk-tile-purpose`); the link's name is the title alone, and a tile that opens a new tab says so in `.pk-tile-hint`. "Neues Gespräch" moves the focus into the prompt box, so a button stands in the place of its link.
- **Layout.** Rows and columns of controls use the kit's utilities: `.pk-form-actions` below a form (the primary action first, left, Cancel next to it), `.pk-cluster` for a wrapping row 0.5rem apart, `.pk-stack` for a column 1rem apart, `.pk-lead` for the line below a page's heading and `.pk-sr-only` for text only assistive technology reads. Spacing follows the 4 px scale (`--space-*`), and no two controls stand closer than 8 px. Where a field sits in a row or grid with a gap of its own, one rule of that container sets the field's bottom margin to 0.
- **Page header.** Every page has its title in the frame's `h1`, the breadcrumb where the page has a way back, at most one primary action and the other actions of the page under "Weitere Aktionen" (`ActionsMenu`), all from the route table (`frame/pages.py`) and the bridge. Renaming and deleting a conversation or an analysis are pages of their own (`/c/<id>/rename`, `/c/<id>/delete`, `/analyses/<id>/rename`, `/analyses/<id>/delete`), the export of an analysis an entry of its "Weitere Aktionen"; no page edits its title in place.
- **Menus and popovers** (`frame/parts.tsx`). `ActionsMenu` is the kit's `details.pk-menu`: a ghost symbol button as `summary`, then `ul.pk-menu-panel` with `.pk-menu-item` links, buttons in forms that post with `pk_csrf`, or buttons of the page (`onSelect`, which closes the menu first); `data-pk-destructive` marks the red entry. It serves "Weitere Aktionen" and the row actions of lists and tables. `Popover` puts a small form into the same menu instead of entries (the filter of an analysis, the tools of the composer): its panel `div.pk-menu-panel` is a group named by `panelLabel`, exists only while open and gets `close` for its own buttons. The kit's `shell.js` closes every `details.pk-menu` on Escape, on a click and on the focus outside and returns the focus to the summary; `Popover` does the same on Escape where `shell.js` has not.
- **Dialogs** (`frame/dialog.tsx`, patterns 2 and 5): `dialog.pk-dialog` with the question as heading, one sentence on what follows and the buttons in `.pk-dialog-actions`, the safe one first with the focus. `DestructiveDialog` deletes one object ("Abbrechen", "Löschen"), `ConfirmDialog` asks before an action on more than one object or a reset, `DiscardDialog` before unsaved changes are left ("Weiter bearbeiten", "Verwerfen"). Over a page a dialog opens modal, Escape and a click on the backdrop cancel it, and the focus returns to the control that opened it. A page that is itself a dialog (pattern 5 on its own address) shows it in place. The front end asks no question with `window.confirm`.
- **Toasts** (`frame/toasts.tsx`): `useToast()(tone, text)` below `ToastProvider` writes the kit's toast (the tone's symbol, `p.pk-message-text`, "Meldung schließen") into the frame's region `#pk-toasts`, a confirmation into `[role=status]`, an error into `[role=alert]`. A confirmation stands 6 s, longer while the pointer or the focus is inside it; an error stays until it is closed. The span `[data-pk-announce]` the kit keeps in the same region stays untouched. Results of an action that leaves the page (a pin, a sent mail, saved defaults of the tools, an announcement after a change of the conversation list) are toasts; a result that belongs to a form stays its inline message.
- **States** (`frame/states.tsx`, patterns 6, 7 and 8 and the kit's five states). `Loading`: nothing for 0.3 s, then the turning symbol and "Wird geladen …", after 10 s also "Das dauert länger als üblich.", after 30 s the failed load with "Erneut versuchen" (`onRetry`); `delay={0}` where work-bff showed the loading state already. `Skeleton` stands in for lists and cards. `EmptyState`: a symbol, one sentence, at most one action as a secondary button; `compact` in cards and widgets. `ErrorMessage`: what happened and its consequence, what to do (or "Erneut versuchen"), and "Kennung" with the request's correlation id and its copy button. `StatePage` writes "Kein Zugang" and "Nicht gefunden oder nicht erlaubt" as the page (title in the frame's `h1`, through `NotFound` and `NoAccessPage` in `frame/parts.tsx`), `StateLine` the states without a page of their own (not set up, not reachable, session expired) as a line in the page.
- **Tables and lists** (`frame/lists.tsx`, pattern 1 and the component list). A table is `table.pk-table` in `TableScroll` (`div.pk-table-scroll`, focusable and named); `HeadCell` gives a sortable column its sort button and `aria-sort` (`useSorting`), numbers stand in `td.pk-num`, the row actions in the last column (`ActionsHead`, `ActionsMenu`), and from 50 rows on `Pager` shows the range in the kit's words ("1–50 von 120") with "Vorherige Seite" and "Nächste Seite". `List` and `ListRow` write `ul.pk-list` of `li.pk-list-row`: symbol, primary line, meta line, and a badge or one action at the end; a `pk-list-link` in the primary line makes the whole row one link. A choice of a few options shown at once is the kit's radio group (`fieldset.pk-field` with `role="radiogroup"`, the legend, labelled radio buttons), as the chart kind of an analysis.
- **Formats** (`frame/formats.tsx`, pattern 9). Every date, time and number goes through the kit's `formatMoment` and `formatNumber`, in the person's language and the installation's time zone (`time_zone` of `GET /api/v1/frame`): `useFormats()` for text, `Moment` for the markup (`<time datetime>` with the zone's offset, `span[data-pk-weekday]` before it where the kind carries a weekday), `Num` for `<data value>`. `tests/work-web/frame/formats.test.tsx` fails on every source in `src/work-web/src` that uses `Intl` or a `toLocale…` method, apart from an allow list with a reason per entry; it holds `src/lib/person.ts`, whose `Intl.DisplayNames` names a language and formats no date, time or number.
- **Side panel and composer** (`frame/side-panel.tsx`, `features/chat/Composer.tsx`, the kit's components `side_panel` and `composer`). The conversation beside an analysis and beside the mailbox stands in the kit's split view (`Split`, `SplitMain`, `SidePanel`; `ChatSidePanel` in `features/chat/ChatPanel.tsx`), the messages in `.pk-side-panel-body`, the composer in `.pk-side-panel-foot`. The kit's `side-panel.js` (`assets.side_panel` of the shell input, `frame/assets.py`) opens and closes the panel, sets its width by dragging or with the arrow keys and keeps both per area on the device (`pk.side-panel.analysis`, `pk.side-panel.mail`); React writes only the state to start from and never changes `data-pk-side`, `aria-expanded`, `aria-valuenow` or the width, and opens or closes the panel itself through `window.pkSidePanel` (`openSidePanel`, `closeSidePanel`). The composer keeps its own keys (Enter or Ctrl+Enter, a personal setting), so it carries no `data-pk-send-on-enter`; the kit's script fits the field to its text. The mailbox's panes follow the width of the split's main area (`@container mail` in `styles/mail.css`), not the window. `tests/work-bff/test_side_panel_markup.py` writes the kit's markup into `tests/fixtures/side-panel.de.html`, `tests/work-web/frame/side-panel.test.tsx` compares the front end's with it.
- **The kit's fixed texts.** The texts of the patterns and states the components show ("Abbrechen", "Löschen", "Wird geladen …", "Kennung", the five states, the pager's words and others) are copies in `i18n/de.ts` and `en.ts`. `tests/fixtures/kit-texts.json` names the kit's source of each copy; `tests/work-bff/test_kit_texts.py` compares it with the kit, `tests/work-web/frame/kitTexts.test.ts` the message files with it.
- **Own classes that stay**, because the kit has no class for what they do; each places or sizes the kit's components or styles content the kit does not cover:
  - text and spacing: `muted`, `small`, `spacer`, `ellipsis`, `mono`, `status` (the result line next to a button, `status error` in red);
  - the two popovers: `filter-pop` and `tools-panel` (wider than the kit's menu panel; the tools open above the composer, `below` where there is no room), `tools-menu` (its place in the composer), `tools-label` (the word hidden on narrow panes, still read by screen readers);
  - the analysis: the filter chips (`fchip`, `fchip-main`, `fchip-x`, `filter-row`, `filter-values`), `chart-kind` (the radio group in one row), the key figures (`kpis`, `kpi`), the cards of chart, table and rows (`chart-card`, `table-card`, `rows-card`), the chart itself (`chart*`, `series-*`, `axis`, `legend`, `tooltip*`), the canvas beside the conversation (`canvas*`, `view-controls`) and the upload area (`dropzone`);
  - the mail: the rows of the message list and the mail widget (`mail-item` with `unread` and `active`: the sender in normal weight once read and the open mail marked, which the kit's list has no state for), the folder tree (`mail-folder-list`, `nav-item`), the reader, the composer and the account forms (`mail-*`);
  - the start page: the free grid of widgets (`dash*`, `widget*`, `widget-table` for the small table of a widget) and the note (`note-field`, `note-text`);
  - the conversation: messages, the composer, reasoning, code and formulas (`msg*`, `composer*`, `reasoning*`, `code*`, `md`, `katex-display`), tool lines and confirmation cards in answers (`tool-*`);
  - settings and administration: the table of the tools (`tool-settings`), the facts, fields and tool details of a server (`admin-*`).

### The workplace in the platform catalogue

The core's profile of the workplace declares the user interface as an `exposes` entry of kind `ui`; the core renders it into the platform catalogue with the public address of the host key `work` (`public_url`) and the run state. The entry is kept as data in `work_bff/me/declaration.py: UI_ENTRY`, next to the entry of the module API for papaia Me; `tests/work-bff/test_ui_entry.py` checks it against the kit's `exposes.v1` schema and, with `public_url`, against the schema of `ui[]` items of `platform-services.v1`, compares its targets with `ui/pages.yaml` and the route table, and resolves every target with `resolve_from`. The block below is the copy for the core profile's `exposes.yaml`, compared with `UI_ENTRY` by the same test:

<!-- ui-entry -->
```yaml
- id: work
  kind: ui
  title: {de: Arbeitsplatz, en: Workplace}
  identity: [person]
  ui:
    - id: work
      title: {de: Arbeitsplatz, en: Workplace}
      summary: {de: "Gespräche, Analysen und Post an einem Ort", en: "Conversations, analyses and mail in one place"}
      icon: work
      order: 15
      host_key: work
      path: /
      visible_for_roles: [work-user, work-admin]
      targets:
        conversation: {pattern: "/c/{id}"}
        analysis: {pattern: "/analyses/{id}"}
        preset: {pattern: "/presets/{id}"}
        mail: {pattern: /mail}
        admin: {pattern: /admin/integrations}
      admin_url: /admin/integrations
      opens_in: same_tab
```
<!-- ui-entry -->

- **Targets.** Other modules link the workplace with the kit's `target_url`: `work:conversation:<id>` (`/c/<id>`), `work:analysis:<id>` (`/analyses/<id>`), `work:preset:<id>` (`/presets/<id>`; the kit takes no dot in a key, so the preset `paperless.invoice-check` is linked as `work:preset:paperless-invoice-check`, which the workplace resolves while only one preset reads so, and a preset whose address would be longer than 64 characters cannot be linked), `work:mail:-` (`/mail`) and `work:admin:-` (`/admin/integrations`, also the administration overview `admin_url`). Each is a page of `ui/pages.yaml` with the same `target`; a changed pattern keeps a `308` from the old one.
- **Roles.** `visible_for_roles` only decides whether the switcher shows the workplace; with other role names than the defaults (`WORK_USER_ROLE`, `WORK_ADMIN_ROLE`) the profile names those. work-bff checks the roles on every request.

### Personal settings in papaia Me

Settings are stored per person in `work-db` (`preferences`), validated by a closed pydantic model, and come with `/api/v1/me`. Where papaia Me is installed, people change them there: work-bff serves the module API of the personal-area contract, version 2 (the kit's `contract/me-contract.md`; [kit-integration.md](kit-integration.md) §9), and papaia Me shows the workplace's groups on its page `/groups/papaia-work`. Without papaia Me the workplace's settings page stays.

- **The declaration** (`work_bff/me/personal-settings.yaml`) names the groups *Gespräche* (default model, send key, reasoning shown, default tools), *Hinweise für papaia* (switch and the two notes, marked as content) and *Postfächer* (the person's mailboxes, a collection whose items can be deleted), and the data categories `conversations`, `analyses` and `mail_accounts` with summary, export and erasure. The options of models and tools are marked `runtime` and come with every read. The models come from the model gateway within one second (`me/groups.py: MODELS_TIMEOUT`), because papaia Me waits two for the whole answer; later or without it the options are the organisation's default and the person's own model, and a write takes no other. The tools come from `work-db`. Language and appearance are not declared: they belong to the core service `prefs`. `tests/work-bff/test_me_declaration.py` checks the file against the kit's schema and the checks beyond it (unique keys and values, defaults among the options, no instruction to a model in a text, the categories of the summary).
- **What the core's profile of the workplace provides.**
  - A copy of `personal-settings.yaml` in the profile's directory.
  - The `exposes` entry (`work_bff/me/declaration.py: EXPOSES_ENTRY`, checked against the kit's `exposes.v1` schema):

    ```json
    {"id": "work.me", "kind": "me", "title": {"de": "Arbeitsplatz", "en": "Workplace"},
     "address": {"service": "papaia-work-bff", "port": 8000, "scheme": "http", "path": "/api/me/settings"},
     "audience": "papaia-work-me", "identity": ["person"],
     "export": {"exit": {"format": "papaia.work-export/1",
                         "schema": "src/work-bff/work_bff/me/work-export-1.json"}}}
    ```

  - The audience `papaia-work-me` with an allow list that releases papaia Me's client `papaia-me` for `read`, `write` and `delete`, written by the realm sync to `<PAPAIA_CONFIG_DIR>/security/addon-azp/papaia-work-me/azp-allowlist.json`.
  - For work-bff: that folder as `WORK_ME_AZP_DIR` (mounted read only at `/run/papaia/security/azp`), `WORK_ME_ALLOWLIST_FILE=/run/papaia/security/azp/azp-allowlist.json` and `WORK_OIDC_ISSUER` as an https URL; the catalogue's `ui[]` item `me` moves `/settings` and `/profile` to papaia Me.
- **Access** (`access.py`). The module API is on only with `WORK_ME_ALLOWLIST_FILE`; without it its paths are not found. Every request goes through the kit's `CheckChain`: the signature against the realm keys of `WORK_OIDC_ISSUER`, the audience `papaia-work-me`, `azp` and effect in the allow list (read again when the file changes; a file that cannot be read refuses everyone), a person's token, and `WORK_USER_ROLE` for the settings groups (summary, export and erasure of the person's own data need no role). The session cookie is never read on these paths. Writes check the platform halt first (`503`, `maintenance`).
- **Settings.** Reading answers every group with its ETag, options and values. Replacing a group needs `If-Match` (`428` without it, `*` refused, `412` with the current ETag when stale) and an `Idempotency-Key` (a UUID): the first answer is kept for 24 hours without content values (table `me_requests`), the same request again gets it, another body under the same key `409`. Field errors answer `422` with a pointer per field. A replacement returns an undo token for 15 seconds (`undo.py`): in the memory of the one work-bff process, used once, only by the same person and only while the group still has the ETag of the replacement.
- **Mailboxes.** Listed page by page and deleted one at a time (`…/items/{id}/delete`) with the item's ETag; the answer is a receipt. Adding a mailbox stays in the workplace, on the page *Konten und Anmeldungen* (`/connections`), since servers, passwords and the sign-in at Microsoft are entered there.
- **Data** (`data.py`). The summary counts the categories. The export is `papaia.work-export/1` (`work-export-1.json`, the same document as `/api/v1/me/export`), and the export and every erasure need a sign-in no older than 5 minutes (`403`, `step_up_required`, `max_age` 300). An erasure deletes the category and answers a receipt; with the erasure journal on, the receipt is the journal's line (see "Erasure journal"), without it a row of the table `me_receipts`.
- **Export.** Besides conversations (each with the highest data class its model requests carried), analyses, mailboxes and settings the document holds the person's tool calls (server, tool, arguments, result, state, time), sign-ins to tools (server, kind, account, scopes, connection and last use; never a token, key or secret), the choice of tools (defaults and per conversation) and access requests with the grants that followed (never who decided).
- **Audit.** Every write leaves one `papaia.audit/1` row in the transaction of the effect (`replace_settings`, `undo_settings`, `delete_mail_account`, `erase_<category>`), naming the group and its keys or the count, never values. Every answer carries `Cache-Control: no-store`.
- **Proof.** `tests/work-bff/test_me_conformance.py` runs the kit's suite `me-v2` in-process against the app, with tokens of a test realm; `tests/work-bff/test_me_api.py` covers the rest.

### Erasure journal

Deleted data must not come back with a backup. work-bff writes every deletion of personal data into the kit's erasure journal (`papaia_kit.erasure`) before it deletes, and refuses to serve a database that is behind the journal until the journal has been applied again. The journal is on with `WORK_ERASURE_KEY_FILE`; without it deletions are not journaled, receipts stay in `me_receipts` and nothing below applies (the behaviour of 0.1.0).

- **Places.** The journal `papaia-work.jsonl` is kept twice: in the backup target's folder `erasure-journal` (`WORK_ERASURE_TARGET_DIR`, bound by the core) and as a local copy on the volume `work-erasure` (`WORK_ERASURE_LOCAL_DIR`, `/var/lib/papaia-work/erasure`), which no backup holds, so a restore cannot take the journal back with the database. The image creates the folder for uid 999; a new volume takes it over. Neither folder is created by work-bff. A line names the deleted object and the person only as `HMAC-SHA256(erasure-hmac, sub)`, never content or the subject itself.
- **What writes a line** (`work_bff/erasure/`). Through papaia Me: the erasure of a category (`category:<category>:<time>:<receipt id>`) and the deletion of a mailbox (`mail_account:<id>:<receipt id>`); the receipt id is the line's. In the workplace: deleting a conversation (`conversation:<id>`), editing a message (`message:<id>:<time>`: the replay removes that message and every later one, unless the message was edited at or after `<time>`), all conversations or all analyses (`category:…:<time>`), an analysis (`analysis:<id>`), an own preset (`preset:<id>`), a project (`project:<id>`) or a file of one (`project_file:<id>`), one or all mailboxes, and signing out of a tool or deleting a personal key for it (`tool_sign_in:<server id>`). The erasure of a person writes one `erase_subject` line (`person:<correlation id>`). The line is written first; the deletion and the journal's sequence number then go into one transaction of work-db (table `erasure_state`). A journal that cannot be written deletes nothing: papaia Me gets `503` `maintenance`, the workplace `503` `PK-UPSTREAM-001`, both with `Retry-After: 60`.
- **Start gate.** At start-up and every 60 seconds the kit's `StartGate` compares the sequence number work-db has applied with the journal. While work-db is behind (a restored or rolled-back database), every request but `/healthz` answers `503` `PK-UPSTREAM-001` with `Retry-After: 60`, and `/healthz` answers `503` `{"status": "down"}`; while the check is only provisional (for example, one place of the journal cannot be read) work-bff serves and `/healthz` reports `degraded`. Nothing writes a line while work-db is behind: the run of the retention period waits, `person-erase` and `history-clear` exit with 1, and receipts of 0.1.0 move at a later start.
- **Replay.** `erasure-replay` applies every line after work-db's sequence number again, through the same deletions; a category line deletes only what existed at its time, so later conversations stay. A line work-bff cannot apply stops the replay; 0.5.0 and older cannot apply a `message:`, `preset:` or `conversations:` line, and 0.6.0 and older cannot apply a `project:` or `project_file:` line, so replay it with the newer version before going back to one of them. The result is one `erasure_replayed` audit row with the counts per kind, which the core reads from the command's output.
- **After a restore** `post-restore` ends every web session and drops the stored answers of papaia Me (`me_requests`) of the backup: people sign in again. It also switches the traces for the telemetry add-on off, where that was used.
- **Receipts of 0.1.0.** On the first start with the key, the receipts in `me_receipts` move into the journal, one line each, and leave the table; a receipt of an unknown form stays, with a warning in the log.

The core reaches the actions two ways:

- **Commands** in a one-off container of the image, each printing one JSON line on stdout (logs on stderr; exit code 0, 1 on an error, 2 on wrong input):

  ```sh
  papaia-work-bff erasure-replay   # PAPAIA_ERASURE_TRIGGER=restore|rollback|recover-snapshot, PAPAIA_CORRELATION_ID
  papaia-work-bff post-restore
  papaia-work-bff person-export    # PAPAIA_PERSON_SUB: the papaia.work-export/1 document of the person
  papaia-work-bff person-erase     # PAPAIA_PERSON_SUB, PAPAIA_CORRELATION_ID: the receipt
  papaia-work-bff history-count    # PAPAIA_PERSON_SUB, PAPAIA_HISTORY_BEFORE: counts only
  papaia-work-bff history-clear    # the same, and PAPAIA_CORRELATION_ID: deletes (below)
  ```

- **`POST /internal/lifecycle`** with `{"action": "erasure-replay"}` or `{"action": "post-restore"}` and the header `X-Papaia-Correlation-Id`, served by the kit's `LifecycleHandler` on a listener of its own (`WORK_LIFECYCLE_PORT`, off by default) with mutual TLS: the server certificate of `WORK_TLS_CERT_FILE`, client certificates of `WORK_LIFECYCLE_CLIENT_CA_FILE`, and only the caller `papaia-lifecycle` (common name or DNS name) is served.

**Erasure of a person** (`person-erase`, the core's `papaia-ctl person erase`) deletes every row of the subject in every table that holds one: conversations with their messages and tool calls, analyses, the person's own presets and projects, mailboxes with their mail state, tool sign-ins, the choice of tools, access requests and grants, settings and the start page, web sessions, stored answers of papaia Me and receipts. Where the person decided as an administrator (approved a server or tool, decided a request, granted access) the name is removed and the decision stays. Audit rows waiting in the outbox are kept until delivery (legal obligation). `tests/work-bff/test_erasure_person.py` fills every table for two people and checks that no column of any table still names the erased one; a guard test fails when a new table with a subject column is not part of the erasure.

**The storage declaration** (`work_bff/me/exposes.yaml`) is the module's own copy of the core profile's `exposes` entries, with the storage categories and their erasure: `me_api` for what papaia Me deletes, `person_erase` for what only the erasure of a person deletes, `retention` for the audit outbox and the receipts, which follow the journal's retention; it also declares the volume `work-erasure` with `backup: exclude`. `tests/work-bff/test_me_exposes.py` runs the kit's manifest conformance on it and compares its categories with the receipt of `person-erase`; by hand:

```sh
cd src/work-bff
uv run papaia-kit conformance manifest --core-profile work_bff/me/exposes.yaml
```

**What the core's profile provides** (Fidonis/papaia#521, in a later version of the core; until then `papaia-ctl person export|erase` does not reach the workplace and the journal is off in the stack, exactly as in 0.1.0): the key `security/erasure-hmac` mounted read only as `WORK_ERASURE_KEY_FILE`, the backup target's `erasure-journal` folder at `WORK_ERASURE_TARGET_DIR`, the volume `work-erasure`, the commands above in `restore`, `rollback` and `recover-snapshot` and in `papaia-ctl person export|erase`, and the copy of `exposes.yaml`.

The journal tests (`tests/work-bff/test_erasure_journal.py`) need Linux, since the kit locks the journal with `fcntl`; on other systems they are skipped. They restore a copy of the database after deletions and check the gate, the replay through `/internal/lifecycle` and the command, the erasure of a person, the move of old receipts and the listener's mutual TLS.


### Retention period and clearing a history

`work_bff/retention.py` deletes conversations by their age, in two ways that share one path:

- **The retention period** `WORK_RETENTION_DAYS` (default 0: nothing is deleted). The service
  applies it a minute after its start and then once a day.
- **The history of one account**: `history-count` and `history-clear` for the core
  (`papaia-ctl work clear-history`). `PAPAIA_PERSON_SUB` names the account;
  `PAPAIA_HISTORY_BEFORE` (`YYYY-MM-DD`) keeps what had activity from 00:00 UTC of that day on,
  unset means all of it. Both print one line, `{"conversations": n, "messages": n, "files": n,
  "tool_calls": n, "skipped": n, "dry_run": true|false, "journaled": true|false}`, counted by the
  same code. An account without conversations gives zeros. They remove conversations, also those
  beside mailboxes, and no analysis: analyses are a category of their own.

Rules of both:

- **Activity** is a change of the conversation (a message, an answer, a new name or model), for an
  analysis also a change of its view, and the upload of a file that waits to be sent. Opening and
  reading is none.
- **One period, no exemption.** Conversations, analyses and the conversations beside mailboxes
  follow the same retention period, and a person cannot protect one: the organisation has to be able to keep
  the period it states. Renaming a conversation or writing in it counts as activity.
- **What goes** is the conversation with its messages, files, tool calls and results, search
  entries, class and waiting confirmations; where the period takes the conversation of an
  analysis, the analysis goes with it. Settings, notes, sign-ins, mail accounts and audit rows
  stay. So does a file the person [kept among their own documents](work-bff.md#keep-a-file-among-the-own-documents):
  it lives at the search server, outside the period.
- **A running answer is kept.** A conversation with an answer being written is left out and
  reported as `skipped`; the next run takes it.
- **Small steps.** At most six conversations of one person per transaction, with a pause at least
  as long as the step before, so the workplace stays usable. A run that was interrupted can simply
  be run again.
- **Journal.** Each step writes one line, `conversations:<id>.<id>…`, before it commits: several
  per line, because the kit reads the whole journal for every line it writes (about 45 ms per
  thousand lines on a developer machine). After a restore, `erasure-replay` removes exactly the
  named conversations again. While work-db is behind the journal, or the platform is halted, the
  service deletes nothing; `history-clear` refuses while work-db is behind.
- **Audit.** One row per step: `retention_delete` (writer's service account `papaia-work`) or
  `clear_history` (`papaia-ctl`), effect `delete`, the person as object, the number of
  conversations. No title and no content.

### work-db migrations

The schema of work-db is versioned (`work_bff/migrations/`). At every start, before the first request is served, work-bff (and each command of `cli.py`) brings work-db to the last revision of the image; the lifespan does not go on until it is done.

- **The chain.** `MIGRATIONS` lists the revisions in order. The first, `0000_baseline_041`, is the schema of 0.4.1, which 0.5.0 did not change, frozen in `baseline.py`; each later one is a file `mNNNN_<what>.py` with a function that changes the schema (and, where needed, the data) on PostgreSQL and SQLite. The table `schema_version` holds one row per applied revision with its time.
- **Adoption.** A database of 0.1.0 to 0.5.0 has no `schema_version`. The baseline then creates only the tables that are missing (every release before added tables beside the existing ones, never columns) and changes no row; the later revisions follow. A new installation runs the same chain from an empty database, so both end with the same schema.
- **One process at a time.** On PostgreSQL the run holds an advisory lock of the database; a second process waits for it and then finds nothing left to do. On SQLite every step takes the writer lock (`BEGIN IMMEDIATE`); a second process waits for it up to the driver's busy timeout.
- **A failed migration.** Each revision runs in a transaction of its own and is recorded in it. A failing one rolls back, so the schema of the revision before stays; the start stops with `MigrationError`, and the log names the revision (`work-db: migration <revision> failed, the schema stays at <revision>`). Fix the cause and start again: the run continues with that revision.
- **A database newer than the image** (it carries a revision the image does not know) stops the start with `SchemaTooNewError`: `work-db is at revision <revision>, newer than this image, whose last revision is <revision>`. A revision missing in the middle of `schema_version` stops the start as well.
- **The tests.** `tests/work-bff/test_migrations.py` compares the schema the chain builds with the models and a new with an upgraded database, pins the baseline by a digest of its DDL, and checks that the revisions are numbered without a gap and that every `m*.py` file is in `MIGRATIONS`. Its cases run against SQLite and, with `WORK_TEST_POSTGRES_URL` (a PostgreSQL user that may create databases), against PostgreSQL; without the variable the PostgreSQL cases are skipped, with the variable set and no PostgreSQL answering they fail. For a throw-away server:

  ```bash
  docker run -d --rm --name work-test-pg -p 127.0.0.1:5432:5432 \
    -e POSTGRES_USER=work -e POSTGRES_PASSWORD=work-test -e POSTGRES_DB=work postgres:18.3-alpine
  export WORK_TEST_POSTGRES_URL=postgresql+asyncpg://work:work-test@localhost:5432/work
  ```

#### Add a migration

A change of a model in `db.py` needs a new revision; `baseline.py` never changes.

1. Change the model in `db.py`.
2. Add `migrations/mNNNN_<what>.py`, `NNNN` the next number without a gap, with a function `_apply(conn: Connection)` and `MIGRATION = Migration("NNNN_<what>", "<what it does>", _apply)`. Import the module in `migrations/__init__.py` and append `mNNNN_<what>.MIGRATION` to `MIGRATIONS`. When two branches took the same number, the one merged second takes the next one before its merge.
3. Write the step for PostgreSQL and SQLite, and do not import the models of `db.py`: they move on, the step stays. It runs inside the runner's transaction, so it neither commits nor rolls back.
   - A new column: `ALTER TABLE ... ADD COLUMN` with `CreateColumn`, as in `m0001_add_messages_edited_at.py`. A column that is not nullable needs a `server_default` for the rows that exist.
   - A new table: declare a `Table` in a `MetaData` of the migration's own, as the columns are at this revision, and call `table.create(conn)`, which creates its indexes as well (`index=True` gives the names the models give). A foreign key needs the referenced table in the same `MetaData`; declare only its key column there, it is not created again.
   - SQLite enforces foreign keys during a step, so dropping a table that others reference deletes their rows. Do not rebuild such a table.
4. A step that changes rows gets a test of its own: `migrate(MIGRATIONS[:n])`, insert the rows, `migrate()`, check them.
5. A table that holds data of a person belongs to the storage declaration and the erasure (`me/exposes.yaml`, `erasure/person.py`); `test_erasure_person.py` and `test_me_exposes.py` check it.
6. Add the change to `CHANGELOG.md`. If the previous release would no longer run on the migrated database (a column it cannot leave empty, a renamed or dropped column or table), say so there and correct "A return to the previous version" below.

**What an upgrade does to work-db.** Make a backup of work-db before the upgrade, as for every release. The new image adopts the database as described above and applies the revisions after the database's one; the rows stay. The first revision after the baseline adds the empty column `messages.edited_at`, the second the empty columns `message_tools.call_name` and `message_tools.result`: results of answers from before the upgrade were never stored and are not sent again.

**A return to the previous version.** Migrations only go forward; there is no down migration.

- To 0.5.0 (or 0.4.x): the revisions so far only add, and those releases ignore what they do not know (`schema_version`, `messages.edited_at`, `message_tools.call_name` and `.result`), so the previous image starts on the migrated database. A later start of the newer image finds its revisions recorded and changes nothing.
- To a version with migrations that is older than the database: it refuses to start (`SchemaTooNewError`). Restore the backup made before the upgrade and run `erasure-replay`, as after every restore (see the erasure journal above), so deletions made since the backup are applied again; what was written in between is lost.

---

## Engineering conventions

### Branches

| Prefix | Use |
|---|---|
| `feat/<short>` | New user-facing feature |
| `fix/<short>` | Bug fix |
| `docs/<short>` | Documentation only |
| `refactor/<short>` | Refactoring without behaviour change |
| `test/<short>` | Test additions or fixes |
| `ci/<short>` | CI/CD configuration |
| `chore/<short>` | Maintenance |

Never push directly to `main`; always open a pull request. Milestone branches `releases/<x.y.z>` collect the pull requests of a release and are kept afterwards.

### PR titles — Conventional Commits

Format: `<type>[(<scope>)][!]: <subject>`

- Subject: lowercase, imperative mood, no trailing period
- `!` suffix marks a breaking change (triggers a major version bump)
- CI enforces this format on every PR

### Merge strategy

All PRs are **squash-merged**. The PR title becomes the single commit message. When a release is cut, its milestone branch goes into `main` with a merge commit, and the release is tagged `vX.Y.Z` on that commit; the version in `src/work-bff/pyproject.toml` and `src/work-web/package.json` and the `CHANGELOG.md` entry are updated by hand in a preparation PR first.

---

## Code style and local checks

Run all checks locally before pushing:

```bash
# From the repository root
uvx yamllint .
uv run --project src/work-bff ruff check .
uv run --project src/work-bff ruff format --check .

# work-bff (the tests are in tests/work-bff)
cd src/work-bff
uv run mypy
uv run pytest -q
cd ../..

# work-web (npm workspace at the root; the tests are in tests/work-web)
npm ci
npm run lint
npm run typecheck
npm test
npm run build

# papaia-kit (the vendored release in vendor/papaia-kit, see kit.lock)
(cd vendor/papaia-kit/0.6.0 && sha256sum -c --ignore-missing SHA256SUMS)
uv run --project src/work-bff papaia-kit repo words --baseline words-baseline.toml
uv run --project src/work-bff papaia-kit repo commits HEAD
uv run --project src/work-bff papaia-kit licenses check --python-project src/work-bff --npm-lock package-lock.json --npm-lock scripts/browser/package-lock.json
uv run --project src/work-bff papaia-kit licenses render --python-project src/work-bff --npm-lock package-lock.json --npm-lock scripts/browser/package-lock.json --output THIRD_PARTY_LICENSES.md --check
scripts/kit-ts.sh
shellcheck --severity=style scripts/*.sh

# The browser checks, see "Browser checks of the kit" below
scripts/browser-tools.sh
PK_CONTAINER=1 scripts/browser-check.sh 8411
```

Targeted pytest runs from `src/work-bff` name the files relative to it, e.g. `uv run pytest ../../tests/work-bff/test_turns.py`.

- **Python**: ruff (E, W, F, I, B, UP, S, ASYNC, RUF), line length 100, formatted with `ruff format`; mypy strict; absolute imports (`from work_bff.config import Settings`).
- **TypeScript**: strict `tsc`, ESLint with the React hooks rules; texts only through `useI18n()`, never inline. The `katex` override is in the root `package.json`, because npm reads overrides only there; `katex` is also a root dependency there, so that `$katex` follows its version. Keep it at the front end's version.
- **Charts**: drawn as SVG in `Chart.tsx`; series colours are the kit's `--pk-chart-0` to `--pk-chart-6`, the eighth and every later series `--pk-chart-other` under one legend entry "Andere" / "Other" (classes `.series-*`); text in text colours only, every value also in a table.
- **Styles in TypeScript**: no `style` attribute and no colour, font or radius; symbols only through `Icon` from the kit's sprite.
- **Dockerfiles**: hadolint clean; the images run as `999:999` (work-web as nginx's unprivileged user). The stage `web` stays identical in both Dockerfiles.
- **Line endings**: LF everywhere (`.gitattributes`).

### Image scan

`scripts/image-scan.sh IMAGE …` scans built images with the pinned Trivy image: HIGH and CRITICAL vulnerabilities that have a fix fail the scan, and so does every secret. The one exception is in `security/trivy-secret.yaml`: the test vectors of the vendored papaia-kit (`papaia_kit/_data/vectors/` in the work-bff image) hold token-shaped placeholders on purpose; the rule is bound to that folder only and goes away when the kit moves the vectors out of its runtime wheel. `tests/work-bff/test_image_scan.py` keeps the rule that narrow. Fixes of the base images' packages come from their own distribution in the Dockerfiles (`alpine-fixes` in work-web, `--only-upgrade` in work-bff), never from a scan exception.

The workflow `Image scan` runs it in CI on both images, for both platforms ([release.md](release.md#image-scans-before-a-release)). `scripts/image-scan-selftest.sh` shows with two seeded images that the scan still fails on a fixable HIGH finding and without a vulnerability database; it needs only Docker.

### CI runner

Every workflow runs on GitHub's hosted runner (`runs-on: ubuntu-latest`); `astral-sh/setup-uv` and `actions/setup-node` provide the pinned Python and Node. The job `Browser checks` of `ci.yml` runs there in the Playwright image the kit pins, with its Node and Chromium. The job `Pytest` starts PostgreSQL 18.3, pinned by digest, in a step after the check of the Docker Hub sign-in (not as a service of the job, which the runner would pull before that check) and sets `WORK_TEST_POSTGRES_URL` for the tests that run against it.

`THIRD_PARTY_LICENSES.md` is checked, not refreshed, by `license-check.yml`: a pull request that changes a dependency regenerates it with `papaia-kit licenses render` (see CONTRIBUTING.md).

### papaia-kit

papaia-work builds on one pinned release of papaia-kit, the shared contract package of the platform ([kit-integration.md](kit-integration.md)). The release files are vendored unchanged; a pull request that moves to another kit release replaces the folder under `vendor/papaia-kit/`, `kit.lock`, `src/work-bff/pyproject.toml` and `uv.lock` together. The job `Kit` of `ci.yml` checks the files against the release's `SHA256SUMS`, runs the kit's word check (accepted places in `words-baseline.toml`) and its commit check (author, committer and `Signed-off-by` with the maintainers' address, no co-author lines, over the whole history), and type-checks the kit's TypeScript sources with the front end's compiler. Every commit is signed off (`git commit -s`).

### Browser checks of the kit

The job `Browser checks` of `ci.yml` runs the browser checks against the workplace, in the Playwright image of the kit's `contract/specimen.yaml` (`tools`), pinned by digest in `ci.yml` and `scripts/browser-check.sh` alike; `tests/work-bff/test_ci_browser.py` keeps the image, the tool versions and the job in step with the kit.

- `pk-conform --module work --images compare` checks `/_kit/specimen` against the kit (styles, tokens, landmarks, reflow at 320 px) and compares the frame's zones, the module panel included, with the kit's reference images of the module `work`, light and dark.
- `pk-audit` runs axe-core over the pages of `ui/pages.yaml` that need no neighbouring module (without `/settings` and `/profile`, which papaia Me of the kit's reference catalogue takes over), light and dark, at rest, with every menu open and with the first dialog open. Findings of the impact `critical` or `serious` always fail; every other finding is fixed or listed in `ui/a11y-known.yaml` with an issue and a reason.
- `scripts/browser/notice-check.mjs` opens the start page and a conversation with the [notice of debug](#the-notices-of-debug) at 1440 × 900, 390 × 844 and 320 × 640. Right after loading, every case has to be in view and named by the message sent, and in the conversation the composer with its button, the choice of the model, the hint that the partner can be wrong, and a third of the window for the messages. Enlarged to 200 %, with very large letters and with the keyboard of a phone open, a message can still be written and sent. What lies behind a dialog or a menu, or is cut off, is not named, and neither is anything in the first two seconds. A notice that was read may go behind the keyboard of a phone; one that comes up behind it is not named. Without debug nothing of the page is different. Its pictures are in the reports.
- `scripts/browser/csp-check.mjs` opens the same pages and `/_kit/specimen` in Chromium, light and dark, under the Content Security Policy as served. `pk-conform` and `pk-audit` bypass the policy to inject axe-core, so this check is the one that sees a blocked style, script, font or image. An init script records every `securitypolicyviolation` event before the page's own scripts run, and every console error that names a Content Security Policy counts as well. Any violation fails, and so does a page that does not answer 200, comes without a policy or has no listener. `csp.json` (`papaia-work.csp-check/1`) lists each violation with page, theme, directive, blocked URI and source. The script uses the `playwright-core` of `scripts/browser/package.json` from `.pk/node_modules` and no other package; `tests/work-web/browser-checks/csp-check.test.mjs` runs it against a stand-in for Chromium.
- `pk-conform --design` checks the same pages against the kit's design rules (`contract/design-review.md`: fonts, spacing scale, gaps between targets, one primary action, narrow text, label of the appearance switch, outlines without focus) at 1440 × 900 and 390 × 844 and for reflow at 320 × 640, light and dark, runs axe-core with `ui/a11y-known.yaml` and writes `pk-design.json` (`papaia.pk-design/1`). Every finding fails the run, in the job `Browser checks` and locally: the components are on the kit's markup and every page of `ui/pages.yaml` reachable without neighbours passes ([kit-integration.md](kit-integration.md) §15). `PK_DESIGN_GATE=0` reports only, for a local look at work in progress: findings do not fail the run then, but a usage error or a run that ends without its report still does. The job does not set the variable (`tests/work-bff/test_ci_browser.py`).

The server they open is `scripts/serve-specimen.py`: work-bff on SQLite in a temporary folder, the development sign-in of the kit's reference person, synthetic conversations, one analysis and three presets (one of them the person's own), the kit's reference catalogue and the front end's build. It writes the Playwright storage state and the list of pages for `pk-audit`, placeholders filled with the seeded data. The pages `ui/pages.yaml` lists for the person `admin` need `WORK_ADMIN_ROLE`, which the reference person does not hold (the administration group would change the frame the reference images compare): the server writes a second storage state and list for them (`--admin-storage-state`, `--admin-pages`), and `pk-audit`, the CSP check and the design review run a second time with those. Every answer without a policy of its own carries the `Content-Security-Policy` and `Referrer-Policy` that nginx in work-web adds in production, read from `docker/nginx/default.conf.template` with the identity provider's origin of `form-action` filled as nginx fills it (none for the development sign-in, so `form-action 'self'`); work-bff's own policies (the page after signing out, the logo) stand, as behind nginx. `tests/work-bff/test_specimen.py` fails when the server's headers and nginx's differ. Whoever reaches its port acts as that person, so it binds to `127.0.0.1` only.

Locally, with Docker:

```bash
npm ci && npm run build
(cd src/work-bff && uv sync --locked)
scripts/browser-tools.sh
PK_CONTAINER=1 scripts/browser-check.sh 8411
# the design review as a report only, while components change
PK_CONTAINER=1 PK_DESIGN_GATE=0 scripts/browser-check.sh 8411
```

- `scripts/browser-tools.sh` checks the kit's npm package against `kit.lock` and unpacks it to `.pk/package`, installs `playwright-core` and `axe-core` from `scripts/browser/package-lock.json` to `.pk/node_modules` (no install scripts) and builds `.pk/kit`, the folder for `--kit-dir`, from the installed wheel's `_data` and the reference image archive that `kit.lock` lists. While `kit.lock` lists none, the script stops, and so does the CI job; locally `PK_REFIMG_ARCHIVE=<file>` names a copy of the archive and `PK_REFIMG_SHA256` its sha256. `scripts/kit-ts.sh` replaces `.pk/package` with the package's sources only; run `scripts/browser-tools.sh` again after it.
- `scripts/browser-check.sh PORT [REPORT_DIR]` starts the server on `127.0.0.1:PORT`, waits until it answers, runs `pk-conform`, `pk-audit`, the CSP check and the design review in this order, stops the server on every exit and writes `pk-conform.json`, `pk-audit.json`, `csp.json`, `pk-design.json` and `server.log` to REPORT_DIR (default `.pk/reports`; CI uploads `browser-reports/` as an artifact). It prints the exit code of each step and exits non-zero when `pk-conform`, `pk-audit` or the CSP check fails, and for the design review as described above. `pk-conform` exits 0 (passed), 1 (deviation), 2 (usage) or 3 (reference images not checked); `pk-audit`, the CSP check and `pk-conform --design` 0, 1 or 2. `PK_DESIGN_GATE` takes `0` (the default) or `1`.
- With `PK_CONTAINER=1` the script runs itself in the Playwright image, with `PK_DESIGN_GATE` passed on: server and checks share the container's own network, so PORT is a port inside the container and nothing listens on the host. The repository is mounted read-only except `.pk/`, and the container installs work-bff's locked environment in its `/tmp` with the host's `uv` and the image's Python 3.12. Without it, as in CI, the script needs Node and the image's Chromium on the machine and binds PORT on the host's `127.0.0.1`.
- The port: these docs use 8411, next to the development servers on 8400 and 5173. Any other free port from 1024 up works the same way; the script refuses a port that is already in use.

---

## Configuration reference

All settings of work-bff are `WORK_*` environment variables, read by `src/work-bff/work_bff/config.py`. `src/work-bff/.env.example` lists them for local development, `docker/.env.example` for the containers. The important ones:

| Variable | Purpose |
|---|---|
| `WORK_SECRET_KEY` | Signs the session and login cookies |
| `WORK_PUBLIC_URL` | Public base URL of the workplace; the OIDC redirect URI is `<WORK_PUBLIC_URL>/auth/callback` |
| `WORK_AUTH_MODE` | `oidc` (default) or `dev` (one fixed person, local development only) |
| `WORK_OIDC_ISSUER`, `WORK_OIDC_CLIENT_ID`, `WORK_OIDC_CLIENT_SECRET` | The confidential client `papaia-work` at the identity provider; the secret also authenticates the token exchange |
| `WORK_OIDC_CA_FILE` | CA bundle for an identity provider with a certificate of a private CA |
| `WORK_OIDC_ACCOUNT_URL` | The account page linked from the profile (default for Keycloak: `<issuer>/account`) |
| `WORK_USER_ROLE` | Realm role needed to sign in (default `work-user`) |
| `WORK_COOKIE_SECURE` | Secure and `__Host-` cookies (default on; off only for plain-HTTP development) |
| `WORK_TLS_CERT_FILE`, `WORK_TLS_KEY_FILE` | A server certificate (PEM, with its chain) and its key without a passphrase: with both, work-bff serves https only (TLS 1.3); without them plain HTTP. One without the other, or a file that cannot be read, stops the start (README, "TLS") |
| `WORK_LITELLM_URL`, `WORK_LITELLM_API_KEY` | LiteLLM and the module's own key |
| `WORK_MODELS`, `WORK_DEFAULT_MODEL` | The models offered (comma-separated core aliases such as `papaia-chat`; empty: every chat model the key reaches) and the default |
| `WORK_TEXT_DATA_CLASS` | The data class of what a person types: messages, personal notes (default `internal`; [Data class of model requests](#data-class-of-model-requests)) |
| `WORK_FILE_DATA_CLASS` | The data class of uploaded files and tables (default `professional_secret`) |
| `WORK_EXTRACT_URL` | The text extraction of the core for documents and pictures in conversations (`papaia-extract`); empty: text files only ([work-bff.md](work-bff.md#files-of-a-conversation)) |
| `WORK_FILE_MAX_BYTES` | Largest file of a conversation (default 20 MiB, at most that) |
| `WORK_FILES_PER_MESSAGE` | Files one message may carry (default 5) |
| `WORK_FILES_PERSON_MAX_BYTES` | What one person's files and their text may take in work-db (default 200 MiB) |
| `WORK_FILE_CONTEXT_CHARS` | Characters of the files of a conversation sent with each question (default 100,000) |
| `WORK_FILE_PICTURE_MAX_BYTES` | Largest picture given to a model that sees pictures (default 5 MiB) |
| `WORK_FILE_SEARCH` | The [search in files](work-bff.md#search-in-files): `on` (default) starts new conversations with it, `off` offers it nowhere and a long file is cut |
| `WORK_EMBEDDING_MODEL` | The embedding model of the [search in files](work-bff.md#search-in-files) (default `papaia-embed`); empty, or not offered to the key: files are searched by words only |
| `WORK_VOICE_STT_MODEL`, `WORK_VOICE_TTS_MODEL` | The speech routes of the model gateway (the core's profile `voice`: `voice-stt`, `voice-tts`); empty: no dictation, no reading aloud ([work-bff.md](work-bff.md#dictation-and-reading-aloud)) |
| `WORK_VOICE_TTS_VOICE_DE`, `WORK_VOICE_TTS_VOICE_EN` | The voice an answer is read in, by the language of the interface (default `Karlsson.wav`, `Emily.wav`) |
| `WORK_INPUT_DATA_CLASS` | One class for typed text and files, for each of the two that is not set itself; no default of its own |
| `WORK_MAIL_DATA_CLASS` | The data class of mail (default `professional_secret`) |
| `WORK_DATABASE_URL` | PostgreSQL (`postgresql+asyncpg://…`) or SQLite for development |
| `WORK_RETENTION_DAYS` | Retention period in days for conversations without activity (default 0: none; [Retention period](#retention-period-and-clearing-a-history)) |
| `WORK_ANALYSIS_MAX_BYTES`, `WORK_ANALYSIS_MAX_ROWS` | Limits of an uploaded table |
| `WORK_MEMORY_KEY_FILE` | The proof of the workplace for [the memory of the platform](#the-memory-of-the-platform), written by the core (`/run/papaia-memory/key` in its profile). Empty, or no such file: no memory |
| `WORK_ME_URL` | Link to papaia Me on the settings page and the target of `/me` (empty: no link, `/me` leads to `/settings`) |
| `WORK_ME_ALLOWLIST_FILE` | The allow list of the audience `papaia-work-me` (`azp-allowlist.json`, mounted read only from `WORK_ME_AZP_DIR`); switches on the module API for papaia Me and needs an https `WORK_OIDC_ISSUER`. Empty: off |
| `WORK_INSTALLATION_NAME` | The installation's name without a platform catalogue (1 to 60 characters, default `papaia`), also on the page after signing out |
| `WORK_TIME_ZONE` | Time zone of the day groups in the conversation panel while the person's own from `prefs` is not known (default `Europe/Berlin`) |
| `WORK_PREFS_URL` | The core service `prefs` (`http(s)://host[:port]`, in the papaia stack `http://prefs:8080`): language, appearance and time zone of the frame come from it and its forms write there; needs `WORK_AUTH_MODE=oidc`. Empty (default): they stay in work-db |
| `WORK_COOKIE_DOMAIN` | The platform domain (a lower-case host name such as `papaia.example.org`) the cookies `pk_ui` and `pk_sidebar` are set for, so the other modules below it see a change. It must be the host of `WORK_PUBLIC_URL` or a domain above it, else work-bff does not start (a browser would drop both cookies). Empty (default): host-only cookies |
| `WORK_WEB_MANIFEST` | The Vite manifest of the front end's build, read once at start-up; the documents link its files (image: `/opt/work-web/manifest.json`). Required unless `WORK_WEB_DEV_URL` is set |
| `WORK_WEB_DEV_URL` | Local development only: Vite's dev server, the origin of `WORK_PUBLIC_URL`; documents load the modules from it |
| `WORK_MAIL_CREDENTIALS_KEY` | Switches the mail module on and encrypts the mail accounts' passwords and tokens; comma-separated for rotation |
| `WORK_MAIL_PORTS`, `WORK_MAIL_HOSTS` | Ports and (optionally) servers people may enter |
| `WORK_MAIL_ALLOW_PRIVATE_HOSTS`, `WORK_MAIL_ALLOW_PLAINTEXT` | Mail servers in private networks, connections without TLS (both off by default) |
| `WORK_MAIL_CA_FILE` | CA bundle for mail servers with a certificate of a private CA |
| `WORK_MAIL_MICROSOFT_CLIENT_ID`, `WORK_MAIL_MICROSOFT_CLIENT_SECRET`, `WORK_MAIL_MICROSOFT_TENANT` | App registration for outlook.com (tenant `consumers`) |
| `WORK_ADMIN_ROLE` | Realm role for the group *Verwaltung* (*Anbindungen freischalten*, default `work-admin`) |
| `WORK_PRESETS_FILE` | The presets of add-ons and the operator (`<PAPAIA_CONFIG_DIR>/platform/presets.json`, written by the core; see [work-bff.md](work-bff.md#presets)). Empty or missing: none. In the compose file `/etc/papaia-work/platform/presets.json` |
| `WORK_MODEL_NAMES_FILE` | The models behind the aliases of the gateway (`<PAPAIA_CONFIG_DIR>/platform/model-names.json`, written by the core from 1.16.0 on; see [work-bff.md](work-bff.md#names-of-models)). Read again with the model list. Empty or missing: persons read the aliases. In the compose file `/etc/papaia-work/platform/model-names.json` |
| `WORK_OWN_PRESETS` | Whether people may write [presets of their own](work-bff.md#own-presets) (default `true`; empty counts as not set). `false`: none can be created or used, the existing ones are kept |
| `WORK_MCP_DIRECTORY_FILE` | The server directory: the platform services catalogue (`<PAPAIA_CONFIG_DIR>/platform/services.json`); its branding and the `brand-logo` next to it brand the frame |
| `WORK_MCP_INTERNAL_HOSTS` | Hosts besides container names where the person's papaia token may go |
| `WORK_MCP_ALLOW_EXTERNAL` | Allows external servers |
| `WORK_MCP_CREDENTIALS_KEY` | Encrypts provider tokens, personal keys and client secrets; without it no sign-in at providers and no keys |
| `WORK_MCP_MAX_TOOLS`, `WORK_MCP_MAX_CALLS`, `WORK_MCP_RESULT_CHARS` | Active tools per conversation, tool calls per step, characters of a result sent to the model |
| `WORK_CONTEXT_RESULT_CHARS` | Characters of earlier tool results sent with later steps of a conversation (default 120,000; see [A conversation turn](#a-conversation-turn)) |
| `WORK_SANDBOX_SERVER` | The catalogue entry of the sandbox of the core, which runs code and makes documents (`sandbox.code`; see [mcp-servers.md](mcp-servers.md) §10.9.1). The core sets it with its profile `sandbox`. Empty (default): the workplace knows no sandbox; a server of the catalogue with that entry is offered like any other, without the files of the conversation |
| `WORK_KNOWLEDGE_SERVER` | The catalogue entry of the knowledge search, whose hits are listed as sources with document and pages (default `qdrant.collections`; see [mcp-servers.md](mcp-servers.md) §10.8). Empty: its results are shown like those of any other server |
| `WORK_CALCULATION_TOOLS` | The calculation tools of the workplace: `on` (default) starts new conversations with them, `off` offers them nowhere (see [mcp-servers.md](mcp-servers.md) §10.9) |
| `WORK_TOOL_CHOICE` | The automatic choice of tool servers, one model request more for each question: `on` (default) or `off`, for everybody (see [mcp-servers.md](mcp-servers.md) §10.10) |
| `WORK_KNOWLEDGE_MAP_BINDING`, `WORK_KNOWLEDGE_MAP_URL` | Binds the tool servers to the knowledge map: `false` (default) changes nothing and never calls the map; `true` offers only servers the map says may be offered for the person and the class of the conversation (servers added by hand only with `WORK_KNOWLEDGE_MAP_ALLOW_UNVERIFIED`), and the URL (an internal service) is then required (see [mcp-servers.md](mcp-servers.md) §10.10.1) |
| `WORK_KNOWLEDGE_MAP_AUDIENCE`, `WORK_KNOWLEDGE_MAP_TIMEOUT`, `WORK_KNOWLEDGE_MAP_CACHE_SECONDS`, `WORK_KNOWLEDGE_MAP_FAILURE_SECONDS`, `WORK_KNOWLEDGE_MAP_ALLOW_UNVERIFIED`, `WORK_KNOWLEDGE_MAP_REQUIRE_CLASS_CHECK`, `WORK_KNOWLEDGE_MAP_TEXT_CHARS` | The map's token audience (default `mcp-knowledge-map`), seconds it may take (2), seconds an answer is reused (60), seconds a failure is remembered (10), whether servers marked `unverified` and servers added by hand are offered (default no), whether servers whose class limits the map does not know are left out (default yes), and characters of its text for one server that go to the model (1600, not below the map's budget) |
| `WORK_TURN_TOKEN_BUDGET` | Tokens (prompt and answer) all model calls of one answer may use before no further tool runs and the model writes its answer. `0` (default): no limit |
| `PAPAIA_HALT_DIR`, `PAPAIA_MODE` | The core's folder `state/`, mounted read-only, with the platform halt; empty: halt off (stand-alone). With `PAPAIA_MODE=suite` the folder is required |
| `WORK_AUDIT_URL`, `WORK_AUDIT_CERT_FILE`, `WORK_AUDIT_KEY_FILE`, `WORK_AUDIT_CA_FILE` | Delivery of audit rows to papaia-audit over mutual TLS with a client certificate of the audit ingest CA; without a certificate the rows stay in the outbox of work-db |
| `WORK_TRACES_URL`, `WORK_TRACES_CA_FILE` | The https address of the receiver of the telemetry add-on, to which `/v1/traces` is added, and the CA of its certificate (empty: the CAs of the system); switches the [traces of answers](#traces-of-answers) on. Without credentials in it. Empty (default): off |
| `WORK_TRACES_CENTRAL_MAX_CLASS` | The highest data class [debug of all conversations](#debug-of-all-conversations) shows in the traces: `internal` (default) or `personal`; any other value counts as `internal` and is logged. Settle `personal` with your data protection first. The receiver has a setting of its own for this, and content shows only where both allow it |
| `WORK_CONFIRM_ROLE` | Realm role of the second person who releases [debug of all conversations](#debug-of-all-conversations) (default `papaia-confirm`); other than `WORK_ADMIN_ROLE` and `WORK_USER_ROLE`, else there is none |
| `WORK_TRACES_SECRET_FILE` | The file with the secret the workplace signs in with at that receiver (HTTP Basic, user `work`): 32 to 128 characters from `A-Z a-z 0-9 _ -`. Mount it read-only into work-bff alone, for example as `/run/secrets/work-traces`, and not in the folder of the certificates, which other containers mount too. Empty (default): no sign-in |
| `WORK_RATINGS_SECRET_FILE` | The file with the secret for [ratings of answers](#ratings-of-answers) at the same receiver: of the same form, but another one than that of the traces. Empty (default): answers cannot be rated |
| `WORK_DELETIONS_SECRET_FILE` | The file with the secret for [deletions of traces](#deletions-of-traces) at the same receiver: of the same form, and again one of its own. Empty (default): traces are not deleted there, and no conversation can be taken out of debug of all |
| `WORK_ERASURE_KEY_FILE` | The installation key `erasure-hmac` (64 to 2048 hex digits); switches the erasure journal on. Empty: off, receipts in work-db |
| `WORK_ERASURE_TARGET_DIR`, `WORK_ERASURE_LOCAL_DIR`, `WORK_ERASURE_MIRROR_DIR` | The journal in the backup target (default `/var/lib/papaia-backup/erasure-journal`), its local copy on the volume `work-erasure` (default `/var/lib/papaia-work/erasure`) and an optional mirror |
| `WORK_LIFECYCLE_PORT`, `WORK_LIFECYCLE_CLIENT_CA_FILE` | `POST /internal/lifecycle` on a port of its own with mutual TLS for the caller `papaia-lifecycle`; needs the journal's key and `WORK_TLS_CERT_FILE`/`WORK_TLS_KEY_FILE`. `0` (default): off |

work-web (nginx) reads two variables, both with defaults in the image: `WORK_BFF_UPSTREAM`, work-bff's address (`http://work-bff:8000`), and `WORK_OIDC_ISSUER`, the same issuer as work-bff's, whose origin (scheme, host and port) the Content Security Policy allows as `form-action` for signing out; empty allows the own origin only. `docker/nginx/work-upstream.envsh`, sourced by the image's entrypoint as `/docker-entrypoint.d/16-work-upstream.envsh`, turns `WORK_BFF_UPSTREAM` into the template's `WORK_NGINX_BFF` and the container's name servers into `WORK_NGINX_RESOLVER`: nginx forwards through a variable and looks work-bff's name up again once the answer is older than 10 seconds, so a recreated work-bff is reached at its new address without a restart of work-web, and work-web starts before work-bff can be found (`502` until then). A host of `/etc/hosts` (`extra_hosts`, for a work-bff on another machine) is replaced by its address, as nginx's resolver does not read that file; a path in the URL stops the start. `tests/work-bff/test_work_web_address.py` runs this with real containers. `docker/docker-compose.yml` passes `WORK_OIDC_ISSUER` from `docker/.env` to both containers. In development `WORK_BFF_URL` tells Vite where work-bff listens (default `http://localhost:8400`).

work-web's TLS settings are optional: `WORK_TLS_CERT_FILE` and `WORK_TLS_KEY_FILE` as for work-bff (nginx then serves https only on port 8080, TLS 1.3), and `WORK_BFF_CA_FILE`, the CA that work-bff's certificate is checked against when `WORK_BFF_UPSTREAM` is an https URL; the URL's host is the name the certificate must carry. `docker/nginx/work-tls.envsh`, sourced by the image's entrypoint as `/docker-entrypoint.d/15-work-tls.envsh`, checks them and turns them into the template's `WORK_NGINX_LISTEN`, `WORK_NGINX_TLS` and `WORK_NGINX_UPSTREAM_TLS`; a half configuration or a file the user 101 cannot read stops the start.

---

## Security boundaries

- **Tokens stay in work-bff.** The browser holds the session cookie and the CSRF token, nothing else. The front end never calls LiteLLM or the identity provider.
- **Never log** the session secret, the OIDC client secret, the LiteLLM key, access or refresh tokens, mail passwords, message contents, mail contents or addresses, or the rows of an uploaded table. None of them is part of an error response.
- **Mail servers are typed in by people.** Every connection goes through `NetPolicy`: allowed ports and hosts, TLS with certificate checks unless the operator allows plain text, no private addresses unless allowed, and the socket opened to the address that was checked. Calls to Microsoft go to its fixed hosts only.
- **Mail is foreign content.** It is shown as text, never as HTML; attachments are served as `application/octet-stream` downloads; mail reaches the model only when the person asks (a summary, a draft, a question in the conversation beside the mailbox), framed and labelled, and nothing is sent without the confirmation in the front end.
- **Everything belongs to its owner.** Every query is filtered by the person's subject; another person's id answers 404.
- **Model output is data.** No HTML from the model in the workplace's page, images only as links, view suggestions only from the closed set of keys and the known columns, applied by the person. A page of HTML is shown only in the isolated frame of the preview (`api/preview.py`, `api/preview_frame.js`, [ADR 0002](adr/0002-html-preview.md)): never render it elsewhere, never add `allow-same-origin` or another allowance to the frame, and keep `default-src 'none'`.
- **Uploads are limited and read defensively**: size while streaming, rows, columns, unpacked XLSX size, `defusedxml`, no formulas evaluated, no `.xls`.
- **The person's papaia token stays in the installation.** `forward`, `exchange` and identity headers go only to container names and `WORK_MCP_INTERNAL_HOSTS`, and never to a server that names another authorization server. External servers are reached over HTTPS at public addresses only, pinned to the checked address.
- **Nothing is offered or written without a decision.** Servers and tools are offered only after an administrator approved them, with the approved text; writing tools run only after the person confirmed the card; results are framed as foreign content.
- **Deleted stays deleted.** With the erasure journal on, every deletion is journaled before it happens, a database behind the journal serves nothing until the journal is applied, and the journal holds references and HMACs only. `/internal/lifecycle` serves only the core's `papaia-lifecycle` over mutual TLS.
- **Provider tokens and keys are secrets.** Encrypted with `WORK_MCP_CREDENTIALS_KEY`, never returned, never logged, used only for the person's own requests during their session, deleted on disconnect.
- **Copyleft dependencies are not accepted.** The license check rejects GPL, LGPL, AGPL, EUPL, SSPL and OSL in the runtime dependencies of both components.
