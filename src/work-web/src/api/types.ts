// Shapes of work-bff's API (see docs/work-bff.md).

export type LocaleChoice = "auto" | "de" | "en";
export type ThemeChoice = "system" | "light" | "dark";

export interface PersonalSettings {
  locale: LocaleChoice;
  theme: ThemeChoice;
  default_model: string | null;
  send_on_enter: boolean;
  show_reasoning: boolean;
  /** New conversations choose tool servers for each question. */
  auto_tools: boolean;
  notes_enabled: boolean;
  about_me: string;
  answer_style: string;
}

export interface MailInfo {
  /** The mail module is switched on by the operator. */
  enabled: boolean;
  /** outlook.com can be connected. */
  outlook: boolean;
  /** Servers without TLS may be entered. */
  plaintext: boolean;
}

/** papaia Me's pages that replace the workplace's `/settings` and `/profile`. */
export interface MePages {
  settings: string;
  profile: string;
}

/** What the composer needs to know about files. */
export interface FilesInfo {
  max_bytes: number;
  per_message: number;
  /** The text extraction is set up; without it only text files are read. */
  extraction: boolean;
  /** A sent file can be kept among the person's own documents. */
  keep?: boolean;
}

/** The speech functions the core's model gateway offers (profile voice). */
export interface VoiceInfo {
  dictation: boolean;
  read_aloud: boolean;
  /** The longest recording; the browser stops it there. */
  max_seconds: number;
}

export interface Me {
  sub: string;
  name: string;
  email: string;
  roles: string[];
  csrf_token: string;
  partner_name: string;
  settings: PersonalSettings;
  me_url: string | null;
  /** With papaia Me in the platform catalogue: its pages for the settings and the profile. */
  me_pages?: MePages | null;
  mail: MailInfo;
  /** The person may approve MCP servers (Verwaltung > Anbindungen freischalten). */
  admin?: boolean;
  /** The page Verwaltung > Telemetrie is there for the person. */
  telemetry?: boolean;
  /** There can be debug: the page asks for its notices. */
  debug?: boolean;
  mcp?: McpInfo | null;
  files?: FilesInfo;
  voice?: VoiceInfo;
  /** The organisation's retention period in days; 0: none. */
  retention_days?: number;
  /** The memory of the platform with its page in papaia Me; null or absent: none installed. */
  memory?: { url: string | null } | null;
}

/** A header action of the kit's frame; `href` may hold `{name}` of a path parameter. */
export interface FrameAction {
  label: string;
  href: string;
  post: boolean;
  destructive: boolean;
}

/** A page of work-bff's route table, in the person's language (GET /api/v1/frame). */
export interface FramePage {
  /** `{name}` stands for one path segment. */
  path: string;
  title: string;
  /** The href of the page's navigation row; null: none. */
  nav: string | null;
  /** The path parameter that is the conversation shown: the current row of the panel. */
  panel_param: string | null;
  primary_action: FrameAction | null;
  more_actions: FrameAction[];
  /** A dialog of the kit's pattern 5: the focus stays on its safe button. */
  dialog: boolean;
}

export interface Frame {
  lang: "de" | "en";
  sprite: string;
  more_label: string;
  /** The kit's state "Nicht gefunden oder nicht erlaubt". */
  not_found: { title: string; text: string; todo: string };
  untitled: string;
  /** The zone of the panel's day groups (WORK_TIME_ZONE), the same as work-bff's rows. */
  time_zone: string;
  /**
   * The platform catalogue's user interface entries (`{services: [{id, state, ui}]}`), read with
   * the kit's readCatalog for the return parameter `from`; null without a catalogue.
   */
  catalog?: unknown;
  /** The actions of a row of the module panel. */
  panel: { rename: string; delete: string };
  pages: FramePage[];
}

export interface McpInfo {
  /** Sign-in at providers and personal keys are possible. */
  credentials: boolean;
  max_tools: number;
  warn_tools: number;
}

/** The person as the identity provider knows them (GET /api/v1/me/profile). */
export interface Profile {
  /** oidc: from the identity provider; dev: the fixed person of the dev sign-in. */
  source: "oidc" | "dev";
  /** False: the identity provider did not answer; the copy from the sign-in is shown. */
  fresh: boolean;
  sub: string;
  name: string;
  username: string | null;
  given_name: string | null;
  family_name: string | null;
  email: string | null;
  email_verified: boolean | null;
  locale: string | null;
  zoneinfo: string | null;
  phone_number: string | null;
  phone_number_verified: boolean | null;
  groups: string[];
  roles: string[];
  /** The role that opens the workplace. */
  work_role: string;
  issuer: string | null;
  account_url: string | null;
  signed_in_at: string | null;
  updated_at: string | null;
  session_started_at: string;
  session_expires_at: string;
}

