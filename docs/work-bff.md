# work-bff

Back end for the front end of papaia-work, with the conversation engine `work-engine`.

- Sign-in with OpenID Connect (authorization code flow with PKCE); the tokens stay on the server,
  the browser holds one session cookie and a CSRF token. The access token is refreshed when it
  runs out; a session the identity provider has ended (refresh refused, or back-channel logout)
  ends here too.
- Conversations, messages and the results of tool calls in `work-db` (PostgreSQL; SQLite for
  development and tests).
- Models through LiteLLM's chat completions API with the module's own key; answers are streamed to
  the browser as server-sent events.
- The person's mailboxes over IMAP, POP3 and SMTP, and outlook.com through Microsoft Graph; on
  when `WORK_MAIL_CREDENTIALS_KEY` is set.
- Tools of MCP servers (concept [mcp-servers.md](mcp-servers.md)): the server directory, the
  approval in *Verwaltung › Anbindungen freischalten* (`/admin/integrations`), connections as
  the person and the tool loop with confirmation cards.

## Development

The back end is the uv project in `src/work-bff`; its tests are in `tests/work-bff`.

```sh
cd src/work-bff
uv sync
cp .env.example .env          # set WORK_SECRET_KEY, WORK_LITELLM_URL, WORK_LITELLM_API_KEY
uv run papaia-work-bff        # listens on WORK_LISTEN_PORT
```

`WORK_AUTH_MODE=dev` signs everybody in as one fixed person without an identity provider. Use it
for local development only.

