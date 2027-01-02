# Changelog

All notable changes to this project are documented in this file. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- Thumbs up and down on finished answers, only with a receiver of traces that also takes ratings
  (`WORK_RATINGS_SECRET_FILE`, a secret of its own; off by default). A rating can be changed and
  taken back. The receiver gets the id of the trace and the rating, nothing about the person; the
  workplace keeps the rating with the answer for the person's own view and export. *Verwaltung ›
  Telemetrie* says when the secret cannot be used. Migration 0015 adds the empty column
  `messages.rating`.
- *Verwaltung › Telemetrie* (`/admin/telemetry`), only with a receiver of traces: administrators
  choose for the installation between "Qualität" (the default) and "Aus". "Aus" also ends the
  traces of answers that are being written or wait for a confirmation. Each change is an audit row.
  Migration 0012 adds the table `trace_settings` and the column `messages.trace_period`.
- Debug of all conversations: an administrator asks for it with a reason, a second person with
  the role `papaia-confirm` (`WORK_CONFIRM_ROLE`) releases it, or the administrator alone while
  the platform's `approvals.four_eyes` is off. It ends after 7 days at most. Migration 0014 adds
  the table `trace_debug_central`.
- Debug of one's own conversations, for one or all: until switched off and for 24 hours at most,
  with a random number per conversation to pass on. Migration 0013 adds the table
  `trace_debug_own` and the column `messages.trace_debug_id`.
- One notice of debug above every page, without a way to close it: that what people write is
  recorded and can be read, and for whom debug is on, with the details on request. An answer comes
  under debug only when the words of its case were in view for two seconds before. People switch
  debug on for one or all of their own conversations and get a number to pass on. Who releases
  debug of all conversations is told of a request that waits.
- A conversation can be taken out of debug of all conversations, for good: what was recorded of it is
  deleted, in backups only when they expire, and its later content is replaced. Administrators can
  switch that off; then the notice says so.
- The traces of a deleted conversation are deleted at the receiver (`WORK_DELETIONS_SECRET_FILE`, a
  secret of its own), also after an erasure of a person or the retention period. A receiver that is
  away never holds up a deletion. Migration 0017 adds the table `conversation_traces` and the
  columns `conversations.debug_excluded` and `trace_settings.exclusion`.
- Content in the traces of debug: what went into a model call and came out of it, and the arguments
  and results of tool calls. The workplace replaces every text above the class of the release
  (`personal` for one's own conversations; for all `internal`, or `personal` with
  `WORK_TRACES_CENTRAL_MAX_CLASS`), of an unknown class or from before the release, and asks again
  right before it sends. Migration 0016 adds `messages.data_class` and
  `trace_debug_central.max_class`.
- Credentials are left out of the content of traces whatever its class: passwords, tokens, keys and
  cookies, by the names of fields and by patterns, and wherever they come back in the same answer.
  A password in an ordinary sentence is not always recognised.
- The export of a person's data names the ids of the traces of their conversations, which
  conversations are left out of debug, debug they switched on and what they did about debug of all,
  each only where there is some. The storage declaration describes them in its existing categories.
- After a backup of work-db is restored, the traces for the telemetry add-on are off, every debug has
  ended, and the conversations of the backup are left out of debug of all conversations, until an
  administrator switches the traces on again. Nothing changes where the add-on was never used.
- *Verwaltung › Telemetrie* says when nothing is sent because the CA file or the secret file cannot
  be used.
- Traces of answers for a telemetry add-on (`WORK_TRACES_URL`, `WORK_TRACES_CA_FILE`,
  `WORK_TRACES_SECRET_FILE`; off by default): each answer is one trace with its model calls and
  tool calls, their times, outcomes and tokens, without a person and, outside debug, without
  content. An add-on that is away never holds up an answer. Migration 0011 adds the ids of the
  trace to the answers.