export interface ModelList {
  models: string[];
  default: string | null;
  /** The name of the model behind an alias, where it is known: what persons read. */
  names?: Record<string, string>;
  /** Models that cannot use tools. */
  no_tools?: string[];
  /** The class of each model's route where the platform catalogue names it (papaia ADR 0031). */
  route_classes?: Record<string, string>;
  /** The data class of what a person types, and of mail (WORK_TEXT_DATA_CLASS, WORK_MAIL_DATA_CLASS). */
  text_class?: string;
  mail_class?: string;
  /** The class of a conversation with a file (WORK_FILE_DATA_CLASS). */
  file_class?: string;
  /** Models that see pictures; the others get the text read from a picture. */
  vision?: string[];
}

export type MessageStatus = "complete" | "streaming" | "stopped" | "failed";

/** A file of a conversation. */
export interface FileInfo {
  id: string;
  name: string;
  media_type: string;
  size: number;
  pages?: number | null;
  chars: number;
  truncated?: boolean;
  /** How far the file can be searched; null for one without text. */
  search?: FileSearch | null;
}

/** pending: by words, the vectors for the search by meaning are being made; ready: by words and
 * meaning; words: by words only. */
export interface FileSearch {
  state: "pending" | "ready" | "words";
  done: number;
  total: number;
}

/** A file the model call of an answer got only in part or not at all. */
export interface FileNote {
  id: string;
  name: string;
  state: "part" | "cut" | "none" | "empty" | "picture_text" | "picture_none" | "search";
  sent?: number | null;
  total?: number | null;
  reason?: "no_vision" | "limit" | "no_tools" | "cut" | null;
  /** Of `search`: how the model can search the file. */
  meaning?: FileSearch["state"] | null;
}

export interface Message {
  id: string;
  role: "user" | "assistant";
  content: string;
  reasoning: string | null;
  status: MessageStatus;
  /** Code and class of the kit's error envelope when the answer failed. */
  error: string | null;
  error_class?: string | null;
  model: string | null;
  created_at: string;
  tools?: ToolLine[];
  /** The files of a message of the person; while it is on its way without an id. */
  files?: Array<Pick<FileInfo, "name"> & Partial<FileInfo>>;
  /** Of an answer: what the model got only in part. */
  file_notes?: FileNote[];
  /** Of an answer: the tool servers chosen for its question. */
  tool_picks?: ToolPick[];
  /** Of an answer: the person can rate it now, and how they did. */
  rateable?: boolean;
  rating?: Thumb | null;
}

/** How a person rated an answer. */
export type Thumb = "up" | "down";

/** A tool server chosen automatically for a question. */
export interface ToolPick {
  server_id: string;
  title: string;
  /** The person has to sign in at its provider first. */
  sign_in: boolean;
  /** And is asked to with this answer: once in a conversation. */
  ask: boolean;
  /** Set: no pick but a note on why the server was not offered (the knowledge map is bound). */
  reason?:
    | "class_too_high"
    | "no_access"
    | "unverified"
    | "not_in_map"
    | "not_offered"
    | "class_unchecked"
    | "map_refused"
    | "map_unreachable"
    | "more";
  /** With the reason "more": how many further servers were not offered and are not listed. */
  count?: number;
}

export type ToolStatus =
  | "running"
  | "done"
  | "failed"
  | "stopped"
  | "pending"
  | "confirmed"
  | "declined"
  | "expired";

/** A tool call of an answer; a write waiting for the person carries its action id. */
export interface ToolLine {
  id: string;
  server_id: string | null;
  server: string;
  tool: string;
  title: string;
  access: "read" | "write";
  external: boolean;
  data_class: string;
  status: ToolStatus;
  /** Code and class of the kit's error envelope when the call failed. */
  error: string | null;
  error_class?: string | null;
  /** Only while the step runs (stream event tool.finished); stored lines have none. */
  correlation_id?: string | null;
  arguments: Record<string, unknown>;
  action_id: string | null;
  /** A web or knowledge search: what it returned; null or absent for every other call. */
  sources?: Source[] | null;
  /** A calculation tool of the workplace: its answer with the input as it was understood. */
  calculation?: Record<string, unknown> | null;
  /** A call in the sandbox: what it printed, produced or found different. */
  sandbox?: SandboxView | null;
}

