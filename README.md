# papaia-work

The workplace of the papaia platform: one place where people work with models, tools and the
services of the suite. The design is in [docs/concept.md](docs/concept.md), the clickable
mock-up in [docs/mockup.html](docs/mockup.html).

## Contents: shell, start page, chat, analysis, mail and personal settings

The first version runs on papaia-work's own conversation engine and contains:

**Sign-in and profile** (concept D9; after 0.1)

- sign-in at the identity provider of the stack (Keycloak in papaia) with the OIDC code flow and
  PKCE; the tokens stay in work-bff, the browser holds one session cookie and a CSRF token;
- the session follows the identity provider: the access token is refreshed when it runs out,
  which carries changed roles and names into the session, and a session that has ended there
  (signed out, expired, ended by an administrator, account disabled) ends in the workplace too;
  back-channel logout ends it at once;
- *Profil* (linked from the settings): name, user name, address with its confirmation, language,
  roles and groups, read from the identity provider's userinfo endpoint each time the page
  opens, the time of the sign-in and the session, and a link to the account at the identity
  provider (Keycloak's account console) to change them;
- signing out ends the session at the identity provider too.

**The frame of the platform** (papaia-kit 0.6.0; after 0.1)

- every page stands in the same frame as the other modules of the platform: the installation's
  name and logo at the top of the sidebar, the module switcher ("Arbeitsplatz" next to "Chat"
  and the other modules the person may use), the navigation (*Übersicht*, *Analysen*, *Post*
  where mail is on, *Konten und Anmeldungen*, *Einstellungen* where papaia Me is missing,
  *Verwaltung* for administrators), and a page header with the page's title and its actions;
- *Gespräche* in the sidebar: the person's latest 50 conversations by day (*Heute*, *Gestern*,
  *Letzte 7 Tage*, *Älter*), the open one marked, each with "Weitere Aktionen" to rename or
  delete it (after a question with "Abbrechen" focused), and "Alle" for the list of every
  conversation; a new conversation, a new title, a deletion and a new answer show there at once,
  and the person's own changes are announced to screen readers;
- a conversation's page header carries its title, "Neues Gespräch" and "Weitere Aktionen"
  (*Umbenennen*, *Als Text exportieren*, *Löschen*); the conversation partner and the choice of
  its model sit below the prompt box;
- at the foot of the sidebar: collapse it to a rail of symbols (remembered in this browser), the
  switch between light and dark, and the account menu with *Sprache* (automatic, Deutsch,
  English), *Mein Bereich*, *Hilfe* and *Abmelden*; below 1024 px of width the sidebar opens as
  a drawer from the "Menü" button;
- changing pages inside the workplace loads no new page: the title, the marked navigation row
  and the marked conversation follow, and the focus moves to the title;