- A preview of web pages beside the conversation: a page of HTML in an answer is shown there,
  follows the changes asked for and can be copied or downloaded. It runs in a sandboxed frame
  without an origin, with a policy of its own: no script of the page and no access to the
  network ([ADR 0002](docs/adr/0002-html-preview.md), Fidonis/papaia#905).
- Code execution and documents, where the core offers its sandbox (`WORK_SANDBOX_SERVER`): new
  conversations start with it, like the search in attached files, and both can be switched off per
  conversation. The files of a conversation are put into an isolated session before a call; what a
  call produces is stored with it, downloaded from the answer and, for pictures, shown there. The
  tool line holds the code and its output, and the differences of two documents stand below it.
  Produced files count against the person's room for files and are part of the export and the
  erasure of a person. Migration 0010 adds the table (Fidonis/papaia#908, Fidonis/papaia#909,
  Fidonis/papaia#910, Fidonis/papaia#911).
- Projects (*Projekte*): conversations on one topic with instructions and files of their own that
  apply to every one of them, within the model's context. The file search covers the files. Only
  the owner sees a project; projects are not shared. A file of a project gives every conversation
  of the project the data class of files. Deleting a project keeps its conversations.
  Projects are part of the export and of the erasure of a person, and deleting one, or a file of
  one, is written to the erasure journal. Migration 0009 adds the tables. An installation that
  replays the erasure journal with 0.6.0 or older cannot apply the lines of a project
  (Fidonis/papaia#912).

### Changed

- With a receiver of traces (`WORK_TRACES_URL`) the log no longer holds the error text of a model
  service or of a tool server's JSON-RPC answer, only code and status: a service may repeat in it
  what it was sent. Without a receiver nothing changes.
- work-bff always runs with one worker process, also when `WEB_CONCURRENCY` is set: running answers
  are held in its memory.
- The message about a setting the workplace refuses at its start names the setting and the reason,
  and no longer repeats the value, which may hold a secret.

## [0.6.0] - 2026-12-29

The workplace of papAIa core 1.16.0. People attach documents and pictures, search the web, their
conversations and long files, start from presets, dictate and have answers read aloud, and the
matching tool servers can be chosen for each question. Typed text and files have data classes of
their own, and work-db is migrated with versioned migrations at start.

**Before the upgrade**

- **Core version.** 0.6.0 is for papAIa core 1.16.0, whose release pins it. With an older core the
  workplace starts; web search, text extraction, speech, memory, presets of add-ons and the names
  of the models come with 1.16.0.
- **Settings in the papaia stack.** A setting named here takes effect once the core passes it to
  `papaia-work-bff`; `src/infra/work/docker-compose.yml` of the core lists those it passes. The
  others need an override of the Compose file and keep their default without one.

- **Model routes.** Typed text and personal notes have a class of their own,
  `WORK_TEXT_DATA_CLASS`, which is `internal` by default; until now they were sent as
  `professional_secret`. A model route declared only up to `internal`, for example one of an
  external provider, can therefore receive typed text that the gateway refused so far. Uploaded
  files, mail and higher tool results keep their class, so such a route still refuses a
  conversation that holds them.
- **Keeping the former classes.** Set `WORK_INPUT_DATA_CLASS=professional_secret`. An
  installation that already sets the variable keeps its value for typed text and files. A copy of
  the former `.env.example` sets it: remove the line to get the new defaults. A core before
  1.16.0 always passes `professional_secret`.
- **Web search.** What a person types can reach a search query. Where web search is on, people
  must not type content above `internal`, or `WORK_TEXT_DATA_CLASS` is raised. A core from
  1.16.0 on offers the search (profile `web-search`); it reaches the workplace once an operator
  confirmed the pairing `papaia-work` to `mcp-websearch` and an administrator approved the server
  `websearch.web`. In security profile `standard` it is then on in new conversations.
- **Tool servers.** A server is offered by the class of the whole conversation, no longer by its
  tool results alone. A conversation continued under 0.2.0 to 0.5.0 with the default settings
  holds `professional_secret` and keeps it, so servers below that class are no longer offered
  there: start a new conversation for them. The same holds beside a mailbox or an uploaded table,
  and in every conversation while `WORK_INPUT_DATA_CLASS` is `professional_secret`.
  A write that still waits for confirmation on such a server is not run.
- **Writing tools.** A writing tool is offered only up to the data class its operation declares,
  which can be below the class of its server. In a conversation above it the tool is missing while
  the server's other tools stay, and the conversation names it. With the declarations of the suite
  this concerns adding, deleting and erasing a person's own documents (`personal`), access rules
  and the data class of collections and a new indexing run (`internal`), and in paperless new tags
  (`internal`) and correspondents (`partner_contact`). A tool result that names no class counts
  as the highest class of its server, so a conversation that holds one of the knowledge search or
  of paperless is usually above these classes and no longer offers them. A new conversation does,
  unless what a person types is classed above the operation.
- **Automatic choice of tool servers.** It is on in new conversations: each question there costs
  one more request to the conversation's model, with the question and the titles, descriptions and
  tool names of the approved servers, and a server can be used without the person switching it on. The web
  search is never switched on this way.
  Its writes are confirmed as before. `WORK_TOOL_CHOICE=off` switches it off for the whole
  installation. Exclude a single server under *Verwaltung › Werkzeuge* ("Darf automatisch gewählt
  werden"); people switch the choice off per conversation or as their default.
- **Saved tool defaults.** A server a person set to "off" is never chosen for them. "Als Standard
  für neue Gespräche speichern" used to store "on" or "off" for every server, so a value saved
  before the upgrade that equals the administrator's default is not taken as such a choice. It
  stays stored (nothing is removed), and it counts again once the administrator's default changes.
  Whoever had meant an "off" on a server that is off by default sets it again under *Konten und
  Anmeldungen*. Every stored value for the web search counts as before.
- **Stored tool results.** work-db now keeps the text of tool results with the conversation, so
  it and its backups hold data from the connected systems until the conversation is deleted or
  the answer is removed (regenerate or an edit). The storage declaration and the person's export
  name it.
- **Files in conversations.** work-db now keeps the files persons attach to messages, with the
  text read from them, until the conversation or the message is deleted: at most
  `WORK_FILES_PERSON_MAX_BYTES` (200 MiB) per person, which backups carry too. Documents and
  pictures need the text extraction of the core 1.16.0 (profile `work`); without it, text files
  only. A model sees pictures only where LiteLLM names it (`model_info.supports_vision: true`).
  work-web now takes requests of up to 21 MiB under `/api/`.
- **Search migration.** The first start adds a column and two indexes for the search and rewrites
  the table of messages: about 75 seconds for 160,000 messages with 172 MB of text on a developer
  machine, and longer with more. The table with its indexes then takes about four times the size
  of the text, up to eight times where it is mostly identifiers or hashes, so keep that much disk
  space free, and as much again while it runs. work-bff answers nothing until it is done; its
  health check now allows 10 minutes for the start. The database user creates the extension
  `pg_trgm`, which the user of the installation's work-db may.
- **Going back after an edit or a deletion.** Editing a message, deleting an own preset, the
  retention period and `history-clear` write lines into the erasure journal that 0.5.0 and older
  do not know: their `erasure-replay` stops at them. Once one of them has written, replay the
  journal with this version before going back to an older one.
- **Retention period.** It is off unless `WORK_RETENTION_DAYS` is set. Setting it deletes,
  from a minute after the next start, every conversation and analysis without activity for
  longer, also those that exist already.
- **Backup.** Make a backup: work-db is migrated at start (work-db migrations below). The widgets
  themselves need no migration and no new setting.
- **Search in files.** The first start adds a table and columns to work-db and switches the file
  search on in the conversations that exist: a long file in them is then searched instead of cut
  off. The search by meaning needs the core's `rag` profile and a route of `papaia-embed` that
  takes the class of files; else files are searched by words and nothing is sent. **Where it
  does, the text of the stored files is sent to that route after the start**, also text that no
  model has seen so far: beyond the old limit, of files uploaded and not sent, and of
  conversations nobody opens again. Raising the class of the route later, or adding `rag`, does
  the same. `WORK_FILE_SEARCH=off`, set before the upgrade, offers the search nowhere and sends
  nothing. Files uploaded before the upgrade have no page numbers.
- **Presets.** work-db gains three tables for presets. Presets of add-ons and the operator appear
  once the core writes `platform/presets.json` (Fidonis/papaia#955); until then, and without the
  file, only those written in the workplace exist. No setting is needed in the papaia stack.
- **Own presets.** People may write presets of their own, which nobody else can open. They are on
  by default; `WORK_OWN_PRESETS=false` switches them off.
- **Widgets.** They appear once a module declares them and the core copies them into
  `platform/services.json` (Fidonis/papaia#938).
- **Approvals.** Widgets are part of what an approval covers: a server whose entry gains or
  changes widgets goes back to "neu prüfen" and is offered to nobody until an administrator
  approves it again.
- **Widget roles.** A widget's roles have to be among the roles modules show their pages to
  (`visible_for_roles` of their user interfaces); another role does not reach the workplace.
- **Start page.** The default start page holds the person's module widgets; a start page a person
  has arranged is not changed. They add such widgets with "Widget hinzufügen".
- **Data class of widgets.** A widget's call asks for no more than the maximum class its server
  is approved with. A search server approved up to `internal` keeps that class also when it is
  approved again: raise it to `personal` under *Verwaltung › Werkzeuge*, or a widget on a
  person's own documents shows the error state.

### Added

- **The name of the model instead of the alias.** The model choice, the settings, presets and each
  answer name the model behind `papaia-chat`, for example `qwen2.5-7b-instruct-q4`. The name comes
  from a file the core writes from 1.16.0 on (`WORK_MODEL_NAMES_FILE`); without it people read the
  alias as before. An answer keeps the name of its model when the operator changes the model.
- **Keep a file**: a sent file can be kept among the person's own documents of the knowledge
  search, which only they can find, and taken out again. It is refused where the documents are less
  protected than the file. With the default settings that is always so: files are
  `professional_secret`, the documents `personal`. `WORK_FILE_DATA_CLASS=personal` allows it for
  new conversations. An administrator has to approve the tools `add_personal_document`,
  `list_personal_documents` and `delete_personal_document` of the search server, and the pairing
  `papaia-work` -> `mcp-qdrant` needs the effects `r`, `w` and `d`. A kept document stays when the
  conversation is deleted, also by the retention period.
- **Route class for tool servers** (#79): a tool call to a server of the platform catalogue names
  the class of the chosen model's route in `X-Papaia-Route-Class`, never above the server's
  maximum class. The search server (qdrant-mcp-rbac 0.7.0) then serves collections above
  `internal` and a person's own documents to a model cleared for them, and refuses them to any
  other; the tool line says so. No header goes to servers an administrator added, or when the
  catalogue does not name the model's route. A server approved with a lower maximum class keeps
  it until an administrator raises it. The search server does not yet name the class of its
  results, so each counts as the server's maximum class (`personal` for the search of the core),
  and only a model cleared for that class can go on with it.
- **Search in files** (#74): long and many attached files are searched instead of cut off. The
  model finds the passages with `search_files` and names file and page, listed with the sources of
  the answer. Files are searched by words, and by meaning where the key has the embedding model
  `papaia-embed` (`WORK_EMBEDDING_MODEL`); the vectors are made in the background with visible
  progress and are deleted with their file. A person switches the search off per conversation or
  by default. Page numbers need the text extraction of the core 1.16.0.
- **Dictate and read aloud** (#78): a button at the input records speech and puts the text
  into the field, for the person to check and send; a button at an answer reads it aloud, with
  pause and stop, leaving out code, tables and addresses. Audio goes through work-bff to the
  speech routes of the model gateway and is not stored or logged. Dictated text has the data
  class of typed text in its conversation, an answer read aloud the class of the conversation.
  Both buttons appear where the core's profile `voice` is on (a core from 1.16.0 on,
  Fidonis/papaia#956); `work-web` now allows the microphone for its own pages.
- **Own presets** (#82): a person writes presets for themselves, from nothing, as a copy of an
  offered one or from the settings of a conversation, and changes, copies and deletes them under
  `/presets`. Nobody else can see or open them; the administration sees their number only. They
  widen no rights: what the person may no longer use is left out and said, and writes are still
  confirmed. Deleting one is written into the erasure journal; the export holds them and the
  erasure of a person removes them. `WORK_OWN_PRESETS=false` switches them off and keeps the
  existing ones.
- **Automatic choice of tool servers** (#77): in a new conversation each question gets the
  matching servers, at most three, chosen by the conversation's model from the approved titles,
  descriptions and tool names of the servers the person may use, and from their own questions only.
  The answer names them, the menu switches the choice off, and a needed sign-in is asked for once.
  A fixed set of questions and its measuring script are in `scripts/tool-choice/`; the choice by a
  model is not measured yet ([mcp-servers.md](docs/mcp-servers.md#1010-automatic-choice-of-servers)).
  Migration of work-db: five columns.
- **Memory across conversations** (#75): with the core's profile `memory`, the model knows what the
  memory of the platform holds about the person, their teams and the company. The workplace keeps
  no memory of its own: people see and change their entries in papaia Me, which the conversation
  and the settings link. A switch in the conversation, and on the start page before the first
  message, holds the memory out of it. Text of files teaches the memory nothing. The personal notes
  stay as they are. Needs a core with Fidonis/papaia#964; without it nothing changes. work-db
  gains the column `conversations.without_memory`.
- **Presets** (#76): instructions, tools and a model under one name. Administrators create,
  change, try, enable and disable them and choose the roles that see them; presets of add-ons and
  the operator are imported and offered once enabled, changes made here outlast updates, and an
  enabled preset takes new content of its source only once an administrator has taken the new
  version, which is shown with what differs. People start a conversation from the start page
  or from the preset's own address `/presets/<id>`, which other modules link as
  `work:preset:<id>`. The conversation keeps the version it was started with; a preset never
  widens rights, and what is left out of it is said.
- **Retention period and clearing a history** (#73): with `WORK_RETENTION_DAYS`, conversations
  without activity for longer are deleted with their messages, files, tool results and search
  entries, those of analyses (with the analysis) and mailboxes (the mailbox stays) included.
  The conversation list and the analyses state the period and mark what goes within a week. An
  answer that is being written is never cut off, and there is no exemption per conversation.
  New commands `history-count` and `history-clear` count and delete the conversations of one
  account, all or those without activity since a date, for `papaia-ctl work clear-history`;
  analyses, settings, sign-ins and mail accounts stay. Each deletion is in the erasure journal
  and the audit, without content. No migration of work-db.
- **Documents and pictures in a conversation** (#57): files are added to a message by button,
  drop and paste. The text extraction of the core reads PDF, Office and picture files, also
  scans; work-bff parses none of them, and text files work without the service. The model gets
  the text, or the picture itself where it sees pictures, as foreign content with file name and
  data class, within `WORK_FILE_CONTEXT_CHARS`, less where the platform catalogue names a small
  window of the model; the conversation says when a file was used only in part. Files count as
  `WORK_FILE_DATA_CLASS`, are deleted with their conversation or message, and are part of the
  person's export; the export through papaia Me (16 MiB) and `papaia-ctl` (100 MiB) lists
  every file but leaves out content and text that do not fit. New settings `WORK_EXTRACT_URL`,
  `WORK_FILE_MAX_BYTES`, `WORK_FILES_PER_MESSAGE`, `WORK_FILES_PERSON_MAX_BYTES`,
  `WORK_FILE_CONTEXT_CHARS` and `WORK_FILE_PICTURE_MAX_BYTES`. New routes under
  `/api/v1/conversations/{id}/files`. The files and their text are not searched. Migration of
  work-db: a new table and an empty column. A file removed before the message is sent is deleted
  and frees its room. Where the text extraction takes less than `WORK_FILE_MAX_BYTES`, its limit
  applies and the message input names it.
- **Web search with sources** (#58): the web search of the core is a tool server of the
  workplace. Once approved it is on in new conversations, the model decides whether a question
  needs a search, and each person switches it off per conversation. The answer lists the sources
  with title and address, only what the search returned and only `http(s)`, and numbers the cited
  statements; the tool line shows the search terms that left the installation. The search is not
  offered to a conversation above the server's data class, which the conversation says and which
  cannot be set above the class the catalogue declares for `web_search`. New
  settings `WORK_WEB_SEARCH_SERVER` and `WORK_WEB_SEARCH_DEFAULT` (`on`/`off`; `off` keeps the
  search off in every new conversation, as the core does in security profile `kritis`). The text
  export lists the search terms and the sources; the person export and the deletion cover them
  with the tool calls they belong to. No migration of work-db.
- **Edit an own message** (#59): an own message can be changed and sent again. It keeps its place
  with the new text; every later message is removed, from the context of the model and from the
  exports, after a notice when more than one answer or a write that has run goes with it. A
  waiting write expires, a write that has run stays done, and the class of the conversation does
  not drop. The edit is audited and journaled as a deletion, and the person export names when a
  message was edited (`edited_at`).
- **Images scanned before the release** (#45): the workflow `Image scan` builds both images for
  both platforms and scans them on a pull request that changes them, and every night for the
  default branch and the newest release branch once it is on `main`.
- **work-db migrations**: work-bff versions the schema of work-db and migrates it at start,
  before the first request, under a lock of the database, so only one process migrates. A
  database of 0.1.0 to 0.5.0 is adopted with its rows; the first migration adds the empty column
  `messages.edited_at`. A failed migration leaves the previous schema and stops the start naming
  the revision; a database newer than the image stops the start as well. Make a backup before
  the upgrade; 0.5.0 still starts on the migrated database, and a return to an older version with
  migrations is a restore of that backup followed by `erasure-replay`
  ([development.md](docs/development.md#work-db-migrations)).
- **Tool results for follow-up questions** (#55): later questions of a conversation get the
  earlier tool calls with their results, marked as foreign content, so a detail of a result can
  be answered without calling the tool again. They have a budget of their own,
  `WORK_CONTEXT_RESULT_CHARS` (default 120,000 characters); the oldest results are left out first
  and the model is told. Results are deleted with their conversation or answer and are part of
  the person's export. Results of answers from before the upgrade are not available.
- **Widgets of modules on the start page**: entries of the platform catalogue may declare
  widgets (`widgets`, papaia-kit 0.4.0), shown as a count or a list to the persons with one of
  their roles. work-bff reads them as the person, only while the server is approved and only
  through a reading tool that is approved, enabled and unchanged; the texts are shown as plain
  text and links come from the catalogue's targets (#34). A widget's call names the class of its
  operation in `X-Papaia-Route-Class`, never above the server's maximum class, so that the search
  server answers for a person's own documents; a result the server names above that class is not
  shown. New routes: `GET /api/v1/me/widgets` and `GET /api/v1/me/widgets/{entry}/{widget_id}`.
- **Documents as sources**: an answer that rests on the knowledge search of the platform (the
  catalogue entry `qdrant.collections`, qdrant-mcp-rbac from 0.7.0 on) lists the documents with file
  name, pages and collection in the numbered list of the web search, each document once and only
  what the search returned, and numbers the statements that cite them. A link appears only where the
  document carries a safe web address. The text export lists them as well. New setting
  `WORK_KNOWLEDGE_SERVER` (default `qdrant.collections`, empty: off).
- **Calculation tools**: the model computes expressions, calendar dates and working days, units and
  totals of small tables with tools of the workplace instead of by itself. They run in work-bff
  without network, use decimal arithmetic, refuse ambiguous numbers, percentages and units, and
  return the input as it was understood; the tool line of the answer shows it with the result.
  They are on in new conversations and are switched per conversation and in a person's defaults
  like a tool server; existing conversations keep their selection. New setting
  `WORK_CALCULATION_TOOLS` (`on`/`off`, default `on`). No migration of work-db.
- **Token budget per answer**: `WORK_TURN_TOKEN_BUDGET` (default `0`, no limit) stops further tool
  calls once the model calls of an answer used that many tokens; the model then writes its answer.
- **Search over the own conversations** (#60): the page of all conversations searches titles and
  messages, shows the matching place and opens the conversation there. On PostgreSQL it finds
  German and English word forms and parts of words and numbers. Only the person's own
  conversations are searched; deleted and removed messages are not found, and the conversations
  beside an analysis or a mailbox are left out, as in the list. Tool results, reasoning and the
  content of files are not searched. The terms travel in the body of the new
  `POST /api/v1/conversations/search` and are not logged.
- **Tool servers bound to the knowledge map** (experimental, off by default, recommended only for
  a pilot; its benefit over the workplace's own rules is not shown yet): with `WORK_KNOWLEDGE_MAP_BINDING=true` and
  `WORK_KNOWLEDGE_MAP_URL` the workplace asks the map, with the person's token exchanged for
  `mcp-knowledge-map` and the data class of the conversation (no question text), which servers may
  be offered for the person and that class; each server still checks the person's token itself.
  Only the intersection with the workplace's own list is offered, with the tools the map lists,
  and the model chooses by the map's texts. Servers marked `unverified` and **servers added by
  hand** are offered only with `WORK_KNOWLEDGE_MAP_ALLOW_UNVERIFIED`; a catalogue server that no
  knowledge source of the map describes counts as `unverified`, and the map's own tool server is
  not offered. The class the map names for a tool holds for the whole step. `..._REQUIRE_CLASS_CHECK`
  (on by default) leaves out servers whose class limits the map does not know: with a map without
  catalogue limits the binding offers no tool server until they are declared or the check is
  switched off. Every call of a tool, a confirmed write included, is checked against the map
  again. The reasons are shown in order of importance (at most three, then "and n more"); a map
  that says no (401 or 403) is told from one that is out of reach. Servers a person switched on stay inside
  the intersection. What the map excluded is shown under the answer. A map that is unreachable,
  slower than `WORK_KNOWLEDGE_MAP_TIMEOUT` (2 s) or answers wrongly leaves the answer without
  servers from outside, with a visible reason. It adds the class limit of single tools, keeps
  servers no knowledge source describes out and checks the roles a second time; it does not bind
  LibreChat, and the target system still decides on data access. Before switching it on: with the
  map down or without a valid catalogue no server from outside is offered, servers added by hand
  and undescribed ones disappear, reading tools of a lower limit (for example Paperless' lists of
  tags and correspondents) are withheld, and the choice needs more input tokens (about 3400
  instead of 800 per question in a synthetic scenario). `WORK_KNOWLEDGE_MAP_BINDING=false` and a
  restart switch it off again. A withdrawn role takes effect with the next renewal of the access
  token plus at most the cache lifetime. Off by default; with it off the map is never called and
  nothing changes. See [mcp-servers.md](docs/mcp-servers.md) §10.10.1.

### Changed

- **Separate data classes for typed text and files** (#56): `WORK_TEXT_DATA_CLASS` (default
  `internal`) and `WORK_FILE_DATA_CLASS` (default `professional_secret`) replace the one default
  of `WORK_INPUT_DATA_CLASS`, which now applies only where it is set, to each of the two that is
  not set itself. An empty value counts as not set. No conversation loses the class it had.
- **Tool servers by the class of the conversation** (#56): a server whose class is below it is not
  offered, also within a step once a tool result raises the class. The conversation names the
  server and the reason instead of leaving it out silently.
- **Writing tools by the class of their operation**: a writing tool of the platform catalogue takes
  content only up to the `data_class_max` of its operation, also an operator's ceiling on it, and
  not up to the highest class of its server. Keeping a file follows the same rule, and with the
  memory of the platform the model gateway does not tell such a tool more than it takes.
- **One model is offered once.** The workplace no longer declares `papaia-structured`, which leads
  to the same model as `papaia-chat` unless the operator changed it. Conversations and settings
  that name it go on with the default model. To offer it, name it in `WORK_EXTRA_MODELS` of the
  core.
- **Links to resources** in a tool result (`resource_link`) reach the model with their URI, no
  longer by name only.
- **Errors reported by a tool** (#55) reach the model between the marks of foreign content, like
  a result.
- **The list of all conversations** (#60) loads page by page while scrolling and is sorted by the
  server. `GET /api/v1/conversations` takes `page_token`, `sort` and `order` and answers
  `next_page_token`.
- **Database errors in the log** name the statement without the values bound to it. PostgreSQL's
  own message, which is logged with it, can still quote a value.
- The workplace runs papaia-kit 0.6.0 in place of 0.4.0.
  Where the sidebar scrolls in a low window, a band at its edge shows that more
  entries lie beyond it.
  Kit 0.6.0 is a visual release: papaia-manager 1.14.0, papaia-me 0.5.0 and this release go
  together.

### Fixed

- **Models that see pictures, and another embedding model behind `papaia-embed`**, are recognised
  in the papaia stack. Both were read from the gateway's `/v1/model/info`, which refuses the key of
  the workplace; they come from the core's file of model names now.
- Starting a workflow of papaia Flow from a conversation. The key that keeps a repeated call from
  running twice was written by the model, which gives two different actions the same one
  ("rueckruf-2026-12-25"); the second was then taken for a repetition and nothing ran. The
  workplace now sets one key per confirmed action and shows it neither to the model nor on the
  card. The same call proposed again keeps the key until it has succeeded, so a call whose answer
  was lost is not run twice. The fields of an object stand on lines of their own on the card
  instead of as JSON.
- "Sources" below an answer lists only what the answer cites. Until now it listed every hit of the
  search, so an answer that had found nothing looked as if documents supported it. The other hits
  stand below it as "Searched, not cited in the answer". The text export of a conversation lists
  all hits as "search results".
- **Limit of tool calls per answer**: one round of parallel tool calls could run more tools than
  `WORK_MCP_MAX_CALLS` allows. The surplus calls are no longer run; the model is told and answers
  with what it has.
- **Tokens of an answer**: `turn.finished` and the stored message count the tokens of all model
  calls of an answer, not of the last one only.
- **Unusable tool arguments**: a call whose arguments hold text that cannot be encoded, `NaN` or
  `Infinity`, or nest deeper than 64 levels is not run, and the model is told. Such a call could
  end the answer with an error and leave the conversation impossible to open.
- **Older conversations can be reached** (#60): the list of all conversations ended after the
  newest 100.
- **A long answer keeps its conversation busy** (#59): a step that ran longer than the model
  timeout plus one minute no longer lets a second message or a regenerated answer start beside it.
- **Documentation**: the papaia core writes `azp` into catalogue entries from 1.15.0, and a
  changed `azp` does not send an approved server back to review.
- A tool server of the installation that refuses a call with an HTTP status and says why in an
  error envelope is shown with that code, for example "not available" or "platform halted", no
  longer as a general tool server error.
- **Refused requests in the audit log**: the workplace asked the gateway for `/v1/model/info` up to
  once a minute, which the papaia core refuses to its key; beside agentgateway each refusal is an
  audit row. After a refusal it asks again after a day or a restart. A LiteLLM that opens the
  route later is noticed as late as that.
- A conversation started on the start page before the list of tool servers has loaded starts with
  the default servers, no longer with none.
- **Erasure journal**: `papaia-work-bff person-erase` and the move of the receipts of 0.1.0 wait
  until work-db is level with the journal, as the other deletions do. `person-erase` then exits
  with 1 and says that the journal has to be replayed first.

### Security

- **work-web image**: takes musl and musl-utils 1.2.6-r5 on linux/amd64 and linux/arm64. It
  completes the fix of CVE-2026-107891 and adds the one of OVE-20261229-0001.

## [0.5.0] - 2026-12-23

The release of the workplace for papAIa core 1.15.0. It has no functional change against 0.4.1.

### Changed

- **Company name**: the license, trademark and contributing notices name Fidonis GmbH without the
  founding suffix (#50).

**Before the upgrade**

- No change in behaviour, configuration or database. No migration runs in work-db.
- Built on 0.4.1: the image of work-web keeps the fixed busybox of that release.
- What 0.4.0 says about the cookie domain and the pairing with `prefs` applies unchanged.

## [0.4.1] - 2026-12-22

A patch release for the image of work-web. work-bff does not change apart from its version.

### Security

- **work-web image**: takes busybox, busybox-binsh and ssl_client 1.37.0-r35 (CVE-2026-124747)
  on linux/amd64 and linux/arm64. linux/arm64 thereby also gets the fix for CVE-2026-38753 and
  CVE-2026-38754, which 0.4.0 lists as open for that platform.

## [0.4.0] - 2026-12-17

The workplace of papAIa core 1.14.0. An administrator offers a tool server in one step, the
shell has the look the manager and papaia Me share, and language, appearance and the state of
the sidebar follow the person between the modules.

**Before the upgrade**

- **Core version.** 0.4.0 is for papAIa core 1.14.0, whose release pins it. With core 1.13.0 the
  workplace starts; that core sets no `WORK_COOKIE_DOMAIN`, and it joins work-bff to an add-on's
  network only where the add-on attaches it itself, not through the confirmed pairing.
- **Cookie domain.** The core sets `WORK_COOKIE_DOMAIN` to the domain its setup derives
  (`PAPAIA_COOKIE_DOMAIN`). Where it is set by hand, it must be the host of `WORK_PUBLIC_URL` or a
  domain above it, else work-bff does not start and names the variable (since 0.3.0). Empty, the
  cookies stay with the workplace's own host.
- **Pairing with `prefs`.** The forms of language and appearance need the pairing
  `papaia-work -> papaia-prefs` with the effects `rw`. An installation that confirmed `r` keeps
  it: revoke it and approve it again with `rw`, else the forms answer `PK-PREFS-001` and store
  nothing.
- **Together with the other modules.** Kit 0.4.0 is a visual release: papaia-manager 1.12.0,
  papaia-me 0.3.0 and this release go together.
- No migration runs in work-db.

### Added

- **A tool server in one approval** (#31): "Freigeben" lists the tools as the administrator when
  none are known, approves every new reading tool ("Alle lesenden Werkzeuge freigeben") and sets
  "In neuen Gesprächen an" in the same step. A server approved without known or approved tools
  says that the model sees none, and a server whose audience is not paired with the workplace's
  client names the `papaia-ctl pairing approve` the operator runs. The tools approved this way
  leave an audit row of their own (`approve_mcp_tools`).

### Changed

- **Proposal "liest" or "schreibt" of a tool not approved yet**: it follows what the server sends
  now. Before, a tool first announced as reading kept that proposal after the server had turned
  it into a writing one.
- **papaia-kit 0.4.0**, whose shell has the look every module now shares. The brand names the
  workplace ("papAIa Work") while the installation keeps the product name, and leads to the start
  page instead of Mein Bereich, which stays in the account menu. Every row of the navigation has
  a symbol in the open sidebar too, and a line at its foot names the releases ("papAIa
  <platform> · Work <release>"). Running text takes the full width of the page.
- **One sidebar state for all modules**: `pk_sidebar` is kept for the domain of
  `WORK_COOKIE_DOMAIN` through the kit's function. The first change removes the cookie an earlier
  release set for the workplace's host alone, which could hide the shared one. A change of the
  language or the appearance does the same for `pk_ui`.
- **Language or appearance without the write pairing**: where the pairing `papaia-work ->
  papaia-prefs (rw)` is missing, the forms answer `PK-PREFS-001` (the setting cannot be saved here
  yet, the contact point helps) instead of `WORK-MCP-003`, whose text is about a tool server.

### Fixed

- **work-bff image**: takes login and passwd 1:4.13.1+dfsg1-0+deb12u1 (CVE-2026-150246) from
  bookworm-security, next to PAM, zstd, zlib, glibc and util-linux; the pinned
  `python:3.12-slim-bookworm` digest still ships 1:4.13+dfsg1-1+deb12u2. work-web is built on
  Alpine and does not contain them.
- **work-web image**: takes busybox, busybox-binsh and ssl_client 1.37.0-r34 (CVE-2026-38753,
  CVE-2026-38754) on linux/amd64. Alpine does not publish r34 for aarch64 yet, so the
  linux/arm64 image keeps 1.37.0-r32.
- **The workplace's settings in papaia Me without the model gateway**: papaia Me showed none of the
  workplace's groups while the gateway could not be found or was slow, as reading them waited for
  the list of models longer than papaia Me waits for a module. The list now has one second,
  name lookup included; after that the groups come with the organisation's default and the
  person's own model. Another model cannot be chosen until the gateway answers again.
- **work-web follows work-bff's address** (#37): nginx looked up the name of work-bff once, when
  it started. A recreated work-bff (an upgrade of that service alone, an add-on that joins it to
  its network) got another address, and people's requests with their cookies went on to the old
  one, which another container could have taken. nginx now looks the name up again after 10
  seconds and answers `502` while there is none; over TLS it still checks work-bff's certificate
  and name. work-web also starts while work-bff cannot be found yet. `WORK_BFF_UPSTREAM` takes no
  path any more: `http(s)://<host>[:<port>]`.
- **A tool server that refuses the person is not listed**: a server that answers the person's
  own call with 403 (no role for the module) no longer shows as "gestört" in "Werkzeuge"; it is
  left out of the person's servers, new conversations do not start with it, and a saved
  selection that still holds it drops it. Real outages keep their state.

## [0.3.0] - 2026-12-14

The workplace of suite 1.13.0. Language, appearance and time zone come from the core service
`prefs`, so papaia Me, the manager and the workplace show the same choice; the pages sit in
the kit's column and take the whole width; work-bff answers `/metrics` for the core's `doctor`;
and the release job no longer runs npm under emulation.

### Changed

- **Pages in the kit's column** (#32): the pages and the start page keep only the room a focus
  ring needs and start at the left edge of the kit's column, instead of adding their own padding
  and a narrow centred column. List pages (analyses, accounts and sign-ins, help) take the whole
  width; running text keeps its measure through the kit's base styles, and only forms stay at
  44 rem. The composer is one raised box, the suggestions under it are light pills, and the
  upload area of the analyses list is a raised surface like the kit's state pages.

### Fixed

- **`/metrics` for the core's `doctor`** (#23): work-bff answers `GET /metrics` without sign-in
  and outside the erasure journal's start gate, in the Prometheus text format, instead of
  redirecting to the sign-in. It declares the gauge `revocations_age_seconds` of the kit contract,
  which gets a value once work-bff applies the platform's revocation list (the kit has no loader
  for it yet); until then `doctor revocations_age` reports that the module does not report the
  gauge, instead of an answer `303`. `metrics` is a reserved path like `api` and never a document,
  and work-web answers `/metrics` with 404, so the metrics stay on the stack network.
- **Release job without npm under emulation** (#25): the stages of both images that run npm
  (the front end's build, and the kit's files in work-web) run on the build platform, as their
  files do not depend on it; `npm ci` of the arm64 build no longer runs under QEMU, where it
  could hang after `uncaught target signal 4`. The release job of the workflow `Docker` stops
  after 30 minutes instead of GitHub's six hours.
- **Language, appearance and time zone from `prefs`** (#26): with `WORK_PREFS_URL` the frame
  takes them from the core service `prefs` (papaia-kit `papaia_kit.ui.prefs`) with the person's
  token exchanged for `papaia-prefs`, reads them again when the etag in `pk_ui` changes or a
  minute after they were read (a cookie of another module's host never reaches it), and the
  forms `/_kit/appearance` and `/_kit/language` write there with `If-Match` and set `pk_ui`, so
  papaia Me, the manager and the workplace show the same choice. `WORK_COOKIE_DOMAIN` sets
  `pk_ui` and `pk_sidebar` for the platform domain. Without the write pairing
  `papaia-work -> papaia-prefs (rw)` the forms answer `WORK-MCP-003` and store nothing; a
  `prefs` that cannot be reached falls back to the values last read, else to work-db. Without
  `WORK_PREFS_URL` nothing changes.
- **Settings in `prefs` as well** (#26): with `WORK_PREFS_URL`, `GET /api/v1/me/settings` and
  `GET /api/v1/me` answer `locale` and `theme` from `prefs` (same fallback as the frame), and
  `PATCH /api/v1/me/settings` writes them there in one write with `If-Match`, `pk_ui` and one
  audit row, never to work-db. A refused write answers like the frame's forms and stores
  nothing of the request, the other settings included. Other settings stay in work-db; the
  module API for papaia Me does not touch language and appearance.
- **Cookie domain that does not cover the host** (#26): `WORK_COOKIE_DOMAIN` must be the host of
  `WORK_PUBLIC_URL` or a domain above it. A browser drops a cookie whose domain does not cover
  the host that sets it, so `pk_ui` and `pk_sidebar` were never stored and nothing said why;
  work-bff now refuses to start with such a setting.
- **Mailbox listing test** (#24): `test_listing_and_deleting_a_mailbox` gives its two mailboxes
  times one second apart, so its expected order no longer depends on the clock (on a coarse
  clock, such as the one of Windows, both could get the same time). The listing is unchanged.

## [0.2.0] - 2026-12-12

The workplace of suite 1.12.0. Each model request names its data class, and both images can
serve TLS with a certificate of the platform PKI. With a journal key, every deletion of
personal data goes into the erasure journal first, and a person can be erased and exported
across all tables. The conversation sits in the side panel of papaia-kit 0.3.1, and the
release images are reproducible: the release tag records their digests before anything is
pushed.

### Added

- **Data class of every model request** (#5): each chat request names its class in the header
  `x-papaia-data-class`, as the core's model gateway expects (papaia ADR 0031). The class is the
  highest of what people put in (`WORK_INPUT_DATA_CLASS`), mail (`WORK_MAIL_DATA_CLASS`, beside
  a mailbox and in the mail assistant), the tool results the model received and the class the
  conversation already holds; it never drops within a conversation. Both settings default to
  `professional_secret`, so requests go out as before until an operator lowers them. A refusal
  by class (`PK-CLASS-001`) names the class of the request; where the platform catalogue names
  the class of a model's route, the model choice marks models below the conversation's class
  and work-bff refuses before it stores or sends anything. The model ids are the core's
  aliases (`papaia-chat`, `papaia-structured`) ([development.md](docs/development.md#data-class-of-model-requests)).
- **TLS in both images** (#10): with `WORK_TLS_CERT_FILE` and `WORK_TLS_KEY_FILE`, work-bff and
  work-web serve https only, with TLS 1.3; with an https `WORK_BFF_UPSTREAM`, work-web checks
  work-bff's certificate against `WORK_BFF_CA_FILE` and the upstream's host name. Without the
  settings both stay on plain HTTP. A half configuration or a file the image's user cannot read
  stops the start; the health checks follow the scheme. `docker/docker-compose.tls.yml` mounts
  certificates laid out as the papaia core's PKI writes them ([README](README.md#tls)).
- **Erasure journal** (#4): with `WORK_ERASURE_KEY_FILE`, every deletion of personal data
  (through papaia Me and in the workplace itself) is written into papaia-kit's erasure journal
  before it happens, with the receipt id of papaia Me; the journal's local copy lives on the new
  volume `work-erasure`, which no backup holds. A database behind the journal (after a restore
  or rollback) answers `503` until `erasure-replay` has deleted again what the journal names;
  `post-restore` ends the sessions of the backup. The core reaches both as commands of the image
  and, with `WORK_LIFECYCLE_PORT`, as `POST /internal/lifecycle` over mutual TLS. Receipts kept in
  work-db by 0.1.0 move into the journal on the first start with the key. Without the key
  nothing changes ([development notes](docs/development.md#erasure-journal)).
- **Erasure of a person** (#4): `papaia-work-bff person-erase` deletes every row of a person
  across all tables, removes the person's name from administrators' decisions, journals the
  erasure and prints the receipt the core's `papaia-ctl person erase` expects;
  `person-export` prints the person's export. The core calls these commands and binds the
  journal's key and folders only in a later version (Fidonis/papaia#521); until then the
  workplace in the papaia stack runs without the journal, exactly as 0.1.0.
- **A complete export** (#4): `papaia.work-export/1` also holds tool calls (arguments, never
  results), sign-ins to tools (server, account, scopes, last use; never secrets), the choice of
  tools, access requests with their grants and the data class of each conversation.
- **Storage declaration** (#4): `src/work-bff/work_bff/me/exposes.yaml` declares the profile's
  entries with the volume `work-erasure` (`backup: exclude`), `person_erase` for sign-ins,
  choice of tools, access and settings, and the receipts' retention after the journal's; it
  passes `papaia-kit conformance manifest --core-profile`.

### Changed

- **Conversation in the kit's side panel** (papaia-kit 0.3.1): beside the analysis and the
  mailbox, the conversation is the kit's side panel with its composer. On wide screens the page
  column is centred and the panel grows with it, to about a third of the width (at least 26rem,
  at most 40rem); the message field takes the whole width, with the tools and send in the row
  below. Width and closed state are kept per device and view; a width saved by the earlier panel
  no longer applies. On a phone the view and the conversation take turns.
- **Reproducible release images** (#8): every build of one commit gives the same images.
  `scripts/release-images.sh` builds work-bff and work-web for linux/amd64 and linux/arm64 with
  a pinned BuildKit and the commit time; the release tag records the two index digests, and the
  workflow `Docker` pushes only when its build matches them. The labels `version`, `revision`
  and `created` follow the commit. The images no longer carry an SBOM or provenance in their
  index; a CycloneDX SBOM of each platform is attested to its manifest instead
  ([release process](docs/release.md)).

### Fixed

- **A refused token exchange is a setup step** (#15): when the identity provider refuses the
  exchange for a catalogue server's audience (in the papaia stack: no confirmed pairing of
  `papaia-work` with it), listing or calling the server answers `WORK-MCP-003` ("nicht
  vollständig eingerichtet", 403) instead of `WORK-AUTH-101` (an unreachable service, 502), the
  person sees the server as "nicht verfügbar", and the log names the audience. The README names
  the pairing step (`papaia-ctl pairing approve --client=papaia-work --audience=<audience>`) and
  the roles an exchanged token carries: a server that grants access by role, such as the Qdrant
  add-ons with their ACL, takes effect through the workplace only for grants to these roles.
- **work-bff image**: takes libc6 and libc-bin 2.36-9+deb12u15 (CVE-2026-136270) and the
  util-linux packages 2.38.1-5+deb12u4 (CVE-2026-53613) from bookworm-security, next to PAM,
  zstd and zlib; the pinned `python:3.12-slim-bookworm` digest still ships 2.36-9+deb12u14
  and 2.38.1-5+deb12u3.
- **Reproducible work-bff image**: the package upgrade step also removes
  `/var/log/alternatives.log`, into which update-alternatives writes the time of the build when
  util-linux is upgraded; two builds of one commit gave different work-bff digests before.

## [0.1.0] - 2026-12-06

The first version of the workplace, on its own conversation engine. See the
[README](README.md) for what it contains and the [concept](docs/concept.md) for where it goes.

### Added

- **Shell**: sign-in through the identity provider (OIDC code flow with PKCE, tokens
  only on the server, one session cookie and a CSRF token), sidebar, person menu,
  German and English, light and dark, phone width.
- **Chat module**: conversations grouped by day, rename and delete; answers streamed
  as server-sent events with the model's reasoning collapsible; stop and regenerate;
  Markdown with tables, code and formulas, no HTML from the model; model choice.
- **Analysis module**: upload a table as CSV or XLSX. Titles above the table and total
  or note lines below it are skipped, percentages stay percentages, and monthly dates
  show as months. The view (group by, measure, split by, filters) is computed in the
  back end with KPI tiles, a bar or line chart, the result table and the rows; the
  conversation beside it gets the same figures, suggests views to apply with one click,
  and "Abfrage anzeigen" shows the exact text sent to the model. Export as CSV.
- **Personal settings**: language, colour scheme, default model, send key, reasoning
  shown, personal notes for the model; download of all data and deletion of all
  conversations or analyses; a link to papaia Me.
- **Personal settings in papaia Me**: the module API of the personal-area contract, version 2,
  for papaia Me (`/api/me/settings`, `/api/me/data`), on with `WORK_ME_ALLOWLIST_FILE`. The
  declaration `personal-settings.yaml` names the groups conversation, notes and mailboxes and
  the data categories conversations, analyses and mailboxes. Every request passes the kit's
  check chain for the audience `papaia-work-me` (never the session cookie); groups carry ETags,
  replacements need `If-Match` and `Idempotency-Key` and can be undone within 15 seconds;
  mailboxes are deleted one at a time; summary, export (`papaia.work-export/1`) and erasure
  with receipts, export and erasure after a recent sign-in; one audit row per write without
  values; the platform halt before every write. The kit's suite `me-v2` passes in the tests.
  With papaia Me in the platform catalogue `/settings` and `/profile` answer `308` to papaia
  Me's pages. Mailboxes and the sign-ins at tools moved to the new page *Konten und
  Anmeldungen* / *Accounts and sign-ins* (`/connections`), which stays in the workplace.
- **Containers**: images for work-bff and work-web and a compose file with PostgreSQL.
- **Sign-in and profile**: the session follows the identity provider (refresh of the access
  token with the current roles and names, sessions ended there end here, back-channel logout);
  a profile page with the person's details from the identity provider's userinfo endpoint,
  their roles and groups, the session's times and a link to the account at the identity
  provider.
- **papaia-kit**: the pinned release 0.2.0 of the platform's contract package, vendored with
  `kit.lock`; licenses are checked against its shared policy and `THIRD_PARTY_LICENSES.md`
  is rendered by it; its word and commit checks run in CI.
- **Platform contracts**: the correlation id of a request reaches LiteLLM and the MCP servers
  of the installation; deletions, sent mail and every change to the integrations under
  administration leave an audit row (`papaia.audit/1`) in the outbox of work-db, delivered to
  papaia-audit with a client certificate; while the platform is halted, messages, sending,
  deletions and those changes are refused (`PK-HALT-001`).
- **Error envelope**: every error answer is the kit's envelope (`application/problem+json`)
  with a `PK-*` or `WORK-*` code, its class and the request's correlation id; internal codes
  and the words of mail servers and the model service stay in the log. Stream events, stored
  answers, tool lines and the returns from a sign-in carry the same codes. work-web rebuilds
  the texts from code and class in the person's language and adds the reference ("Kennung").
  A token refused by an integration answers 403, so it no longer ends the session in the
  browser; a too long message or file and a stale page answer 422 and 409, the mail account
  limit 429.
- **Routes of the kit's frame** in work-bff: the forms `/_kit/sidebar` (cookie `pk_sidebar`),
  `/_kit/appearance` and `/_kit/language` (stored with the personal settings) with `pk_csrf`,
  each answering `303` back to the page of the workplace it came from; the page after signing
  out `/_kit/signed-out` with the installation's name and logo; the checked logo
  `/_kit/brand/logo` from the platform catalogue; the kit's files under `/_kit/0.2.0/` for
  development; `/me` leading to papaia Me or the settings. `POST /auth/logout` also takes the
  frame's form and returns through the identity provider to `/_kit/signed-out`, which its
  client has to allow as post-logout redirect. New settings in use: `WORK_INSTALLATION_NAME`,
  `WORK_TIME_ZONE`.
- **Documents from work-bff**: every page is written by work-bff. Without a session it leads to
  the sign-in and back to the page (`/auth/login?next=…`); a person who lost the workplace's
  role sees "Kein Zugang" with the kit's texts and can sign out; otherwise the front end's
  document links the build's files from the Vite manifest, without inline script. nginx in
  work-web serves the build and the kit's files itself, forwards everything else (the kit's
  routes and `/me` included) to work-bff, and adds `Referrer-Policy: same-origin` and the
  identity provider's origin as `form-action`. Both images build the front end in one identical
  stage. New settings: `WORK_WEB_MANIFEST` (required; set in the image), `WORK_WEB_DEV_URL`
  (development with Vite), and `WORK_OIDC_ISSUER` for work-web.
- **The kit's frame around every page**: work-bff renders each page in the frame of papaia-kit
  (module switcher, navigation by role and module, the person's conversations by day in the
  panel, footer with the sidebar, appearance and account menu, page header with the page's title
  and actions); work-web renders only the content, mounted into `#work-root`, and keeps the
  frame in step on every change of route (`pkShell.update`, the frame's links opened by the
  router, the header actions of the open page). New: `GET /api/v1/frame`, the pages `/c` (all
  conversations), `/c/{id}/rename`, `/c/{id}/delete` and `/help`, the text export
  `GET /api/v1/conversations/{id}/export`, and "Nicht gefunden oder nicht erlaubt" in the frame
  for unknown paths and pages without their right. The conversation partner and the model
  choice moved into the composer.
- **Conversations in the module panel**: once work-web has mounted it renders the panel's rows
  itself with the kit's markup, grouped by day with the kit's `panelPeriod` in `WORK_TIME_ZONE`
  (new in `GET /api/v1/frame`: `time_zone`, the row actions' labels and `dialog` per page), so
  a new conversation, a new title, a deletion and a new answer show without a new page; the
  person's own changes are announced in the frame's status region. Renaming and deleting load no
  new page; deleting asks with the kit's dialog of pattern 5, the focus on "Abbrechen".
  Without script the rows written by work-bff stay. The kit's buttons and menu items inside the
  content keep the kit's font and colours.
- **Pages and administration on the kit**: the approval of MCP servers is "Anbindungen
  freischalten" / "Enable integrations" at `/admin/integrations` and `/admin/integrations/{id}`,
  with the name and place of the kit's administration map, in the group *Verwaltung* for
  `work-admin`, followed by "Audit-Log (in Manager)" where the platform catalogue names the
  manager's audit log; the old paths `/verwaltung/werkzeuge` and `/verwaltung/werkzeuge/{id}`
  (and the map's `/admin/connect`, `/admin/audit`) answer `308` with the query kept. A link from
  another module with `?from=<module>:<target>:<key>` shows "Zurück zu <module>" in the
  breadcrumb, resolved with the kit against the catalogue by work-bff and, after a change of
  route, by work-web; other values are ignored. `ui/pages.yaml` lists every page with its kinds,
  targets, primary actions and seven guided paths. The catalogue entry `work` with the targets
  `conversation`, `analysis`, `mail` and `admin` is kept for the core's profile
  (`UI_ENTRY`, see docs/development.md). `GET /api/v1/frame` carries the catalogue's user
  interface entries (`catalog`).
- **Symbols, tokens and styles on the kit**: every symbol comes from the kit's sprite under
  `/_kit/<version>/`, through one component with the kit's markup; `@tabler/icons-react` is
  gone. Colours, fonts and radii come only from the kit's tokens, which a test checks in every
  source of the front end; chart series take the kit's seven chart colours, and the eighth and
  every later series is drawn as "Andere" / "Other". The front end writes no style attribute
  any more, so the Content Security Policy allows styles from the own origin only
  (`style-src 'self'`); the conversation beside a view resizes in steps of 2rem.
- **"Kein Zugang" in the frame**: a session whose person lacks the workplace's role gets the
  kit's state in the frame (403) with the person's name, the account menu to sign out and no
  navigation of the workplace or panel, instead of a page of its own; still no session is
  created for people without the role.
- **Specimen page** `/_kit/specimen` for the kit's browser checks: the frame with exactly the
  kit's specimen panel and its reference content, in which work-web renders its own actions
  menu and dialog of a deletion under the same hooks; `scripts/serve-specimen.py` runs work-bff
  with a fixed person and synthetic data on a port of `127.0.0.1` for those checks.
- **The kit's browser checks in CI** (job "Browser checks", in the Playwright image the kit pins):
  `pk-conform` checks the specimen page and compares the frame's zones with the kit's reference
  images of the module `work`; `pk-audit` runs axe-core over the pages of `ui/pages.yaml` that
  need no other module, light and dark, with the accepted findings of `ui/a11y-known.yaml`.
  `scripts/browser-tools.sh` and `scripts/browser-check.sh` run them locally; the test server
  also seeds an analysis and writes the list of pages. The license check covers their tools.
  The test server answers with the Content Security Policy and Referrer-Policy of work-web's
  nginx, read from its template, wherever work-bff sets none of its own; a test fails when the
  two differ.
- **Content Security Policy and design checks in the browser job**: `scripts/browser/csp-check.mjs`
  opens the audited pages and the specimen page under the policy as served, light and dark, and
  fails on every violation (`securitypolicyviolation` events and console errors that name the
  policy), reported in `csp.json`. `pk-conform --design` checks the same pages against the kit's
  design rules at 1440 × 900 and 390 × 844 and writes `pk-design.json`; every finding fails the
  job (`PK_DESIGN_GATE=0` reports only, for a local look at work in progress).
  CI uploads both reports with the others.
- **Controls, fields, messages and cards on the kit**: buttons, symbol buttons, fields, check
  boxes, inline messages, badges and cards inside the pages are written in the kit's markup
  (`pk-btn`, `pk-field`, `pk-alert`, `pk-badge`, `pk-card`) by one set of components
  (`frame/controls.tsx`), and work-web's own rules for them are gone. Each field's label is tied
  to its control, its hint and error are linked with `aria-describedby`, and a required field
  says "(Pflicht)" / "(required)" in its label. Switches are the kit's check boxes, still
  announced as switches; actions below a form stand left, the primary action first; the
  symbol of a message follows its tone. The widget *Dienste* shows the kit's module tiles, whose
  link names are the title alone. Controls stand at least 0.5rem apart, spacing follows the
  4 px scale, and on a phone the title and subtitle of a tile, and a label and its field, no
  longer stand 2 px apart.
- **Menus, dialogs, toasts, states, tables and lists on the kit**: the rest of the front end is
  written in the kit's markup with its fixed texts (`pk-menu`, `pk-dialog`, `pk-toast`,
  `pk-empty`, `pk-loading`, `pk-skeleton`, `pk-error`, `pk-state-page`, `pk-table`, `pk-pager`,
  `pk-list`), and work-web's own rules for them are gone. Every page has its title in the
  frame's heading, at most one primary action and the rest under "Weitere Aktionen"; renaming
  and deleting an analysis are pages of their own like those of a conversation, and its export
  sits in "Weitere Aktionen" (in the person's language where the address names none). The
  filter of an analysis and the tools of the composer open in the kit's menu; questions before
  deleting, resetting or leaving unsaved changes are the kit's dialogs instead of the browser's,
  and the focus returns to where it was. Confirmations of the person's own changes, a pinned
  analysis, a sent mail and saved defaults of the tools appear as the kit's toasts. Loading
  shows after 0.3 s and says so after 10 s when it takes longer; empty lists name what appears
  there with at most one action ("Notiz schreiben" for an empty note); error messages carry the
  request's reference with a copy button; the administration shows "Kein Zugang" to people
  without the role, and switched-off mail the kit's state of a module that is not set up. The
  list of all conversations can be sorted, is paged from 50 rows on and has row actions, like
  the list of analyses; the rows of an analysis are paged from 50 rows on, the message list
  pages in the kit's words, and the chart kind is a radio group. Dates, times and numbers follow
  the kit's fixed formats in the installation's time zone, which a test checks in every source.
  The specimen page shows the workplace's list, badges, date and number, toasts, inline messages
  and states as well.

- **Writing tools under the platform's rules**: a writing tool of an MCP server, run after the
  person confirmed it, leaves one audit row as the calling side (`role: caller`, the server's
  entry in the platform catalogue or `work`, the tool's name as operation, the server as object,
  the result and the request's correlation id; no arguments, no token times). It is refused while
  the platform is halted, with a `denied` row and `PK-HALT-001` on the tool line and no call to
  the server, and every model call of a step, also after a tool, is checked against the halt.
  Servers of the installation get the correlation id in `_meta` of `tools/call` as well.
- **Token exchange from the kit**: the identity mode `exchange` takes its tokens from
  papaia-kit's token exchange, exactly one audience per token with the scope `aud-<audience>`,
  cached per person and audience no longer than the token lives and dropped when a session of the
  person ends (sign-out, back-channel logout). A session token the identity provider no longer
  accepts answers `PK-IDENTITY-001`.
- **MCP servers from the platform catalogue as the kit defines it**: the server directory reads
  `platform/services.json` with papaia-kit's catalogue reader (the reader of the frame), so an
  invalid file keeps the last valid version and new entries appear within a minute. Every entry
  of `kind: mcp` is reached by token exchange with its `audience` at its `address`; title and
  description come from the entry, its operations are the proposal for the tool review (tools
  are still approved one by one) and their highest data class the proposed maximum class. An
  entry whose `azp` does not list the workplace's client, whose `identity` lacks `person` or
  whose module is stopped is shown to administrators with that reason and offered to nobody,
  without a token exchange (`WORK-MCP-003`, or `WORK-MCP-101` for a stopped module). An approval
  binds to the entry's hash without its run state and without `azp`: a changed entry goes back to
  review, a stopped and started module or a changed client pairing does not. A tool the entry does not declare is never offered. The origin of
  a catalogue server is now `platform:<provider>/<id>@<version>`. `forward` and the other modes
  stay for servers an administrator adds; for catalogue servers the administration refuses
  another mode or audience.
- **Releases**: the version tag builds both images for linux/amd64 and linux/arm64 with an SBOM
  and provenance, after a scan of each; the key holder signs the index digests with the
  release key of the papaia platform, and the signatures live in
  `ghcr.io/fidonis/papaia-signatures` ([docs/release.md](docs/release.md)).

### Removed

- Editing the title of a conversation or an analysis in place (now the pages to rename them),
  the browser's confirmation questions (now the kit's dialogs) and work-web's own modal window.
- The reading of the earlier draft of the catalogue format (`url`, `auth`, `token_exchange`,
  `consumable`, `reason`, `suggested_tools`, `addon`, `max_class`): a catalogue in that form is
  refused by the kit's reader and its servers stay as they were.

- The field "Scope für den Tausch" of a server in mode `exchange`: the scope is always
  `aud-<audience>`.
- work-web's own top bar, sidebar and person menu, the language and appearance controls of the
  settings page (now the frame's), `theme-init.js` and the `localStorage` keys `work.theme`,
  `work.locale`, `work.nav.collapsed` and `work.size.nav`; the JSON variant of
  `POST /auth/logout` (signing out is the frame's form).
- The font packages `@fontsource-variable/ibm-plex-sans`, `/manrope` and `/jetbrains-mono`:
  the fonts come from the kit (IBM Plex Sans, Manrope, IBM Plex Mono under `/_kit/<version>/`).

### Fixed

- **MCP directory**: reconciling no longer fails while a server removed from the catalogue is
  kept for its 30 days (stored times without a zone were compared with the current time).
- **Images**: work-web runs on nginx 1.31.7 (`nginxinc/nginx-unprivileged`, Alpine 3.24, slim)
  instead of 1.29.3 and takes busybox, ssl_client, OpenSSL, musl and zlib in their fixed
  versions from the Alpine repositories (CVE-2026-140044, CVE-2026-107494, CVE-2026-124709,
  CVE-2026-107891, CVE-2026-85091); work-bff runs on the current digest of
  `python:3.12-slim-bookworm` and takes PAM, zstd and zlib from bookworm-security
  (CVE-2025-6020, CVE-2026-124851, CVE-2026-85091).
- **Image scan**: `scripts/image-scan.sh` scans both images for fixable HIGH and CRITICAL
  vulnerabilities and for secrets, with one exception bound to the test vectors of the vendored
  papaia-kit (`security/trivy-secret.yaml`).