/** A file a call in the sandbox produced. */
export interface SandboxFile {
  id: string;
  name: string;
  media_type: string;
  size: number;
  /** A raster picture, shown in the conversation. */
  picture: boolean;
}

/** One changed passage of two documents; `words` marks the parts of a changed one. */
export interface SandboxChange {
  type: "added" | "removed" | "changed";
  old_position: number | null;
  new_position: number | null;
  old_text: string;
  new_text: string;
  words: ["equal" | "delete" | "insert", string][];
}

export interface SandboxComparison {
  summary: { added: number; removed: number; changed: number };
  changes: SandboxChange[];
  truncated: boolean;
}

/** What the workplace did not pass to a call or did not keep of it. */
export interface SandboxSkipped {
  code:
    | "file_not_passed_limit"
    | "file_not_passed_class"
    | "result_not_kept_room_full"
    | "result_not_kept_not_fetched"
    | "results_over_count";
  file?: string;
  limit?: number;
}

export interface SandboxView {
  tool: string;
  files: SandboxFile[];
  /** What the sandbox itself says about the call. */
  notes: string[];
  skipped: SandboxSkipped[];
  run?: { status: string; exit_code: number | null; stdout: string; stderr: string; truncated: boolean };
  comparison?: SandboxComparison;
}

/** A page the web search returned. */
export interface WebSource {
  kind?: undefined;
  title: string;
  url: string;
}

/** A document the knowledge search returned, with the places of its hits. */
export interface DocumentSource {
  kind: "document";
  /** What an answer cites it by, `#source-…`; the same document has the same one. */
  ref: string;
  /** The file name, else the title. Text of the document's origin: shown as text only. */
  title: string;
  url: string | null;
  /** Null for the person's own documents (`personal`). */
  collection: string | null;
  personal: boolean;
  /** First and last page of each range, from 1, both inclusive. */
  pages: [number, number][];
  /** Index of each piece of the document that was found, from 0. */
  chunks: number[];
}

export type Source = WebSource | DocumentSource;

export interface ConversationSummary {
  id: string;
  title: string;
  model: string | null;
  created_at: string;
  updated_at: string;
  /** From when the retention period deletes it unless there is activity; null: never. */
  delete_after?: string | null;
}

export interface Conversation extends ConversationSummary {
  messages: Message[];
  /** The data class of the conversation's next model request; it never drops. */
  data_class?: string;
  /** The preset the conversation was started with, as it was then. */
  preset?: ConversationPreset | null;
  /** The memory of the platform counts here; absent (a new conversation): as it was started. */
  memory?: boolean;
  /** The project it belongs to; null or absent without one. */
  project?: ProjectRef | null;
}

export interface ProjectRef {
  id: string;
  name: string;
}

export interface ProjectSummary extends ProjectRef {
  chats: number;
  files: number;
  updated_at: string;
}

export interface ProjectList {
  items: ProjectSummary[];
  /** The most projects one person has. */
  limit: number;
}

export interface ProjectChat {
  id: string;
  title: string;
  updated_at: string;
}

/** A project with the files and chats in it. */
export interface Project extends ProjectRef {
  instructions: string;
  created_at: string;
  updated_at: string;
  files: FileInfo[];
  chats: ProjectChat[];
  files_limit: number;
}

export interface ConversationList {
  items: ConversationSummary[];
  /** Passed as `page_token` for the next page; null or absent: this was the last one. */
  next_page_token?: string | null;
}

/** A conversation that matches a search (POST /api/v1/conversations/search). */
export interface SearchHit extends ConversationSummary {
  /** The message that holds the snippet; null: only the title matches. */
  message_id: string | null;
  role: "user" | "assistant" | null;
  /** Plain text of that message in pieces; `match`: a matching place. */
  snippet: { text: string; match: boolean }[];
}

export interface SearchResults {
  items: SearchHit[];
  next_page_token: string | null;
}

// --- Analyses ------------------------------------------------------------------------------

export type ColumnType = "number" | "date" | "text";
export type Agg = "sum" | "avg" | "count" | "min" | "max";
export type ChartKind = "bar" | "line" | "table";
export type Cell = number | string | null;