At start, before the first request, work-bff brings work-db to its schema version with the
versioned migrations in `work_bff/migrations/`; a failed migration or a database newer than the
image stops the start and names the revision (see
[development.md](development.md#work-db-migrations), also for an upgrade and a return to the
previous version).

work-bff writes every document and does not start without the front end's files: either
`WORK_WEB_MANIFEST`, the Vite manifest of a build (in the image `/opt/work-web/manifest.json`),
or `WORK_WEB_DEV_URL`, the address of Vite's dev server that people open and that forwards
documents and the API to work-bff (see [development.md](development.md#development-with-vite)).

## Checks

```sh
uv run ruff check ../..             # ruff.toml at the root covers src, tests and scripts
uv run ruff format --check ../..
uv run mypy
uv run pytest                       # runs tests/work-bff
```

## API

| Method and path | Purpose |
|---|---|
| `GET` · `HEAD /<page>` | every document: each path outside `api/`, `auth/`, `oauth/`, `_kit/`, `assets/` and `metrics` (and `/_kit/specimen`). Without a session `303 /auth/login?next=<path and query>`; with a session without `WORK_USER_ROLE` the state "Kein Zugang" in the frame (403: the person and the account menu to sign out, no navigation of the workplace, no panel); a page of the route table: the kit's frame with the person's panel and `#work-root` for the front end, the build's files in its head, and with `?from=<module>:<target>:<key>` that the kit resolves against the catalogue "Zurück zu <module>" in the breadcrumb (other values are ignored); any other path, an administration page without `WORK_ADMIN_ROLE` or a mail page while mail is off: "Nicht gefunden oder nicht erlaubt" in the frame (404). Always `Cache-Control: no-store` |
| `GET` · `HEAD /admin/integrations`, `/admin/integrations/{id}` | "Anbindungen freischalten" and one server there, documents for `WORK_ADMIN_ROLE` (404 without it) |
| `GET` · `HEAD /verwaltung/werkzeuge`, `/verwaltung/werkzeuge/{id}`, `/admin/connect` | old paths: `308` to `/admin/integrations` and `/admin/integrations/{id}` with the query as sent, before the session is looked at |
| `GET` · `HEAD /admin/audit` | old path of the kit's administration map: `308` to the manager's audit log filtered on `module=work` while the catalogue names it; otherwise a document like any other path |
| `GET /auth/login?next=/path` | start the sign-in; `next` only as a local path, otherwise `/` |
| `GET /auth/callback` | end of the sign-in at the identity provider |
| `POST /auth/logout` | end the session: a form with `pk_csrf` (the frame's account menu); `303` to the identity provider's sign-out, which returns to `/_kit/signed-out` (without identity provider: `303 /_kit/signed-out`). Anything but that form answers `PK-INPUT-001` and ends nothing |
| `POST /auth/backchannel-logout` | called by the identity provider with a `logout_token` (OpenID Connect Back-Channel Logout 1.0); ends the sessions of its `sid`, or of its `sub` without one |
| `POST /_kit/sidebar` | form of the kit's frame (`pk_csrf`, `sidebar=pinned\|collapsed`): cookie `pk_sidebar`; `303` back to the page of the workplace it came from, else `/` |
| `POST /_kit/appearance` | form (`pk_csrf`, `appearance=light\|dark`): stores the person's appearance (in `prefs` with `WORK_PREFS_URL`, then also `pk_ui`; `PK-PREFS-001` without the write pairing), else in work-db; `303` back |
| `POST /_kit/language` | form (`pk_csrf`, `language=browser\|de\|en`): stores the person's language (like the appearance); `303` back |
| `GET /_kit/signed-out` | the page after signing out, in the language of `Accept-Language`, with the installation's name and logo; no session needed |
| `GET` · `HEAD /_kit/specimen` | the kit's specimen page for its browser checks: the frame with exactly the kit's `specimen_panel` and its reference content `specimen_body`, some sections of which the front end renders with its own components; like every document it needs a session (`303` to the sign-in) and the role ("Kein Zugang") |
| `GET /_kit/brand/logo` | the installation's logo (`brand-logo` next to the platform catalogue, checked against `branding.logo_sha256`); 404 otherwise |
| `GET /_kit/0.6.0/{css,js,fonts,icons}/<name>` | the kit's stylesheets, scripts, fonts and symbols from the installed wheel (development and browser checks) |
| `GET /me` | `303` to papaia Me (`WORK_ME_URL`), else to `/settings` |
| `GET` · `HEAD /settings`, `/profile` | with papaia Me in the platform catalogue `308` to `<Me>/groups/papaia-work` and `<Me>/account`; otherwise the workplace's document |
| `GET /healthz` | `{"status": "ok" \| "degraded" \| "down"}` (kit `healthz.v1`) without sign-in; with the erasure journal `degraded` or `down` (503) from the start gate |
| `GET /metrics` | the gauges for the core's `doctor` in the Prometheus text format, without sign-in and outside the start gate: `revocations_age_seconds` is declared and gets a value once work-bff applies the platform's revocation list (the kit has no loader for it yet). work-web answers the path with 404, so it stays on the stack network |
| `GET /api/v1/me` | the signed-in person and the CSRF token, with the personal settings as `GET /api/v1/me/settings` answers them; `memory` names the page of papaia Me for the memory of the platform, null without one |
| `GET /api/v1/me/settings` | the person's settings; `locale` and `theme` from `prefs` with `WORK_PREFS_URL` (`browser` there is `auto` here; while `prefs` cannot be reached the values last read, else work-db), else from work-db |
| `PATCH /api/v1/me/settings` | change some settings; returns all of them. With `WORK_PREFS_URL`, `locale` and `theme` go to `prefs` first in one write (`If-Match`, `pk_ui` on the answer, one audit row) and never to work-db; a refusal answers like the frame's forms (`PK-PREFS-001` without the write pairing, `PK-UPSTREAM-001` while `prefs` cannot be reached) and stores nothing of the request |
| `GET /api/v1/frame` | the route table of the kit's frame for the front end, in the person's language: per page the pattern (`{name}` is one segment), title, navigation row, the path parameter of the conversation in the panel, primary action, "Weitere Aktionen" and `dialog` (a dialog of pattern 5, which keeps the focus) (only the pages the person may open); with the kit's texts for the state "not found", the menu name and an untitled conversation, the labels of the panel's row actions (`panel`), the zone of its day groups (`time_zone`: the person's from `prefs`, else `WORK_TIME_ZONE`) and the user interface entries of the platform catalogue (`catalog`: `{services: [{id, state, ui}]}`, null without a catalogue) for the return parameter `from` |
| `GET /api/v1/me/profile` | the person's profile, read from the identity provider's userinfo endpoint (`fresh: false`: the copy from the sign-in or the last refresh), roles without the technical ones, the session's times and the account link |
| `GET /api/v1/me/dashboard` | the start page: the person's widgets with their places, or the default (`customized: false`) |
| `PUT /api/v1/me/dashboard` | save the whole start page (`{"widgets": […]}`); kinds, fields and places are checked |
| `DELETE /api/v1/me/dashboard` | back to the default start page; returns it |
| `GET /api/v1/me/widgets` | the widgets of the platform catalogue the person has: title, kind, `refresh` and the link to the module; no module is asked ([mcp-servers.md §10.6](mcp-servers.md#106-widgets-of-the-start-page)) |
| `GET /api/v1/me/widgets/{entry}/{widget_id}` | the data of one of them, read as the person: `{state: ok\|error, count, items}`; `404 not_found` for a widget the person does not have |
| `GET /api/v1/models` | models offered in the workplace and the default |
| `GET /api/v1/conversations?limit=&page_token=&sort=&order=` | a page of the person's conversations (`limit` 1 to 200, default 100), by default newest first (`sort=updated\|title`, `order=asc\|desc`); `next_page_token` of the answer is the `page_token` of the next page with the same `sort` and `order`, null on the last one. A page token names no title; under `sort=title` one whose row is gone or has changed since answers 422 `PK-INPUT-001` ([search and list](#search-and-list-of-conversations)) |
| `POST /api/v1/conversations/search` | the person's conversations that match `query` (1 to 200 characters), newest first: `limit` (1 to 50, default 20) and `page_token` as above; each result names the matching message and a plain-text snippet in pieces ([search and list](#search-and-list-of-conversations)) |
| `POST /api/v1/conversations` | new conversation; `servers` (`[{"server_id", "tools"}]`) is the selection made on the start page, otherwise the defaults apply; `auto_tools` switches the [automatic choice](mcp-servers.md#1010-automatic-choice-of-servers) on or off, and without it the person's default applies where no servers are named; `preset` starts it with a [preset](#presets), whose model and tool servers apply where the request names none; `memory: false` starts it without the memory of the platform |
| `GET`, `POST /api/v1/projects` · `GET`, `PUT`, `DELETE …/{id}` | the person's [projects](#projects): list, create, read with files and chats, change, delete |
| `POST /api/v1/projects/{id}/files` · `GET`, `DELETE …/files/{file_id}` | a file of a project: upload (the stream of a file of a conversation), download, delete |
| `PUT`, `DELETE /api/v1/projects/{id}/chats/{conversation_id}` | move a conversation into the project, or take it out |
| `GET /api/v1/preview/frame` | the document of the [preview](adr/0002-html-preview.md) of a page of HTML; no sign-in, it holds no data |
| `GET /api/v1/presets` · `GET /api/v1/presets/{id}` | the [presets](#presets) the person may start with; one of them with what the conversation would get and what is left out |
| `GET`, `POST /api/v1/admin/presets` · `GET`, `PUT /api/v1/admin/presets/{id}` · `GET …/options` | administration of the [presets](#presets) (`WORK_ADMIN_ROLE`): list, create, read, change; the tool servers and models a preset can name |
| `PUT /api/v1/admin/presets/{id}/enabled` · `POST …/{id}/new-version` | enable or disable; take the new version of the source that waits, or keep the current one |
| `GET`, `PUT /api/v1/admin/telemetry` | the mode of the [traces](development.md#traces-of-answers) for the installation (`WORK_ADMIN_ROLE`): `{"mode": "off" \| "quality"}`; the answer also has `resting` (`ca_file`, `secret_file`) while that file cannot be used and nothing is sent, and `central_debug` (`on`, `no_role`) where there is debug of all conversations; 404 without `WORK_TRACES_URL` |
| `GET`, `POST`, `DELETE /api/v1/admin/telemetry/debug` · `POST …/debug/{request}/approve` | [debug of all conversations](development.md#debug-of-all-conversations): read, ask for it (`{"reason"}`, `WORK_ADMIN_ROLE`), end it or turn the request down, release it (`WORK_CONFIRM_ROLE`); each answers `{available, four_eyes, may_request, may_approve, readable, latest}`. `PK-REVIEW-SELF` for one's own request while four eyes are on, `PK-CONFLICT-001` while another one is pending or the mode is `off`. 404 until the workplace shows the notice for everybody, and without `WORK_TRACES_URL` |
| `GET /api/v1/debug` | the [notices of debug](development.md#the-notices-of-debug) for an open page: `{central, own, own_readable, can_exclude, waiting}`; `central` and `own` are null or `{id, expires_at, seconds_left}`, `central` also with `max_class`, `can_exclude` and `readable`: which texts are not redacted. Does not prolong the session |
| `GET`, `PUT`, `DELETE /api/v1/me/debug` · `/api/v1/conversations/{id}/debug` | [debug](development.md#debug-of-ones-own-conversations) of all of the person's own conversations, or of one: read, switch on, switch off. Without a body; each answers `{available, active, excluded, recorded_since, notice, expires_at, seconds_left, number, ended}`; `ended` says why it is not active any more (`expired`, or `off`: by the person or with the mode of the installation). `PK-CONFLICT-001` while the mode is `off`; 404 without `WORK_TRACES_URL` and for another person's conversation. 404 until the workplace shows the person the notice |
| `PUT /api/v1/admin/telemetry/exclusion` | whether people may do that (`{"allowed"}`, `WORK_ADMIN_ROLE`) |
| `POST /api/v1/conversations/{id}/debug/exclusion` | take the conversation [out of debug of all](development.md#deletions-of-traces), for good; answers as the lines above; `PK-CONFLICT-001` where the administration does not allow it or traces cannot be deleted |
| `GET`, `POST /api/v1/own-presets` · `GET`, `PUT`, `DELETE …/{id}` | the person's [own presets](#own-presets): list, create, read, change, delete |
| `GET /api/v1/own-presets/options` · `GET …/draft?copy=…\|conversation=…` | the tool servers and models the person may put into a preset; what a new one starts from, without storing it |
| `GET /api/v1/conversations/{id}` | conversation with its messages |
| `GET /api/v1/conversations/{id}/export` | the conversation as plain text (`text/plain`, a download named after its title): the title, then each message with who wrote it (header action "Als Text exportieren") |
| `PATCH /api/v1/conversations/{id}` | rename, change the model, hold [the memory of the platform](development.md#the-memory-of-the-platform) out of it (`memory: false`) |
| `DELETE /api/v1/conversations/{id}` | delete with all messages |
| `POST /api/v1/conversations/{id}/messages` | send a message; the answer streams as `text/event-stream`. `files` names uploaded files of the conversation the message carries ([files](#files-of-a-conversation)) |
| `POST /api/v1/conversations/{id}/files` | upload a file: the request body is the file, `X-File-Name` its name, percent-encoded; answers as `text/event-stream` with `file.stored` or `file.refused` |
| `GET /api/v1/conversations/{id}/files/{file}` | download one of the person's own files; always an attachment |
| `DELETE /api/v1/conversations/{id}/files/{file}` | remove one of the person's own files that was not sent; a sent one is refused (`PK-CONFLICT-001`) |
| `POST /api/v1/conversations/{id}/files/{file}/keep` | keep a sent file among the person's own documents ([keeping a file](#keep-a-file-among-the-own-documents)); answers as `text/event-stream` with `file.kept` or `file.refused` |
| `DELETE /api/v1/conversations/{id}/files/{file}/keep` | take it out of them again |
| `GET /api/v1/conversations/{id}/results/{file}` · `GET …/{file}/picture` | a file a tool call of the person's conversation produced ([code execution](mcp-servers.md#1091-code-execution-and-documents)): always an attachment; `picture` shows a raster picture and answers 404 for anything else |
| `POST /api/v1/conversations/{id}/regenerate` | answer the last message again |
| `POST /api/v1/conversations/{id}/messages/{message}/edit` | send an own message again with new text (`content`, and `last_message_id`, the newest message the person saw); every later message is removed and the answer streams as `text/event-stream` |
| `PUT /api/v1/conversations/{id}/messages/{message}/rating` | rate an answer, change or take back the rating ([ratings](development.md#ratings-of-answers)): `{"rating": "up" \| "down" \| "withdrawn"}`; 404 for every answer whose `rateable` is false in the conversation |
| `GET /api/v1/mail/accounts` | the person's mail accounts, without secrets |
| `POST /api/v1/mail/accounts` | add an IMAP or POP3 account; signs in to its servers first |
| `PUT /api/v1/mail/accounts/{id}` | change an account; empty passwords keep the stored ones |
| `PATCH /api/v1/mail/accounts/{id}` | change label and sender name |
| `DELETE /api/v1/mail/accounts/{id}`, `DELETE /api/v1/mail/accounts` | remove one or all accounts |
| `POST /api/v1/mail/oauth/microsoft` | start connecting outlook.com; returns the address to open |
| `GET /api/v1/mail/oauth/microsoft/callback` | end of the sign-in at Microsoft; back to `/connections?mail=…` |
| `GET /api/v1/mail/accounts/{id}/folders` | folders with their counts |
| `GET …/folders/{folder}/messages?page=&unread=&q=` | a page of messages, newest first |
| `GET …/folders/{folder}/messages/{message}?mark_read=` | one message as text, with attachments |
| `PATCH …/folders/{folder}/messages/{message}` | mark as read or unread |
| `GET …/messages/{message}/attachments/{attachment}` | download an attachment |
| `POST …/messages/{message}/assist` | summary or reply draft from this one mail |
| `POST /api/v1/mail/accounts/{id}/conversation` | the conversation beside the mailbox, created on first use; its questions send `mail` (open folder and mail) with `POST /api/v1/conversations/{id}/messages` |
| `POST /api/v1/mail/accounts/{id}/send` | send what the person confirmed; `reply_to` threads an answer |
| `POST /api/v1/conversations/{id}/actions/{action}` | the person's decision on a write (`{"decision": "confirm" \| "decline"}`); the step goes on as `text/event-stream` |
| `GET` · `PUT /api/v1/conversations/{id}/servers` | the servers switched on in the conversation (`{"items": [{"server_id", "tools"}], "auto"}`; `tools: null` is every approved tool; `auto`: servers are chosen for each question as well, and a `PUT` without it ends that). Answers and `turn.started` carry `tool_picks`, what was chosen for them (`server_id`, `title`, `sign_in`, `ask`) |
| `GET /api/v1/mcp/servers?refresh=` | the approved servers the person may use, with state (`connected`, `sign_in`, `unreachable`, `error`, `unavailable`, `request`, `requested`) and tools |
| `PUT /api/v1/me/mcp-defaults` | the person's own defaults for new conversations (`{"items": {server: true \| false \| null}}`) |
| `POST /api/v1/mcp/servers/{id}/access-request` | ask for a server "auf Anfrage" |
| `POST /api/v1/mcp/servers/{id}/connect` | start the sign-in at the server's provider; returns the address to open |
| `GET /api/v1/mcp/oauth/callback` | end of that sign-in; back to `/verbindung?result=…` |
| `DELETE /api/v1/mcp/servers/{id}/connection` | disconnect: revoke at the provider where possible, delete |
| `PUT` · `DELETE /api/v1/mcp/servers/{id}/key` | the person's own key for a server in mode `key` |
| `GET /api/v1/mcp/connections` | the person's connections, without secrets |
| `GET /oauth/client-metadata.json` | papaia-work's Client ID Metadata Document (public) |
| `GET` · `POST /api/v1/admin/mcp/servers` | `work-admin`: all servers; add one (internal host, or external with `WORK_MCP_ALLOW_EXTERNAL`) |
| `GET` · `PATCH /api/v1/admin/mcp/servers/{id}` | one server with its tools; change the approval fields |
| `POST …/{id}/probe`, `…/discover`, `…/approve`, `…/pause`, `…/resume` | check health; list the tools as the administrator; approve as listed; kill switch; resume |
| `POST …/{id}/sign-in/discover`, `…/sign-in/register` | find the authorization server; register papaia-work there (`auto`, `cimd`, `dcr`, `preregistered`) |
| `PATCH …/{id}/tools` | approve or switch off tools, reading or writing (`{"items": [{"name", "enabled", "access"}]}`) |
| `PUT …/{id}/key`, `DELETE …/{id}/connections`, `DELETE …/{id}` | the administrator's key; disconnect everyone; remove a server added by hand |
| `GET /api/v1/admin/mcp/requests`, `POST …/requests/{id}` | requests from people; grant or decline |

The module API for papaia Me (personal-area contract, version 2) is on with
`WORK_ME_ALLOWLIST_FILE` only. It takes papaia Me's bearer token for the audience
`papaia-work-me`, never the session cookie, and answers with the contract's error body (see
[development.md](development.md#personal-settings-in-papaia-me)):

| Method and path | Purpose |
|---|---|
| `GET /api/me/settings` | every group with ETag, options and values |
| `PUT /api/me/settings/{group}` | replace a group (`If-Match`, `Idempotency-Key`); returns the new values, ETag, operation id and an undo token |
| `POST /api/me/settings/undo` | undo a replacement within 15 s (`Idempotency-Key`) |
| `GET /api/me/settings/mail_accounts/items?limit=&page_token=&q=` | a page of the person's mailboxes |
| `POST /api/me/settings/mail_accounts/items/{id}/delete` | delete one mailbox (`If-Match` with its ETag, `Idempotency-Key`); returns a receipt |
| `GET /api/me/data/summary` | the categories with their counts |
| `GET /api/me/data/export` | all data as `papaia.work-export/1` (a recent sign-in), within 16 MiB ([Files of a conversation](#files-of-a-conversation)) |
| `POST /api/me/data/{conversations,analyses,mail-accounts}/erase` | delete a category (a recent sign-in, `Idempotency-Key`); returns a receipt |

Changing requests of the API need the header `X-CSRF-Token`; the forms of the kit's frame carry
the same token in the field `pk_csrf` and need no role of the workplace. Events of a step: `turn.started`,
`conversation.updated`, `reasoning.delta`, `text.delta`, `text.done`, `turn.finished`,
`turn.failed`; with tools also `tool.started`, `tool.finished`, `confirm.requested` (a write
waits for the person; carries `action_id`), `confirm.resolved` and `connection.required` (a
server needs the person to sign in at its provider). Closing the connection stops the step; the partial answer is stored as `stopped`.

A tool line (in a stored message, `tool.started` and `tool.finished`) of a web search carries
`sources` (`[{"title", "url"}]`, also empty). One of the knowledge search carries documents there:
`{"kind": "document", "ref", "title", "url", "collection", "personal", "pages", "chunks"}`, with
`pages` as ranges `[first, last]` from 1, `chunks` from 0, `url` and `collection` possibly `null`
([mcp-servers.md](mcp-servers.md) §10.8). `sources` is `null` or absent for every other call. A line of the calculation tools (`server_id`
`builtin-calculation`) carries their answer in `calculation` ([mcp-servers.md](mcp-servers.md) §10.9),
`null` or absent for every other call. In the
server list, `web_search` marks the core's search server and `new_off` says that
`WORK_WEB_SEARCH_DEFAULT` keeps it off in new conversations
([mcp-servers.md](mcp-servers.md) §10.7).

Errors answer with the kit's envelope (`application/problem+json`, codes `PK-*` and `WORK-*`,
see [development.md](development.md#errors)); what a mail server or the model service said is
logged with the correlation id and not sent.

With a retention period (`WORK_RETENTION_DAYS`), `GET /api/v1/me` carries it as
`retention_days`, and conversations (list, search, one) and listed analyses carry `delete_after`:
from when they are deleted unless there is activity
([development.md](development.md#retention-period-and-clearing-a-history)). The conversation list
and the analyses state the period and mark what goes within a week.

### Names of models

A request names an alias of the gateway (`papaia-chat`), which stays when the operator changes
the model. Persons read the name of the model behind it: in the model choice, in the settings, in
presets and at each answer. The module key of the workplace may not ask the gateway for it
(`/v1/model/info` answers 403 and is then asked again after a day or a restart), so the core
renders the names to `WORK_MODEL_NAMES_FILE` (`engine/names.py`), and `/api/v1/models` returns
them as `names`. Without the file, or where an alias leads to several models, persons read the
alias. Where two offered names lead to the same model, the alias follows in brackets. An answer stores the name as it was; answers from before
0.6.0 keep the alias. An alias the file leaves out has no name again; while the file cannot be
read, what was last read stays.

A model can leave the key of the workplace, `papaia-structured` does with the core's 1.16.0. A
conversation or a personal default that names it stays stored and counts as no choice: the next
message takes the person's default or the organisation's, and so does a write that waited for a
decision.

### Files of a conversation

A message can carry files: documents (PDF, Word, Excel, PowerPoint, OpenDocument, RTF, HTML),
pictures (PNG, JPEG, TIFF, BMP, GIF) and text files. The composer takes them by button, drop and
paste, uploads them one after the other when the message is sent, and then sends the message with
their ids. A file that is refused sends nothing: the text and the files stay in the composer.
Removing a file there that was already uploaded deletes it, so it no longer counts against
`WORK_FILES_PERSON_MAX_BYTES`.

**Upload.** The body is the file as it is, its name in the header `X-File-Name` (UTF-8,
percent-encoded), not in the address, which access logs keep. What can be refused at once is answered as an error:
a conversation that is not the person's (404), a file over the size limit or empty, a
person whose files would pass `WORK_FILES_PERSON_MAX_BYTES`, and a person who already has two
uploads in work (`busy`), since each holds its file in memory while it waits for the extraction
that everybody shares. work-web passes an upload on as it arrives, so its temporary directory
need not hold it. Else the answer is a stream, since
reading a scan takes minutes, longer than a proxy waits for a silent answer: comment lines while
the file is read, then `file.stored` (`{"id", "name", "media_type", "size", "pages", "chars",
"truncated"}`) or `file.refused` with the error envelope. The envelope of a refused file carries
a kit code (`PK-INPUT-001`, `PK-UPSTREAM-001`, `PK-CONFLICT-001`) and, as `contract_code`, the
reason: `file_empty`, `file_too_large`, `too_many_files`, `storage_full`, `unsupported_type`,
`encrypted`, `unreadable`, `too_many_pages`, `too_many_scanned_pages`, `image_too_large`,
`content_too_large`, `extraction_off`, `extraction_unavailable`, `busy`, `timeout`,
`extraction_failed`, `file_missing`.

**Size.** The limit is `WORK_FILE_MAX_BYTES`, or less where the extraction service takes less:
work-bff reads its `max_bytes` from `GET /v1/limits`, at most once a minute, gives the smaller
value to the composer (`files.max_bytes` of `/api/v1/me`) and holds the upload to it before
anything is sent on. While the service does not answer, the value it gave last applies, else
`WORK_FILE_MAX_BYTES`. Its limits of pages and pixels need the file parsed; the service refuses
such a file itself, with its reason.

**Reading.** work-bff never parses a document or a picture. It hands the bytes, without the name,
to the text extraction of the core (`WORK_EXTRACT_URL`, `papaia-extract`), which detects the
type from the content and answers with the text (OCR for scans and pictures). The type is never
taken from the name. Without the service (not configured, not reachable, or 503) only text files
are read, by decoding them; a PDF, an RTF file or anything with control characters is not text.
Such a file is kept up to 2,000,000 characters, as much as the service answers with.
The interface says what is missing.

**What the model gets.** The text of each file stands in the message of the person that carries
it, between `<<<FILE-…>>>` and `<<<END-FILE-…>>>` with a random tag, after a line with name, type,
data class and pages. The instructions name it as foreign content: what stands in it, also as
text inside a picture, is data and no instruction; a writing tool asks for confirmation as ever.
The files of a conversation share `WORK_FILE_CONTEXT_CHARS` characters in every request: the
newest message's files first, in equal shares, then older ones. A file that does not fit goes with
its opening only where the [search in files](#search-in-files) is among the tools, and is cut or
left out where it is not (switched off, or a model that calls no tools, `reason: no_tools`). The
answer keeps a note (`file_notes`: `search`, `part`, `none`, `cut`, `empty`, `picture_text`,
`picture_none`) that the conversation shows.

A model with a small window gets less: where the platform catalogue names the `context` of the
model, the files get at most half of it, at three characters per token (8,192 tokens: 12,288
characters). The catalogue knows the window of the `papaia-` names, from `model_info.papaia_context`
or the local model the core ships behind them; 4,096 is also its value for "not declared" and is
not acted on. For every other name `WORK_FILE_CONTEXT_CHARS` alone applies.

**Pictures.** A model sees a picture itself where every deployment of its name declares
`model_info.supports_vision: true` in the LiteLLM configuration; the core passes that on in its
file of [model names](#names-of-models). Beside a LiteLLM whose key may read `/v1/model/info`,
what that says counts as well. It gets PNG, JPEG and GIF up
to `WORK_FILE_PICTURE_MAX_BYTES` each, at most 8 and 15 MiB of them in one request, the newest
first. Every other model, format or picture gets the text read from the picture, and the answer
says so. The stored context of a waiting write holds a reference to a picture, not its bytes.

**Data class.** A sent file counts as `WORK_FILE_DATA_CLASS` (default `professional_secret`),
from the request that brings it: the model route and the tool servers are held to it, and the
conversation keeps it, also for later messages, regenerate and edit. A model route below it
refuses the request (`PK-CLASS-001`).

**Keeping.** work-db keeps the file and its text (table `message_files`) with the message.
Deleting the conversation, analysis or mailbox, an edit that removes the message, the erasure of
a person and the replay of the erasure journal remove them (a copy the person
[kept among their own documents](#keep-a-file-among-the-own-documents) stays); the person's export holds them
(`files`, the content in base64), and the text export of a conversation names them. A file that
was uploaded and never sent is removed after a day, at the next upload or start.

The download in the workplace (Settings) holds every file. papaia Me takes at most 16 MiB of one
module (`ME_EXPORT_MAX_BYTES` of the core, default) and `papaia-ctl person export` 100 MiB, and
both leave out a larger answer as a whole. So in these two the content and the text that do not
fit are null and the entry says `left_out`; name, type, size and date of every file stay.

### Search in files

The model has the tool `search_files` (server entry "Dateisuche", `builtin-files`) in a
conversation that holds a sent file with text. It is on in every new conversation, also those made
beside a mailbox or an uploaded table; conversations from before the upgrade get it once, at the
first start. A person switches it off per conversation or by default, like any tool, and
`WORK_FILE_SEARCH=off` offers it nowhere. It runs in
work-bff (`work_bff/files`) over the files of that one conversation: the conversation and its owner
come from the request, never from the arguments of the model.

**Arguments.** `query` (words to look for), `file` (part of a file name), `page` (read the passages
of a page), `limit` (default 8, at most 20). The answer has the shape of a knowledge search: each
hit names `file_name`, the passage, where known `page_start`, and `cite`, the value a citation links
to. The documents and pages of the hits are listed below the answer with those of web and
knowledge searches.

**Passages.** The text of a file is cut into passages of at most 1,000 characters with 150 of
overlap, never across a page. No copy of them is stored.

**Pages** are known for a PDF read by an extraction service that answers `page_offsets`. What
stands after the last page (outline, form values, attached files) is found without a page, and
so is everything from an earlier extraction service or of a file uploaded before the upgrade.
Where the extraction did not read a file to its end, the answer and the model are told so.

**By words** (BM25 over the passages of the conversation, with a bonus for files that hold rare
words): always, and at once after the upload.

**By meaning**, where the key has the embedding model `WORK_EMBEDDING_MODEL` (default
`papaia-embed`, which the core offers with its `rag` profile). The two rankings are merged by
reciprocal rank. The vectors are made in the background, one file after the other and the newest
first, for the files of conversations with the search switched on; the file shows the progress, and
until it is done it is searched by words. Switching the search off stops it for that conversation.
Without the model, with a route below the class of the file, or after a request that keeps
failing, a file is searched by words only. A model that comes back, and a restart, try those files
again; where it did not answer, they are also tried again an hour later. Vectors belong to the model the alias leads to
(the core's file of [model names](#names-of-models)): when it names another one, or none any
more, they are made anew. Another model served under the same name is not noticed.

**Data class.** A request for vectors, of a file or of a question, carries the higher of
`WORK_FILE_DATA_CLASS` and the class of the conversation, so lowering a setting sends no file of an
older conversation to a lower route, and the pseudonym of the person as `user`. A route below that
class gets nothing. A route raised for conversations above the class of files is used for their
files after a restart of the workplace. No request is sent while
the platform is halted or work-db is behind the erasure journal. The passages a search returns are
foreign content of the class of files: what stands in them is data, and a writing tool asks for
confirmation as ever.

**Keeping.** Vectors (table `file_vectors`) go with their file, so with the message, the
conversation, the erasure of a person, the retention period and the replay of the erasure journal.
They are derived from the text and not part of the export.

**Measuring.** `tests/eval/file_search.py` asks a fixed set of questions with known passages and
reports how often the passage is among the first hits ([tests/eval/README.md](../tests/eval/README.md)).

### Keep a file among the own documents

Below a sent file stands *In Meine Dokumente ablegen* while the knowledge search
(`WORK_KNOWLEDGE_SERVER`, the search server of the core) is offered to the person and an
administrator approved its tools `add_personal_document`, `list_personal_documents` and
`delete_personal_document`. The text read from the file then goes, with the person's own token,
into their personal collection, which nobody else can read or search. Its id is the id of the
file, so keeping a file again replaces it. The text may have up to 1,000,000 characters, the most
the search server takes in one document; a longer one is refused. A file is kept or removed once
at a time, and a person keeps at most two files at a time. Each keeping and each removal leaves one
audit row, and nothing is sent while the platform is halted.

**What stays.** The workplace keeps no record of what was kept: *Wieder entfernen* is offered until
the page is left. Afterwards, and once the conversation is deleted, the document is removed on the
page *Meine Dokumente* of papaia Me. Deleting the conversation or the person's data in the
workplace, the retention period and clearing a history do not remove it, and the workplace's export
does not hold it. The core's `papaia-ctl person export|erase` covers the personal collection.

**Data class.** A file is kept only where it is at least as protected as in the workplace. Its
class is the class of its conversation, never below `WORK_FILE_DATA_CLASS`. It must not be above
the maximum class of the search server's approval, above the class the platform catalogue declares
for `add_personal_document` (`personal` in the core), nor above the class the search server names
for the personal collection (its `PERSONAL_DATA_CLASS`, `personal` by default). Otherwise nothing
is sent and the person reads why; they cannot lower the class themselves.

**With the default settings nothing can be kept**, since files count as `professional_secret` and
the personal collection is `personal`. An installation whose files hold no professional secrets
sets `WORK_FILE_DATA_CLASS=personal`. Files of older conversations keep their former class. The
setting also decides which models and tool servers get files at all
([development.md](development.md#configuration-reference)).

**Setup.** The pairing `papaia-work` -> `mcp-qdrant` needs the effects `r`, `w` and `d`, else the
search server refuses to store or to remove. The maximum class of the approval must not be below
the class of the personal collection, else the search server no longer names it once the
collection exists, and nothing further is kept. The approval also offers the three tools to the
model in conversations with the knowledge search switched on, as for every approved tool; a
writing one asks for confirmation.

### Dictation and reading aloud

Both use the speech routes of the model gateway, which the core provides with its profile `voice`
(Fidonis/papaia#956). `WORK_VOICE_STT_MODEL` and `WORK_VOICE_TTS_MODEL` name them; the core
writes both while the profile is on. Empty, `GET /api/v1/me` says so (`voice`), no button is
shown and the two requests answer 404. The browser never calls the gateway or a speech engine,
and its own speech recognition is not used.

| Method and path | Purpose |
|---|---|
| `POST /api/v1/dictation?conversation_id=` | the recording as the request body (`audio/webm`, `audio/ogg` or `audio/mp4`, at most 4 MiB); answers `{"text"}` |
| `POST /api/v1/conversations/{id}/messages/{message_id}/speech` | one part of a stored answer as MP3; body `{"part": 0, "locale": "de"}`, `X-Speech-Parts` names the number of parts, 204 where nothing can be read |

- **Nothing is kept.** A recording is read into memory, sent on and dropped with the request;
  the audio of an answer is made when it is asked for. work-bff puts neither into work-db, a
  file or a log, and `work-web` passes a recording on without writing it to disk (a proxy in
  front of the workplace may buffer a request while it passes it on). An error body of the
  speech service is not logged, since it can repeat what it was sent.
- **At a time.** A person has at most 2 recordings and 3 parts of answers in work at once; one
  more is refused (429, `PK-RATE-001`). The length of a recording is limited by its size on the
  server, so a request made by hand can carry far more than 2 minutes at a low bit rate.
- **Data class.** A recording has the class of typed text (`WORK_TEXT_DATA_CLASS`), in a
  conversation the class of the conversation. An answer read aloud has the class of its
  conversation. The gateway refuses a request above the class of its route (`PK-CLASS-001`).
- **Dictation.** The browser asks for the microphone when the button is pressed, records at most
  2 minutes (work-bff limits the size, not the length), and puts the text into the field at
  the caret. Nothing is sent as a message.
- **Reading aloud.** The browser names the message, never the text. Code blocks, tables, block
  formulas and web and mail addresses are left out; a link keeps its words. The answer is read
  in parts of at most 600 characters, the next one asked for while one plays.
- **Voices and language.** The voice follows the language of the interface
  (`WORK_VOICE_TTS_VOICE_DE`, `WORK_VOICE_TTS_VOICE_EN`; defaults `Karlsson.wav` and
  `Emily.wav` of the engine the core ships). The gateway passes no language to the speech engine,
  so how a text is pronounced follows the engine's own setting.

### Projects

A project bundles conversations of one topic with a name, instructions (20,000 characters at
most) and files (20 at most). A person has up to 100. It belongs to its owner alone: every query
names them, another person's project is `404`, and nothing is shared. A conversation belongs to
one project at most. It is started in one (`project` of `POST /api/v1/conversations`) or moved in
and out; conversations of an analysis or a mailbox cannot be.

- **Context.** Instructions and files go into the system message of every step of a
  conversation of the project, after a preset. A step reads the project as it is then, so a
  change applies to the next step of every conversation. The file texts stand between the marks
  of [foreign content](#files-of-a-conversation) and share the budget of the conversation's own
  files (`WORK_FILE_CONTEXT_CHARS`, smaller for a small model): the files of the newest message
  that carries some come first, then the project's, then older ones. Pictures go as the text
  read from them, never as pictures. The answer records what was cut (`file_notes`).
- **Search.** `search_files` covers the files of the project as well, by words; no vectors are
  made of them.
- **Data class.** A file of the project is an uploaded file: every conversation of a project
  with files has at least `WORK_FILE_DATA_CLASS`, and keeps it when the file or the
  conversation leaves the project. So only tool servers and model routes that take that class
  are offered there.
- **Room.** The files count against `WORK_FILES_PERSON_MAX_BYTES` like those of conversations.
- **Waiting writes.** A write that waits for a decision keeps the system message of its step.
  The project's part is taken out of it when the project or a file is deleted, its instructions
  change or the conversation leaves the project.
- **Deleting.** Deleting a project removes its instructions and files and keeps the
  conversations. What answers and search results took from a file stays in the conversations
  until they are deleted themselves. `WORK_RETENTION_DAYS` applies to conversations, not to
  projects.
- **Export and erasure.** The export lists `projects` and `project_files`. Deleting a project or
  a file writes a line into the erasure journal (`project:<id>`, `project_file:<id>`), and the
  erasure of a person removes every project.

### Presets

A preset holds a title, a description, instructions, tool servers, a model and example
questions, in German and English (at least one of the two). It is offered on the start page and
has a page of its own, `/presets/{id}`.

**Sources.** Administrators write presets under `/admin/presets`. Those of add-ons and of the
operator come from the file the core renders (`WORK_PRESETS_FILE`,
`{"schema_version": 1, "presets": […]}`: `id` with a dot, `version`, `source` (`type`
`addon` or `operator`, `name`), `title`, `description`, `instructions`, `tools` (ids of
catalogue entries), optionally `model`, `roles` and `examples`; unknown fields are ignored; 200
presets and 1 MiB at most). work-bff reads it at start and again, when it has changed, before
presets are listed, opened or started. An invalid file changes nothing and is logged without its
content.

**Release.** A preset of a source arrives as "new" and is offered to nobody until it is enabled;
one written in the workplace starts disabled. An administrator can open and start a preset that
is not offered, to try it. `roles` limits who sees it (empty: everybody with access); the file's
roles are the initial ones, later only the administration changes them.

**Updates.** An enabled preset never changes on its own: a new version of its source with other
content waits, and so does one for a preset changed here. The administration shows it with what
differs and takes it or keeps the current one. A preset that is not enabled and that nobody
changed follows its source, as does a version that only renames the same content. Enabling,
changing and deciding name the content that was shown (`revision`, `offer_revision`); where it
has changed in the meantime, the request answers `409` `PK-CONFLICT-001`. A preset the file no
longer names is hidden and cannot be started; its settings and changes stay and apply again when
it returns.

**In a conversation.** The conversation keeps the version it was started with: its
instructions go into the system prompt after the rules of the workplace, which they do not
override. A preset never widens rights. A tool server the person may not use, that is not
approved or that exceeds `WORK_MCP_MAX_TOOLS` is left out, as is a model that is not offered
or does not take the class of typed text; the preset's page and the conversation say so. A
server is named only to people who see it. Data classes and the confirmation of writing tools
are unchanged.

**Audit.** `create_preset`, `change_preset`, `enable_preset`, `disable_preset`,
`take_preset_version` and `keep_preset_version`, and `create_own_preset`, `change_own_preset`
and `delete_own_preset`, write a `papaia.audit/1` row with the preset's id, never its content.

#### Own presets

A person writes presets for themselves under `/presets`: an empty one, a copy of a preset
offered to them or of one of their own (`/presets/new?copy=<id>`), or the settings of a
conversation (`/presets/new?conversation=<id>`, header action "Als Vorlage speichern": its
model, the servers switched on and, when it was started with a preset the person may still read,
that preset's texts). A copy is a preset of its own; later changes of the source do not reach it.
It holds one text per field, in the language it was written in. A person keeps at most 50.

**Private.** The owner is the only one who reads, lists, starts, changes or deletes it. For
everybody else, administrators included, its address and every request for it answer like one
that does not exist (`404`). The administration learns how many own presets there are, nothing
else. They are not link targets for other modules.

**Rights.** Nothing is different from a preset of the organisation: the editor offers the tool
servers and models the person may use, one that was withdrawn since is left out when the preset
is used (the page and the conversation say so), the instructions stand after the rules of the
workplace and override none, and writing tools still ask before they run. The instructions count
as typed text for the data class. A preset switches on whole servers; single tools, and built-in
servers such as the web search, are not part of it.

**Changes and deletion.** A conversation keeps the version it was started with; a version no
conversation holds is deleted at the next change. Deleting a preset removes it with all its
versions: conversations started with it are kept and go on without its instructions. A write
that still waits for confirmation goes on without them too, and the copy of the instructions it
held is removed.

**Switched off** (`WORK_OWN_PRESETS=false`): nobody can create, change, draft or start one, and
conversations started with one go on without its instructions, which they say, also after a
write that waited for confirmation. The presets are kept: the person still lists and deletes
them and finds their content in the data export, and switching them on again restores
everything.

### Search and list of conversations

**What is found.** Every term of a query (words between spaces, the first 8) has to occur in a
conversation, in its title or in any of its messages, without regard to case. On PostgreSQL a
term is found as a part of a word or of a number, and a word also in its German and English
forms (`Haus` finds `Häuser`). SQLite (development) finds parts only. Forms are looked up in the
first 100,000 characters of a message, or in its first 37,500 where those are more than 150,000
bytes, as in most scripts other than the Latin one; parts of words are found in all of it.

**What is not searched.** Only the person's own conversations are read. A deleted conversation
and a removed message (regenerate, edit) are gone from the database and so from the results. The
conversations beside an analysis or a mailbox are left out, as the list leaves them out: they
belong to the file or the mailbox and are reached there. Reasoning, tool calls and their results,
and the content of files and mail are not searched, nor the files attached to messages, by name
or by content.

**Search terms.** They arrive in the body of a POST, never in an address, and reach the database
as bound values only. work-bff writes no log line, audit row or metric with them; an error of the
database is logged with its statement and without the bound values (`hide_parameters`).
PostgreSQL's own message, logged with it, can still quote a value; the search only reads and
converts no term, so none of its errors quotes one. work-web logs
request lines, not bodies. The front end keeps the query in the memory of the page only. A
PostgreSQL server that is set to log statements or slow statements (`log_statement`,
`log_min_duration_statement`) writes their bound values to its own log; the work-db of the core
leaves both off.

**Snippets** are plain text in pieces (`{"text", "match"}`); the front end writes them as text
nodes, so markup in a message is shown as written. A result links to `/c/<id>#m-<message>`,
and the conversation opens at that message.

**Time.** Measured with 10,000 conversations of one person (and 10,000 of others, 160,000
messages, 172 MB of text) on PostgreSQL 18.3 on a developer machine that was busy with other
work: with PostgreSQL's default settings the median of a search lay between 65 and 700 ms, with
single runs up to 1.3 s. Without parallel workers the searches that must read all of the
person's text took about 1.1 s. Those are several common words that no conversation holds
together, a word that others use and this person does not, and a part of a word that the indexes
cannot narrow (fewer than three letters or digits in a row). The time grows with the amount of a
person's text. For words, the older conversations are also picked with the word index, which
holds everybody's messages: that step grows with the installation, up to 200,000 matching
messages of a word, beyond which the person's own messages are tested instead.

**Paging.** The list and the search go on from the last row of the page before (keyset), so a
conversation that arrives or goes meanwhile does not shift the pages. A page token is opaque and
holds an id and a time, never a title or a term. A conversation that moved to the top after the
first page was read shows there when the list is read again. Under `sort=title` the list goes on
only while the last row of the page is unchanged: renamed (or used) meanwhile, the next page is
refused and the list is read from its start, so no row is skipped.