- a page that does not exist, or that the person may not see, says so in the frame ("Nicht
  gefunden oder nicht erlaubt", with the reference); a person whose access to the workplace was
  taken away sees "Kein Zugang" in the frame, with the account menu to sign out;
- the specimen page `/_kit/specimen` shows the kit's reference content with the workplace's own
  components where it has them, for the kit's checks of the look and accessibility.

**Start page** (concept §8.2; after 0.1)

- greeting and prompt box on top, the person's widgets below on a grid of twelve columns;
- "Startseite anpassen": move widgets by dragging them, resize them at their bottom right corner,
  or with the keyboard (arrow keys move, Shift and arrow keys resize); widgets that are in the
  way move down, gaps stay until "Lücken schließen"; add, set up (title, number of entries,
  mailbox and folder, …) and remove widgets, or go back to the default;
- widgets: *Ihre Dienste* (the areas the person may use), *Zuletzt* (latest conversations),
  *Analysen* (latest analyses), *Angeheftete Analyse* (figures and chart of one analysis, pinned
  from the analysis page with "Auf Startseite"), *Post* (the latest mails of one folder),
  *Notiz* (a note written in place) and the widgets modules declare in the platform catalogue
  (a count or a short list, read as the person through an approved, reading tool);
- the layout is stored per person in work-db and follows them across devices; a widget stores
  what to show, never the data: every visit reads again as the person, and a widget whose
  analysis or mailbox is gone says "Nicht mehr verfügbar";
- below 720 px of width the widgets are stacked in reading order.

The services of the suite (from the core's services document) and the task inbox join the start
page when those sources exist.

**Chat module** (concept §10.1)

- sign-in through the identity provider (OIDC code flow with PKCE); the tokens stay on the
  server, the browser holds one session cookie and a CSRF token (D9);
- conversations of the person: new, grouped by day in the frame's panel, the list of all of
  them (loaded page by page while scrolling) with a search over titles and messages that opens a
  conversation at the matching place, rename, delete, export as text;
- answers streamed as server-sent events (§6.4), with the model's reasoning collapsible;
- stop an answer (the partial text is kept as "stopped"), regenerate the last answer;
- edit an own message and send it again: the later messages are removed, after a notice when
  more than one answer or a write that has run goes with them;
- Markdown with tables, code blocks and formulas; no HTML from the model in the page, images shown as links
  and never loaded;
- model choice where more than one model is offered, below the prompt box;
- documents and pictures in a message, added by button, drop or paste: the core's text
  extraction reads PDF, Office and picture files (without it, text files only), the model gets
  them as foreign content with their data class, and the conversation says when a file was used
  only in part ([work-bff.md](docs/work-bff.md#files-of-a-conversation));
- dictation and reading aloud over the speech routes of the model gateway (the core's profile
  `voice`), nothing of the audio kept ([work-bff.md](docs/work-bff.md#dictation-and-reading-aloud));
- German and English, light and dark, phone width.

**Analysis module** (concept §10.2, with the person's own files as the first source)

- upload a table as CSV (UTF-8 or Windows-1252, delimiter and decimal comma detected) or XLSX;
  columns are typed as number, date or text; a title above the table and total or note lines
  below it are skipped and named under "Abfrage anzeigen"; percentages (Excel's percent format,
  "51,2 %" in CSV) stay percentages, and dates on the first of each month show as months;
- the view beside the conversation: group by, measure (sum, average, minimum, maximum, count),
  split by, filters; KPI tiles, bar or line chart, the result as a table, the rows with sorting;
- the figures are computed in work-bff, so the person and the model see the same numbers;
- questions in the conversation beside the view: the model gets the columns, the open view
  with its result and the rows (as many as the budget allows), marked as data from the file;
- the model may suggest another view in a `papaia-view` block; the person applies it with one
  click, and only known columns and settings are taken (D7: data, not code);
- "Abfrage anzeigen" shows the origin and the exact text that goes to the model;
- export of the view or the filtered rows as CSV (German: semicolon and decimal comma).

Datasets read as the person from papaia Data, Studio data views or a database MCP server need the
tools and the token exchange and follow with them (§7).

**Mail module** (concept §10.3, with the person's own accounts as the first source; after 0.1)

- accounts over IMAP, POP3 (both sending through SMTP) and outlook.com (Microsoft Graph, connected
  through the sign-in at Microsoft); configured per person on the page *Konten und Anmeldungen*
  (`/connections`), also where papaia Me lists and removes them, and moving to the connection
  registry later (concept D11);
- the area *Post* with folders, message list and reading pane; search and "unread only", read
  marks (POP3's are kept by the workplace, nothing is deleted on the server), attachments as
  downloads;
- mail is shown as text: HTML mail is converted, so no remote image, script or style is loaded,
  and links show their address;
- reply, reply to all and new mail; "Senden …" first shows a confirmation card with account,
  recipients (external ones marked) and effect;
- a conversation with the partner beside the mailbox, as beside an analysis: with every question
  the model gets the open folder's newest messages (headers and previews) and the open mail,
  framed and labelled as foreign content; "Welche E-Mails sind heute gekommen?" or "Entwirf eine
  Antwort" work there, and a drafted mail comes as a card ("In E-Mail übernehmen") that opens the
  editor, threaded to the open mail where it is a reply;
- "Zusammenfassen" and "Antwort entwerfen" on the open mail; the draft opens in the reply for
  review. Conversations elsewhere point to the *Post* area when asked about mail.

The operator switches the module on with `WORK_MAIL_CREDENTIALS_KEY`, which encrypts the stored
passwords and tokens. outlook.com additionally needs an app registration (see "Containers").

**Tools from MCP servers** (concept [docs/mcp-servers.md](docs/mcp-servers.md), W2)

- the MCP servers of the installation: read from the platform services catalogue
  (`papaia.platform-services/1`, `platform/services.json`) that the core renders from the
  `exposes` declarations of its modules and add-ons; papaia-work does not read LibreChat's
  configuration. Servers an administrator adds, including external ones such as Atlassian's Rovo
  MCP server;
- nothing is offered before a `work-admin` approves the server and each tool under
  *Verwaltung › Anbindungen freischalten* (`/admin/integrations`, the place every module of the
  suite uses; the old paths `/verwaltung/werkzeuge…` lead there); the model gets the approved
  text, a changed tool or
  changed server instructions are not offered until approved again, and pausing a server takes
  effect with the next turn;
- servers of the catalogue receive one exchanged token per server, for the audience of their
  entry (`exchange`); servers an administrator adds can also receive the person's token as in
  LibreChat (`forward`); the person's papaia token never goes to a host outside
  `WORK_MCP_INTERNAL_HOSTS` or to a server that names another authorization server;
- external servers with their own sign-in: discovery through Protected Resource Metadata,
  registration as a pre-registered client, through a Client ID Metadata Document or Dynamic Client
  Registration, code flow with PKCE, `resource` and the `iss` check; each person signs in once,
  the tokens are kept encrypted and used only during the person's own session; API keys of the
  administration or of each person;
- "Werkzeuge" in the composer switches servers on per conversation, with chips above the input;
  new conversations start with the administrator's and the person's own defaults;
- reading tools run at once as the person and show as a line in the answer; writing tools wait
  for a confirmation card ("Ausführen" / "Ablehnen"); results reach the model framed as foreign
  content, and a server is not offered in a conversation whose content (typed text, files, mail,
  tool results) exceeds its data class, which the conversation says;
- follow-up questions get the results of earlier calls again, until the conversation or the
  answer is deleted, within a budget of their own (`WORK_CONTEXT_RESULT_CHARS`);
- *Konten und Anmeldungen › Werkzeuge und Anmeldungen*: own defaults, sign-ins at providers
  with "Trennen", personal keys;
- web search with sources, where the core offers it (see [MCP servers](#mcp-servers)): the answer
  lists what it cites, with title and address, and numbers the cited statements; the other hits of
  the search stand below; the tool line shows the search terms that were sent.

**Code and documents**, where the core offers its sandbox

- new conversations start with code execution, like the search in attached files; both can be
  switched off per conversation;
- the code runs in an isolated session per conversation; the files of the conversation are in it,
  what it writes is downloaded from the answer, and pictures are shown there;
- documents as Word, Excel or PDF, also from a stored template, and the differences between two
  files, where the sandbox offers these tools.

**Preview of web pages**

- a page of HTML in an answer is shown beside the conversation, and follows the changes asked
  for; the source can be copied or downloaded. The preview runs in an isolated frame: no
  scripts and no access to the network ([ADR 0002](docs/adr/0002-html-preview.md)).

**Projects**

- conversations on one topic with instructions and files that apply to every one of them;
  only their owner sees them, and they are not shared. Deleting a project keeps its
  conversations (see [work-bff.md](docs/work-bff.md#projects)).

**Presets**

- instructions, tools and a model under one name: those of the organisation, of add-ons and of
  the operator, released by an administrator, and presets a person writes for themselves, which
  nobody else can open.

**Personal settings** (stored per person, on all devices)

- default model, Enter or Ctrl+Enter to send, reasoning expanded (language and appearance are
  set in the frame);
- personal notes ("what papaia should know about you", "how papaia should answer"), sent with
  every message while switched on;
- download all data as JSON (including the start page), delete all conversations or all analyses;
- a link to papaia Me for settings across the suite (`WORK_ME_URL`);
- in papaia Me: where the platform has papaia Me, people change these settings there, see their
  mailboxes and remove them, and download or delete their conversations, analyses and mailboxes
  with a receipt. work-bff serves the personal-area contract, version 2, for it
  (`WORK_ME_ALLOWLIST_FILE`, see [development.md](docs/development.md#personal-settings-in-papaia-me)),
  and the workplace's *Einstellungen* and *Profil* lead to papaia Me's pages.

Not yet included: view modules and MCP Apps for tool results, search in attached files, memory, further view
modules, the suite's services and the tasks on the start page, the suite switcher; in mail: forwarding,
moving and deleting messages, attachments in outgoing mail, calendars and Microsoft 365 work
accounts beyond the tenant setting. See the rollout in concept §14.

## Layout

| Path | Content | Stack |
|---|---|---|
| [src/work-web/](src/work-web/) | front end: shell, start page, chat, analysis and mail modules, settings | React 19, Vite, TypeScript, TanStack Query |
| [src/work-bff/](src/work-bff/) | back end for the front end with the conversation engine, the analysis computations and the mail connections | Python 3.12, FastAPI, SQLAlchemy, openpyxl, PostgreSQL |
| [tests/](tests/) | tests of both components: `tests/work-bff` (pytest), `tests/work-web` (Vitest) | |
| [docker/](docker/) | Dockerfiles of both images, the nginx template of work-web; front end, back end and database as containers | Docker, Docker Compose |
| [docs/](docs/) | concept, mock-up, the API of work-bff | |
| [scripts/](scripts/) | type check of the kit's TypeScript sources, test server for the kit's browser checks | Bash, Python |

The front end, its tests and ESLint form one npm workspace at the repository root
(`package.json`, `package-lock.json`); the back end is a uv project in `src/work-bff`.

The front end never talks to LiteLLM or the identity provider itself. work-bff writes every
document and links the front end's build into it. In the containers nginx in `work-web` serves
the build and the kit's files and forwards everything else to work-bff; in development the Vite
server does the same. Either way the browser sees one origin.

## Development

Back end (terminal 1):

```sh
cd src/work-bff
uv sync
cp .env.example .env     # WORK_SECRET_KEY, WORK_LITELLM_URL, WORK_LITELLM_API_KEY; WORK_AUTH_MODE=dev
uv run papaia-work-bff   # e.g. http://localhost:8400
```

Front end (terminal 2):

```sh
npm install              # at the repository root: the npm workspace
npm run dev              # open Vite, e.g. http://localhost:5173
```

Vite forwards every document and `/api`, `/auth` and `/_kit` to work-bff (`WORK_BFF_URL`), and
work-bff links Vite's modules into the documents while `WORK_WEB_DEV_URL` is Vite's address,
the same origin as `WORK_PUBLIC_URL`. See [docs/development.md](docs/development.md#development-with-vite)
for other ports.

`WORK_AUTH_MODE=dev` signs everybody in as one fixed person, without an identity provider. It is
meant for local development only.

## Containers

```sh
cp docker/.env.example docker/.env   # fill in the secrets, the identity provider and the LiteLLM key
docker compose -f docker/docker-compose.yml up -d --build
```

The front end listens on `127.0.0.1:8410`. In production it sits behind the TLS proxy of the
stack; keep `WORK_COOKIE_SECURE=true` there.

Build and run both images from the same commit: work-web serves the front end's build, and
work-bff links the same build's files from its manifest (`WORK_WEB_MANIFEST`, set in the image
to `/opt/work-web/manifest.json`). work-web reads `WORK_OIDC_ISSUER` from `docker/.env` as well:
its Content Security Policy allows forms to the issuer's origin, where signing out ends.

### Sign-in

The identity provider needs a confidential client `papaia-work` (concept WORK-P01). In Keycloak:

| Setting | Value |
|---|---|
| Client authentication | on (confidential); its secret goes into `WORK_OIDC_CLIENT_SECRET` |
| Standard flow | on; implicit flow and direct access grants off |
| PKCE method | `S256` |
| Valid redirect URIs | `<WORK_PUBLIC_URL>/auth/callback` |
| Valid post logout redirect URIs | `<WORK_PUBLIC_URL>/*`; a narrower list needs at least `<WORK_PUBLIC_URL>/` and `<WORK_PUBLIC_URL>/_kit/signed-out` (the page after signing out) |
| Backchannel logout URL | `<WORK_PUBLIC_URL>/auth/backchannel-logout`, or work-bff's address inside the stack's network |
| Backchannel logout session required | on |
| Client scopes | the defaults (`profile`, `email`, `roles`, …) |

Everyone who may sign in needs the realm role `work-user` (`WORK_USER_ROLE`); without it the
sign-in is refused. Realm roles reach work-bff in `realm_access.roles` or in a `roles` claim.
Groups show on the profile page when a group membership mapper puts them into a `groups` claim.

`WORK_OIDC_ISSUER` is the issuer exactly as the identity provider names it (for Keycloak
`https://<host>/realms/<realm>`, the host from `KC_HOSTNAME`), and work-bff must reach that
address. With a certificate of a private CA, mount the CA into the container and set
`WORK_OIDC_CA_FILE`. The profile page links to `<issuer>/account` for a Keycloak issuer;
`WORK_OIDC_ACCOUNT_URL` sets another address.

work-bff refreshes the access token when it runs out (Keycloak: after five minutes), so the
realm's *SSO Session Idle* and *SSO Session Max* also limit a session in the workplace, next to
`WORK_SESSION_IDLE_TIMEOUT` and `WORK_SESSION_MAX_AGE`. While the identity provider cannot be
reached, sessions go on and the refresh is tried again a minute later.

### Language and appearance across the suite

Inside the papaia stack, the core service `prefs` (profile `me`) keeps every person's
language, appearance and time zone for all modules. Set `WORK_PREFS_URL` (in the stack
`http://prefs:8080`, on the network `papaia-net`) and the frame reads them from there with the
person's own token, exchanged for the audience `papaia-prefs`, and compares the etag of the
cookie `pk_ui` before every document, so a change in papaia Me or the manager shows on the
workplace's next page when their `pk_ui` reaches it (`WORK_COOKIE_DOMAIN`, below), else within
a minute: the values of a session are read again once they are a minute old. The footer, the
account menu and the settings API (`/api/v1/me/settings`)
write to `prefs` and set `pk_ui`;
`WORK_COOKIE_DOMAIN` (the platform domain, for example `papaia.example.org`) makes `pk_ui` and
`pk_sidebar` cookies of every host below it, so the other modules follow. Empty, both stay
cookies of the workplace's own host.

Reading needs the pairing `papaia-work -> papaia-prefs (r)` of the core, the forms the pairing
`papaia-work -> papaia-prefs (rw)`: without it the identity provider refuses the exchange (or
`prefs` the write), and the forms answer `PK-PREFS-001` (it cannot be saved here yet) instead of
keeping a value no other module would see. While `prefs` cannot be reached, pages render with
the values last read, else with the personal settings in work-db. Without `WORK_PREFS_URL` the
workplace keeps language and appearance in work-db and takes the time zone from
`WORK_TIME_ZONE`, as before.

### Mail

- `WORK_MAIL_CREDENTIALS_KEY` switches the mail module on. It encrypts the passwords and tokens of
  the mail accounts in work-db and is separate from `WORK_SECRET_KEY`. Several keys separated by
  commas allow a rotation: the first encrypts, all of them decrypt. Losing the key means that
  everybody enters their passwords again.
- People type in the servers of their IMAP and POP3 accounts, so work-bff only connects to the
  ports in `WORK_MAIL_PORTS`, only over TLS (`WORK_MAIL_ALLOW_PLAINTEXT` allows plain connections
  for internal relays), and never to addresses in private networks unless
  `WORK_MAIL_ALLOW_PRIVATE_HOSTS` is on, which an on-premises mail server needs.
  `WORK_MAIL_HOSTS` limits the servers to a list. A mail server with a certificate of a private CA
  needs `WORK_MAIL_CA_FILE`.
- outlook.com no longer accepts passwords over IMAP or POP3. Register an app at Microsoft (Entra
  admin center, "App registrations"): supported account types "personal Microsoft accounts", a
  web platform with the redirect URI `<WORK_PUBLIC_URL>/api/v1/mail/oauth/microsoft/callback`, a
  client secret, and the delegated Microsoft Graph permissions `User.Read`, `Mail.ReadWrite`,
  `Mail.Send` and `offline_access`. Its client id and secret go into
  `WORK_MAIL_MICROSOFT_CLIENT_ID` and `WORK_MAIL_MICROSOFT_CLIENT_SECRET`;
  `WORK_MAIL_MICROSOFT_TENANT` stays `consumers` for outlook.com, hotmail.com and live.com.

### MCP servers

- The directory of the installation's servers is the platform services catalogue, mounted read
  only: `WORK_MCP_DIRECTORY_FILE` points at it (inside the papaia stack
  `<PAPAIA_CONFIG_DIR>/platform/services.json`, rendered by `papaia-ctl` since add-on API 7). An
  add-on appears once it declares `exposes:`. work-bff must reach the servers' networks.
- The catalogue's servers are reached with `exchange`: it needs Keycloak's standard token
  exchange on `papaia-work` and the entry's audience per server; an entry whose `azp` does not
  list `papaia-work` is offered to nobody. In the papaia stack the exchange right for a server is
  a confirmed pairing of the client `papaia-work` with the server's audience, with the effects
  of the tools the workplace may use (`r` read, `w` write, `d` delete, `x` check). A pairing the
  stack's bill of materials lists is confirmed with the list at `papaia-ctl setup`; any other is
  added with `papaia-ctl pairing approve --client=papaia-work --audience=<audience>
  --effects=<effects>`, for example `--audience=mcp-qdrant --effects=rwdx` for the Qdrant
  add-ons. Where the installation requires four eyes (`approvals.four_eyes`, always in the profile
  `kritis`), a pairing that writes or deletes waits until a second host account approves it with
  the same command through `sudo`; `papaia-ctl start` then assigns it. Until then the identity
  provider refuses the exchange, and listing the server's tools under *Anbindungen freischalten*
  answers `WORK-MCP-003`. The exchanged token carries only the roles `papaia-work` may pass on
  (`work-user`, `work-admin`, the roles installed modules show their pages to, and
  `papaia-confirm`): a server that grants access by role gives a person through the workplace
  only what it grants to one of them, for the Qdrant add-ons an ACL grant for `work-user` or
  `work-admin` (see [docs/mcp-servers.md](docs/mcp-servers.md) §9.3). `forward`, for servers an
  administrator adds, needs
  the servers' audiences in the access token of the client `papaia-work`: the same audience
  mappers the client `librechat` has. The dev sign-in has no token to pass on.
- Web search is the core's server `websearch.web` (core from 1.16.0, profile `web-search`). The
  core sets `WORK_WEB_SEARCH_SERVER` and `WORK_WEB_SEARCH_DEFAULT`. It reaches people once an
  operator confirmed the pairing (`papaia-ctl pairing approve --client=papaia-work
  --audience=mcp-websearch --effects=rx`) and an administrator approved the server and its tool
  `web_search` under *Anbindungen freischalten*. Search terms go to external search engines.
- Code execution and documents are the core's server `sandbox.code` (core from 1.17.0, profile
  `sandbox`), whose entry the core names in `WORK_SANDBOX_SERVER`. It reaches people once an
  operator confirmed the pairing (`papaia-ctl pairing approve --client=papaia-work
  --audience=mcp-sandbox --effects=rx`; `rwx` where the operator allows network access, whose
  tool waits for the person's confirmation) and an administrator approved the server and its tools
  under *Anbindungen freischalten*. Runtime, memory and network limits are settings of the core.
- Calculation (expressions, dates, units, totals) needs no server: work-bff computes it itself, and
  new conversations start with it. `WORK_CALCULATION_TOOLS=off` takes it away for everybody.
- Hits of the knowledge search (the catalogue entry `qdrant.collections`, `WORK_KNOWLEDGE_SERVER`)
  are listed below the answer with document, pages and collection. It needs the server
  (qdrant-mcp-rbac from 0.7.0 on) approved like any other; pages appear for documents whose ingest
  recorded them.
- `WORK_MCP_INTERNAL_HOSTS` lists the hosts besides container names where the person's papaia
  token may go (for example `host.docker.internal`).
- External servers need `WORK_MCP_ALLOW_EXTERNAL=true`, outgoing HTTPS from work-bff and
  `WORK_MCP_CREDENTIALS_KEY`, which encrypts the people's provider tokens and keys. The redirect
  URI at a provider is `<WORK_PUBLIC_URL>/api/v1/mcp/oauth/callback`; providers that read Client
  ID Metadata Documents fetch `<WORK_PUBLIC_URL>/oauth/client-metadata.json`, which needs the
  workplace reachable from the internet over HTTPS (otherwise Dynamic Client Registration is
  used). For Atlassian, an organisation administrator adds the workplace's address to the domain
  allowlist of the Rovo MCP server.
- Beside a local papaia stack, `docker/docker-compose.papaia.yml` joins work-bff to the stack
  network `papaia-net` (LiteLLM, the MCP servers, Keycloak's back-channel logout to
  `http://papaia-work-bff:8000`) and mounts the stack's local CA. Set `PAPAIA_CONFIG_DIR` and
  `WORK_PLATFORM_DIR=<PAPAIA_CONFIG_DIR>/platform` in `docker/.env`, then
  `docker compose --env-file docker/.env -f docker/docker-compose.yml -f docker/docker-compose.papaia.yml up -d`.

### TLS

Both images listen in plain HTTP unless they get a server certificate. Under the `kritis`
security profile of the papaia core every module service listens with a certificate of the
platform PKI, and so do both images:

- **work-bff:** `WORK_TLS_CERT_FILE` (the certificate in PEM, with its chain) and
  `WORK_TLS_KEY_FILE` (its key, without a passphrase). With both, work-bff serves https only, on
  the same port, with TLS 1.3. Without them it serves plain HTTP.
- **work-web:** the same two variables make nginx serve https only on port 8080, with TLS 1.3.
  With an https `WORK_BFF_UPSTREAM` (for example `https://work-bff:8000`), nginx checks
  work-bff's certificate against the CA in `WORK_BFF_CA_FILE` and the URL's host name, and
  refuses any other certificate. `WORK_BFF_CA_FILE` with a plain `WORK_BFF_UPSTREAM` is refused.
- **Files and users:** each image reads the files once at start, as its own unprivileged user:
  work-bff as uid 999, work-web as uid 101 (nginx). That user must be able to read the key. A
  certificate without its key, a file that user cannot read, or a key that does not belong to
  the certificate stops the start with a message naming the variable. A new certificate takes
  effect when the container is restarted.
- **Names:** work-bff's certificate names the host of `WORK_BFF_UPSTREAM` and every name papaia
  Me reaches work-bff under; work-web's certificate names the host the proxy forwards to.
- **Health checks:** both images check `/healthz` on their own port with the scheme they listen
  with.

`docker/docker-compose.tls.yml` sets these variables and mounts one folder per service from
`WORK_TLS_DIR`, laid out as the core's PKI writes them (`tls.crt`, `tls.key`, `ca.crt`):
`<WORK_TLS_DIR>/work-bff/` with a certificate for `work-bff` and `<WORK_TLS_DIR>/work-web/`.

```sh
docker compose --env-file docker/.env -f docker/docker-compose.yml \
  -f docker/docker-compose.tls.yml up -d
```

work-bff checks its own calls against the CA files it is given. Under `kritis`:

| Calls to | Setting | CA |
|---|---|---|
| Identity provider (sign-in, token exchange, the realm keys of the module API) | `WORK_OIDC_CA_FILE` | the CA of the identity provider's certificate; in the papaia stack the Keycloak CA `<PAPAIA_CONFIG_DIR>/certs/local-ca.crt`, not the platform CA |
| MCP servers of the installation | `WORK_MCP_CA_FILE` | the platform CA bundle, `ca.crt` beside work-bff's certificate |
| papaia-audit | `WORK_AUDIT_CA_FILE` | the CA of the audit ingest; its client certificate comes from `papaia-ctl audit cert`, not from the platform PKI |
| The receiver of the traces and ratings | `WORK_TRACES_CA_FILE` | the CA of the receiver's certificate; it is then the only one trusted there |
| Mail servers | `WORK_MAIL_CA_FILE` | the CA of a mail server with a certificate of a private CA |

## Checks

```sh
uv run --project src/work-bff ruff check . && uv run --project src/work-bff ruff format --check .
(cd src/work-bff && uv run mypy && uv run pytest)
npm run lint && npm run typecheck && npm test && npm run build
```

## Contributing, security and license

- [CONTRIBUTING.md](CONTRIBUTING.md): issues, branches, pull requests, checks.
- [SECURITY.md](SECURITY.md): how to report a vulnerability, and the security design.
- [docs/development.md](docs/development.md): structure and conventions of the repository.
- [CHANGELOG.md](CHANGELOG.md): changes per release.
- [docs/release.md](docs/release.md): releases, images and how to verify their signatures.

papaia-work is published under the [MIT license](LICENSE); the names are covered by
[TRADEMARK.md](TRADEMARK.md). The runtime dependencies and their licenses are listed in
[THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).