export interface ColumnInfo {
  name: string;
  type: ColumnType;
  /** "percent": the cells are fractions shown as percentages (0.25 = 25 %). */
  format?: "percent" | null;
  count: number;
  empty: number;
  distinct: number;
  integer: boolean;
  sum: number | null;
  mean: number | null;
  min: number | string | null;
  max: number | string | null;
  categories: string[] | null;
  top: [string, number][] | null;
}

export interface FilterSpec {
  column: string;
  values: string[];
}

export interface ViewSpec {
  chart: ChartKind;
  x: string | null;
  measure: string | null;
  agg: Agg;
  series: string | null;
  filters: FilterSpec[];
}

export interface Kpi {
  kind: "overall" | "rows" | "series" | "best" | "worst" | "top" | "bottom";
  value: number | null;
  label: string | null;
  change: number | null;
  base: string | null;
}

export interface ViewResult {
  categories: string[];
  series: string[];
  values: (number | null)[][];
  totals: (number | null)[];
  series_totals: (number | null)[];
  overall: number | null;
  rows: number;
  categories_total: number;
  series_total: number;
  kpis: Kpi[];
}

export interface AnalysisSummary {
  id: string;
  title: string;
  conversation_id: string;
  source_kind: string;
  source_name: string;
  source_size: number;
  row_count: number;
  column_count: number;
  created_at: string;
  updated_at: string;
  /** In the list: from when the retention period deletes it; null: never. */
  delete_after?: string | null;
}

export interface AnalysisList {
  items: AnalysisSummary[];
}

export interface Analysis extends AnalysisSummary {
  source_info: Record<string, string | number>;
  columns: ColumnInfo[];
  view: ViewSpec;
  result: ViewResult;
}

export interface RowsPage {
  total: number;
  offset: number;
  rows: Cell[][];
}

export interface ModelContext {
  text: string;
  rows_sent: number;
  rows_total: number;
  chars: number;
}

// --- Mail ----------------------------------------------------------------------------------

export type MailKind = "imap" | "pop3" | "outlook";
export type MailSecurity = "ssl" | "starttls" | "none";
export type FolderRole = "inbox" | "drafts" | "sent" | "archive" | "junk" | "trash";

export interface MailServer {
  host: string;
  port: number;
  security: MailSecurity;
  username: string;
}

export interface MailCapabilities {
  folders: boolean;
  search: boolean;
  server_flags: boolean;
  send: boolean;
}

export interface MailAccount {
  id: string;
  kind: MailKind;
  label: string;
  address: string;
  sender_name: string;
  capabilities: MailCapabilities;
  incoming: MailServer | null;
  outgoing: MailServer | null;
  outgoing_same_login: boolean;
  save_sent: boolean;
  created_at: string;
}

export interface MailAccountList {
  items: MailAccount[];
}

export interface MailServerInput extends MailServer {
  /** Empty when an account is changed: the stored password stays. */
  password: string;
}

export interface MailAccountInput {
  kind: "imap" | "pop3";
  label: string;
  address: string;
  sender_name: string;
  incoming: MailServerInput;
  outgoing: MailServerInput | null;
  outgoing_same_login: boolean;
  save_sent: boolean;
}

export interface MailFolder {
  id: string;
  name: string;
  role: FolderRole | null;
  depth: number;
  selectable: boolean;
  unread: number | null;
  total: number | null;
}

export interface MailFolderList {
  items: MailFolder[];
}

export interface MailAddress {
  name: string;
  email: string;
}

export interface MailSummary {
  id: string;
  subject: string;
  sender: MailAddress | null;
  to: MailAddress[];
  date: string | null;
  unread: boolean;
  flagged: boolean;
  answered: boolean;
  has_attachments: boolean;
  size: number | null;
  preview: string;
}

export interface MailAttachment {
  id: string;
  name: string;
  content_type: string;
  size: number | null;
  inline: boolean;
}

export interface MailMessage extends MailSummary {
  cc: MailAddress[];
  reply_to: MailAddress[];
  body: string;
  body_source: "text" | "html" | "none";
  truncated: boolean;
  too_large: boolean;
  attachments: MailAttachment[];
}

export interface MailPage {
  items: MailSummary[];
  total: number | null;
  page: number;
  page_size: number;
  has_more: boolean;
}

export interface MailSendInput {
  to: string[];
  cc: string[];
  bcc: string[];
  subject: string;
  body: string;
  reply_to: { folder_id: string; message_id: string } | null;
}

export interface MailSendResult {
  sent_at: string;
  recipients: number;
  refused: string[];
}

export interface MailAssistResult {
  text: string;
  model: string;
}

// --- Start page ------------------------------------------------------------------------------

export type WidgetType = "services" | "recent" | "analyses" | "analysis" | "mail" | "note" | "catalog";

interface WidgetBase {
  id: string;
  /** Place on the grid, in cells from the top left. */
  x: number;
  y: number;
  w: number;
  h: number;
  /** Empty: the kind's own title. */
  title: string;
}

export type Widget =
  | (WidgetBase & { type: "services" })
  | (WidgetBase & { type: "recent"; limit: number })
  | (WidgetBase & { type: "analyses"; limit: number })
  | (WidgetBase & { type: "analysis"; analysis_id: string | null })
  | (WidgetBase & {
      type: "mail";
      /** null: the first account and its inbox. */
      account_id: string | null;
      folder_id: string | null;
      unread_only: boolean;
      limit: number;
    })
  | (WidgetBase & { type: "note"; text: string })
  /** A widget an entry of the platform catalogue declares; only its name is kept. */
  | (WidgetBase & { type: "catalog"; entry: string; widget_id: string });

export type WidgetOf<K extends WidgetType> = Extract<Widget, { type: K }>;

export interface Dashboard {
  widgets: Widget[];
  /** False: the default start page. */
  customized: boolean;
}

/** An address of a target of the platform catalogue, built by work-bff. */
export interface WidgetLink {
  href: string;
  new_tab: boolean;
}

/** A catalogue widget the person has. */
export interface CatalogWidgetInfo {
  entry: string;
  widget_id: string;
  title: { de: string; en: string };
  content_type: "count" | "list";
  /** Seconds the data holds. */
  refresh: number;
  link: WidgetLink | null;
}

export interface CatalogWidgetList {
  items: CatalogWidgetInfo[];
}

/** The data of a catalogue widget; its texts are the module's, to be shown as plain text. */
export interface CatalogWidgetData {
  state: "ok" | "error";
  count: number | null;
  items: { title: string; time: string | null; link: WidgetLink | null }[];
}

// --- MCP servers (concept W2) -------------------------------------------------------------

export type McpMode = "forward" | "exchange" | "oauth" | "key" | "none";
export type McpServerState =
  | "connected"
  | "sign_in"
  | "unreachable"
  | "error"
  | "unavailable"
  | "request"
  | "requested";

export interface McpToolBrief {
  name: string;
  title: string;
  access: "read" | "write";
  /** The highest data class a call may carry; a writing tool may take less than its server. */
  max_class?: string;
}

export interface McpServer {
  id: string;
  title: string;
  description: string;
  external: boolean;
  mode: McpMode;
  max_class: string;
  state: McpServerState;
  detail: string;
  default_on: boolean;
  /** The person's own default; null: as the administrator set it. */
  personal_default: boolean | null;
  /** The web search of the core. */
  web_search?: boolean;
  /** The installation keeps it off in new conversations. */
  new_off?: boolean;
  /** May be chosen automatically for a question. */
  auto_pick?: boolean;
  key_scope: "admin" | "personal" | null;
  tools: McpToolBrief[];
}

export interface McpServerList {
  items: McpServer[];
  max_tools: number;
  warn_tools: number;
}

export interface SelectionItem {
  server_id: string;
  /** Tools switched on; null: every approved tool of the server. */
  tools: string[] | null;
}

export interface Selection {
  items: SelectionItem[];
  /** Servers are chosen for each question as well. */
  auto?: boolean;
}

export interface McpConnection {
  server_id: string;
  title: string;
  kind: "oauth" | "key";
  account: string;
  scopes: string;
  connected_at: string;
  last_used_at: string | null;
}

export interface AdminTool {
  name: string;
  title: string;
  description: string;
  input_schema: Record<string, unknown>;
  output_schema: Record<string, unknown> | null;
  annotations: Record<string, unknown>;
  access: "read" | "write";
  enabled: boolean;
  // undeclared: the server's catalogue entry does not declare the tool; it is never offered.
  state: "offered" | "new" | "changed" | "off" | "gone" | "undeclared";
  seen_at: string;
}

// The platform catalogue entry a server follows; blocked: why it cannot be used now.
export interface AdminCatalogue {
  entry: string;
  provider: string;
  version: string;
  content_hash: string;
  blocked: "not_approved" | "no_person" | "stopped" | null;
}

export interface AdminOAuth {
  issuer: string;
  resource: string;
  registration: "preregistered" | "cimd" | "dcr" | null;
  client_id: string | null;
  cimd_supported: boolean;
  dcr_supported: boolean;
  iss_supported: boolean;
  scopes_supported: string[];
}

export interface AdminServer {
  /** False: never chosen automatically for a question. */
  auto_pick?: boolean;
  id: string;
  slug: string;
  origin: string;
  title: string;
  description: string;
  url: string;
  internal: boolean;
  internal_host: boolean;
  mode: McpMode;
  mode_hint: McpMode;
  audience: string | null;
  max_class: string;
  state: "new" | "approved" | "paused" | "review" | "removed";
  health: "unknown" | "reachable" | "unreachable" | "auth_error";
  health_detail: string;
  checked_at: string | null;
  default_on: boolean;
  /** Kept off in new conversations by the installation, whatever `default_on` says. */
  new_off?: boolean;
  /** The web search: no higher class can be set than the catalogue declares for it. */
  class_limit?: string | null;
  access: "all" | "roles" | "request";
  roles: string[];
  instructions_mode: "use" | "ignore" | "replace";
  instructions_text: string;
  seen_instructions: string;
  instructions_changed: boolean;
  identity_headers: boolean;
  key_header: string;
  key_scheme: "bearer" | "plain";
  key_scope: "admin" | "personal";
  admin_key_set: boolean;
  scopes: string[];
  discovered: boolean;
  oauth: AdminOAuth | null;
  catalogue: AdminCatalogue | null;
  connected: number;
  approved_by: string | null;
  approved_at: string | null;
  tools: AdminTool[];
  /** The workplace's client, which an operator pairs with the server's audience. */
  work_client: string;
  /** Only in the answer of an approval that could not list the tools: why. */
  discovery_error?: string | null;
}

export interface AdminServerList {
  items: AdminServer[];
  allow_external: boolean;
  credentials: boolean;
  requests_open: number;
}

export interface AccessRequest {
  id: string;
  server_id: string;
  server_title: string;
  sub: string;
  name: string;
  reason: string;
  state: string;
  created_at: string;
}

/** A text of a preset per language; at least one of the two is set. */
export type Localized = Partial<Record<"de" | "en", string>>;

export interface PresetSummary {
  id: string;
  title: Localized;
  description: Localized;
  /** The person's own, not one of the organisation. */
  own: boolean;
}

export interface PresetList {
  items: PresetSummary[];
  /** False: own presets are switched off for the installation. */
  own_enabled: boolean;
  /** How many the person holds, also while they are switched off. */
  own_count: number;
}

/** What a conversation started with a preset gets, and what is left out of it. */
export interface PresetDetail extends PresetSummary {
  examples: Partial<Record<"de" | "en", string[]>>;
  /** False: an administrator sees it to test it, the person's choice does not hold it. */
  offered: boolean;
  tools: string[];
  left_out: string[];
  left_out_other: number;
  model: string | null;
  model_left_out: string | null;
}

export interface ConversationPreset {
  id: string;
  title: Localized;
  version: string;
  left_out: string[];
  left_out_other: number;
  model_left_out: string | null;
  own: boolean;
  /** Own presets are switched off: the conversation goes on without its instructions. */
  off: boolean;
}

export interface PresetContent {
  title: Localized;
  description: Localized;
  instructions: Localized;
  /** References of tool servers, as `PresetOptions.tools` names them. */
  tools: string[];
  model: string | null;
  examples: Partial<Record<"de" | "en", string[]>>;
}

export interface AdminPresetSummary {
  id: string;
  title: Localized;
  source_type: "manual" | "addon" | "operator";
  source_name: string;
  state: "new" | "enabled" | "disabled";
  removed: boolean;
  changed: boolean;
  update_available: boolean;
  roles: string[];
}

export interface AdminPreset extends AdminPresetSummary {
  content: PresetContent;
  version: string;
  source_version: string | null;
  base_version: string | null;
  /** The content of the source's new version; null without one. */
  offer: PresetContent | null;
  /** The content shown and that of the new version: a decision names what it was made on. */
  revision: string;
  offer_revision: string | null;
}

export interface PresetOptions {
  tools: { ref: string; title: string; state: string }[];
  models: string[];
}

export interface AdminPresetList {
  items: AdminPresetSummary[];
  /** Presets persons keep for themselves: their number and nothing else. */
  own_count: number;
  own_enabled: boolean;
}

/** A preset as its person writes it: one text per field, in the language they work in. */
export interface OwnPresetText {
  language: "de" | "en";
  title: string;
  description: string;
  instructions: string;
  tools: string[];
  model: string | null;
  examples: string[];
}

export interface OwnPreset extends Omit<OwnPresetText, "tools"> {
  id: string;
  /** `title` is null for a server the person may not use at the moment. */
  tools: { ref: string; title: string | null }[];
  model_available: boolean;
  revision: string;
}

export interface OwnPresetList {
  enabled: boolean;
  /** The most presets one person can keep. */
  limit: number;
  items: { id: string; title: string; description: string }[];
}

/** What the person may put into a preset. */
export interface OwnPresetOptions {
  tools: { ref: string; title: string }[];
  models: string[];
}

/** What a new preset starts from; nothing is stored until it is saved. */
export interface OwnPresetDraft {
  content: OwnPresetText;
  left_out: string[];
  left_out_other: number;
  model_left_out: string | null;
  whole_servers: boolean;
}

/** What the installation records for the telemetry add-on. */
export interface Telemetry {
  mode: "off" | "quality";
  /** Off since then, because a backup was restored. */
  restored_at?: string;
  /** Off and not to be switched on yet: what follows that restore has failed and is tried again. */
  held?: boolean;
  /** The file that cannot be used, while nothing is sent for that reason. */
  resting?: "ca_file" | "secret_file";
  /** Ratings of answers are not passed on: the file with their secret cannot be used. */
  ratings_resting?: boolean;
  /** Traces still to be deleted at the receiver, and that it is not asked: no usable secret. */
  deletions_open?: number;
  deletions_resting?: boolean;
  /** People may take a conversation out of debug of all. */
  exclusion?: boolean;
  /** There is debug of all conversations, or would be if the second person had a role of their own. */
  central_debug?: "on" | "no_role";
}

/** Debug that is on. A page that shows it names `id` with each message it sends. */
export interface DebugNotice {
  id: string;
  expires_at: string;
  /** The same end for a browser whose clock is wrong. */
  seconds_left: number;
}

/** Which texts a release of debug shows in this installation; the others are redacted. */
export interface Readable {
  written: boolean;
  personal: boolean;
  files: boolean;
  projects_with_files: boolean;
  tables: boolean;
  mail: boolean;
}

/** What every page tells the signed-in person about debug. */
export interface DebugNotices {
  /** Debug of all conversations of the workplace. */
  central: (DebugNotice & { max_class: "internal" | "personal"; readable: Readable; can_exclude: boolean }) | null;
  /** Debug of all of the person's own conversations. */
  own: DebugNotice | null;
  /** What debug of one's own shows, also before it is switched on. */
  own_readable: Readable;
  /** People may take a conversation out, also after debug of all has ended. */
  can_exclude: boolean;
  /** A request for debug of all conversations waits for this person. */
  waiting: boolean;
}

/** Debug of one's own conversations: of one, or of all. */
export interface OwnDebug {
  /** False while the installation records nothing. */
  available: boolean;
  active: boolean;
  /** The conversation was taken out of debug of all. */
  excluded?: boolean;
  /** And was recorded since, which taking it out again deletes. */
  recorded_since?: boolean;
  notice: string | null;
  expires_at: string | null;
  seconds_left: number | null;
  /** Of one conversation: what the person passes on; still there after the end. */
  number: string | null;
  ended: "expired" | "off" | null;
}

/** Debug of all conversations: the newest request and what the signed-in person may do. */
export interface CentralDebug {
  /** False while nothing is recorded. */
  available: boolean;
  /** A second person has to release it. */
  four_eyes: boolean;
  may_request: boolean;
  may_approve: boolean;
  readable: Readable;
  latest: {
    id: string;
    state: "open" | "active" | "declined" | "ended";
    reason: string | null;
    requested_by: string | null;
    requested_at: string;
    approved_by: string | null;
    approved_at: string | null;
    self_approved: boolean;
    expires_at: string | null;
    ended_at: string | null;
    ended: "declined" | "lapsed" | "hand" | "expired" | "four_eyes" | "unreadable" | "mode" | null;
  } | null;
}
