"""Request and response bodies."""

from __future__ import annotations

import ipaddress
import re
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
)

from work_bff import paging, projects, search
from work_bff.analysis.views import ViewResult, ViewSpec
from work_bff.api.mcp_schemas import SelectionItem
from work_bff.api.preset_schemas import ConversationPresetOut
from work_bff.dashboard import Widget
from work_bff.mail.model import Capabilities, Folder
from work_bff.preferences import PersonalSettings
from work_bff.ratings import Rating


class MailInfo(BaseModel):
    # The mail module is on (WORK_MAIL_CREDENTIALS_KEY is set).
    enabled: bool
    # outlook.com can be connected (an app registration is configured).
    outlook: bool
    # Servers without TLS may be entered.
    plaintext: bool


class McpInfo(BaseModel):
    # Provider sign-in and personal keys are possible (WORK_MCP_CREDENTIALS_KEY is set).
    credentials: bool
    max_tools: int
    warn_tools: int


class MePages(BaseModel):
    """papaia Me's pages that replace the workplace's own `/settings` and `/profile`."""

    settings: str
    profile: str


class FilesInfo(BaseModel):
    """What the composer needs to know about files."""

    max_bytes: int
    per_message: int
    # The extraction service of the core is configured; without it only text files are read.
    extraction: bool
    # A sent file can be kept among the person's own documents (`files/keep.py`).
    keep: bool = False


class VoiceInfo(BaseModel):
    """Which speech functions the core's model gateway offers, and how long a recording may be."""

    dictation: bool
    read_aloud: bool
    max_seconds: int


class MemoryInfo(BaseModel):
    """The memory of the platform, which people keep in papaia Me."""

    # The page of papaia Me; null where the catalogue does not name papaia Me.
    url: str | None


class Me(BaseModel):
    sub: str
    name: str
    email: str
    roles: list[str]
    csrf_token: str
    partner_name: str
    settings: PersonalSettings
    # papaia Me, for settings across the suite; null when not configured.
    me_url: str | None
    # With papaia Me in the platform catalogue: its pages for `/settings` and `/profile`.
    me_pages: MePages | None = None
    mail: MailInfo
    # The person may approve MCP servers (*Verwaltung > Werkzeuge*).
    admin: bool = False
    # The page *Verwaltung > Telemetrie* is there for the person: an administrator, or who releases
    # debug of all conversations, in an installation with a receiver of traces.
    telemetry: bool = False
    # There can be debug: the pages ask for its notices (`GET /api/v1/debug`).
    debug: bool = False
    mcp: McpInfo | None = None
    files: FilesInfo
    voice: VoiceInfo
    # The organisation's retention period in days: conversations without activity for longer
    # are deleted (`work_bff.retention`). 0: none.
    retention_days: int = 0
    # null: the installation has no memory.
    memory: MemoryInfo | None = None


class Profile(BaseModel):
    """The person as the identity provider knows them, for the profile page."""

    # oidc: from the identity provider; dev: the fixed person of the dev sign-in.
    source: Literal["oidc", "dev"]
    # True: read from the userinfo endpoint for this request. False: the copy kept with the
    # session (from the sign-in or the last refresh), because the identity provider did not
    # answer.
    fresh: bool
    sub: str
    name: str
    username: str | None = None
    given_name: str | None = None
    family_name: str | None = None
    email: str | None = None
    email_verified: bool | None = None
    locale: str | None = None
    zoneinfo: str | None = None
    phone_number: str | None = None
    phone_number_verified: bool | None = None
    groups: list[str] = Field(default_factory=list)
    # Realm and client roles without the identity provider's technical ones.
    roles: list[str] = Field(default_factory=list)
    # The role that opens the workplace (WORK_USER_ROLE).
    work_role: str
    issuer: str | None = None
    # The person's account page at the identity provider; null when there is none.
    account_url: str | None = None
    # When the person signed in at the identity provider (auth_time).
    signed_in_at: datetime | None = None
    # When the profile was last changed at the identity provider (updated_at).
    updated_at: datetime | None = None
    session_started_at: datetime
    session_expires_at: datetime


class DashboardOut(BaseModel):
    widgets: list[Widget]
    # False: the default start page; the person has not changed it.
    customized: bool


class WidgetLink(BaseModel):
    """An address of a target of the platform catalogue."""

    href: str
    new_tab: bool


class CatalogWidgetOut(BaseModel):
    """A catalogue widget the person has."""

    entry: str
    widget_id: str
    title: dict[str, str]
    content_type: Literal["count", "list"]
    # Seconds the answer holds; the page asks again after them.
    refresh: int
    # Where the widget's title leads.
    link: WidgetLink | None


class CatalogWidgetList(BaseModel):
    items: list[CatalogWidgetOut]


class CatalogWidgetItem(BaseModel):
    # Foreign content: plain text.
    title: str
    time: datetime | None
    link: WidgetLink | None


class CatalogWidgetData(BaseModel):
    # error: the module did not answer in time or not in the widget's shape.
    state: Literal["ok", "error"]
    count: int | None
    items: list[CatalogWidgetItem]


class ModelList(BaseModel):
    models: list[str]
    default: str | None
    # Alias to the name of the model behind it, where that is known: what persons read.
    names: dict[str, str] = Field(default_factory=dict)
    # Models that cannot use tools: the tools menu is off for them.
    no_tools: list[str] = Field(default_factory=list)
    # The class of each model's route where the platform catalogue names it (alias to class);
    # the model picker offers a model only for content at or below it.
    route_classes: dict[str, str] = Field(default_factory=dict)
    # The classes of the installation (WORK_TEXT_DATA_CLASS, WORK_MAIL_DATA_CLASS): a new
    # conversation starts at `text_class`, the mail assistant asks with the higher of both.
    text_class: str = "internal"
    mail_class: str = "professional_secret"
    # The class of a conversation with a file (WORK_FILE_DATA_CLASS).
    file_class: str = "professional_secret"
    # Models that see pictures; the others get the text read from a picture.
    vision: list[str] = Field(default_factory=list)


class Source(BaseModel):
    """A page the web search returned."""

    title: str
    url: str


class DocumentSource(BaseModel):
    """A document the knowledge search returned, with the places of its hits."""

    kind: Literal["document"]
    # What an answer cites it by, `#source-…`; the same document has the same one.
    ref: str
    # The file name, else the title of the document. Plain text.
    title: str
    url: str | None = None
    # None for the person's own documents (`personal`).
    collection: str | None = None
    personal: bool = False
    # First and last page of each range, from 1, both inclusive.
    pages: list[tuple[int, int]] = Field(default_factory=list)
    # `chunk_index` of the hits, from 0.
    chunks: list[int] = Field(default_factory=list)


class MessageToolOut(BaseModel):
    """A tool call of an answer; a write waiting for the person carries its `action_id`."""

    id: str
    server_id: str | None
    server: str
    tool: str
    title: str
    access: str
    external: bool
    data_class: str
    # running | done | failed | stopped | pending | confirmed | declined | expired
    status: str
    # Code and class of the kit's error envelope when the call failed.
    error: str | None = None
    error_class: str | None = None
    arguments: dict[str, Any] = Field(default_factory=dict)
    action_id: str | None = None
    # A web search: title and address of what it returned; a knowledge search: the documents.
    # Null for every other call.
    sources: list[DocumentSource | Source] | None = None
    # The answer of a calculation tool of the workplace, with the input as it was understood.
    calculation: dict[str, Any] | None = None
    # A call in the sandbox: output, produced files and differences (`mcp.sandbox.display`).
    sandbox: dict[str, Any] | None = None


class FileSearchOut(BaseModel):
    """How far a file can be searched.

    state: pending (searched by words; the vectors for the search by meaning are being made,
    `done` of `total` passages) | ready (by words and meaning) | words (by words only).
    """

    state: str
    done: int = 0
    total: int = 0


class FileOut(BaseModel):
    """A file of a conversation; its content is read at `.../files/{id}`."""

    id: str
    name: str
    media_type: str
    size: int
    pages: int | None = None
    # Characters of the text read from it; 0: none.
    chars: int
    # The text does not hold all of the file.
    truncated: bool = False
    # None: no text to search.
    search: FileSearchOut | None = None


class FileNote(BaseModel):
    """A file the model call of an answer got only in part or not at all.

    state: part (the first `sent` of `total` characters) | cut (the extraction did not read all
    of it) | none (left out) | empty (no text) | picture_text | picture_none (the picture itself
    was not sent) | search (too long to go whole; the model can search it, `meaning` saying how:
    ready | pending | words).
    """

    id: str
    name: str
    state: str
    sent: int | None = None
    total: int | None = None
    # picture_*: no_vision (the model sees no pictures) | limit (too large or too many).
    # part, none: no_tools (the model cannot search the file).
    # search: cut (the extraction did not read all of the file, so its end is not found).
    reason: str | None = None
    meaning: str | None = None


class ToolPick(BaseModel):
    """A tool server chosen for the question of an answer, or (with a `reason`) one that was not
    offered."""

    server_id: str
    title: str
    # The person has to sign in at its provider first.
    sign_in: bool = False
    # And is asked to with this answer: once in a conversation.
    ask: bool = False
    # Set: no pick but a note, why a server was not offered (the knowledge map is bound):
    # class_too_high | no_access | unverified | not_in_map | not_offered | class_unchecked |
    # map_refused | map_unreachable | more.
    reason: str | None = None
    # With the reason `more`: how many further servers were not offered and are not listed.
    count: int | None = None

    @model_serializer(mode="wrap")
    def _without_empty_reason(self, handler: SerializerFunctionWrapHandler):  # type: ignore[no-untyped-def]
        # A pick looks as it always did: `reason` appears only on a note. No return annotation
        # on purpose: with one, the OpenAPI description of the response loses the fields.
        data: dict[str, Any] = handler(self)
        for name in ("reason", "count"):
            if data.get(name) is None:
                data.pop(name, None)
        return data


class MessageOut(BaseModel):
    id: str
    role: Literal["user", "assistant"]
    content: str
    reasoning: str | None = None
    status: str
    # Code and class of the kit's error envelope when the answer failed.
    error: str | None = None
    error_class: str | None = None
    model: str | None = None
    created_at: datetime
    tools: list[MessageToolOut] = Field(default_factory=list)
    # The files of a message of the person.
    files: list[FileOut] = Field(default_factory=list)
    # Of an answer: what the model got only in part.
    file_notes: list[FileNote] = Field(default_factory=list)
    # Of an answer: the tool servers chosen for its question.
    tool_picks: list[ToolPick] = Field(default_factory=list)
    # Of an answer: the person can rate it now, and how they did (`work_bff.ratings`).
    rateable: bool = False
    rating: Literal["up", "down"] | None = None


class MessageRating(BaseModel):
    """The person's rating of an answer; `withdrawn` takes it back."""

    model_config = ConfigDict(extra="forbid")

    rating: Rating


class FrameAction(BaseModel):
    label: str
    # May hold `{name}` of a path parameter of the page.
    href: str
    post: bool = False
    destructive: bool = False


class FramePage(BaseModel):
    # Pattern of the route table: `{name}` stands for one path segment.
    path: str
    title: str
    # Href of the page's navigation row; null: the page has none and marks no row.
    nav: str | None
    # The path parameter that is the conversation shown, the current row of the panel.
    panel_param: str | None
    primary_action: FrameAction | None
    more_actions: list[FrameAction]
    # A dialog of the kit's pattern 5: the focus stays on its safe button.
    dialog: bool


class FrameState(BaseModel):
    title: str
    text: str
    todo: str


class FramePanel(BaseModel):
    # The actions of a row of the module panel.
    rename: str
    delete: str


class FrameOut(BaseModel):
    lang: Literal["de", "en"]
    # The kit's symbols, for header actions the front end renders.
    sprite: str
    # The name of the menu "Weitere Aktionen" in the page header.
    more_label: str
    # The kit's state "Nicht gefunden oder nicht erlaubt".
    not_found: FrameState
    # The label of a conversation without a title, as the panel shows it.
    untitled: str
    # The zone of the panel's day groups (the person's in prefs, else WORK_TIME_ZONE), the
    # same as work-bff's rows.
    time_zone: str
    panel: FramePanel
    # The platform catalogue's user interface entries (`{"services": [{id, state, ui}]}`) for
    # the return parameter `from`; null without a catalogue.
    catalog: dict[str, Any] | None = None
    pages: list[FramePage]


class ConversationSummary(BaseModel):
    id: str
    title: str
    model: str | None
    created_at: datetime
    updated_at: datetime
    # From when the retention period deletes it unless there is activity; null: never.
    delete_after: datetime | None = None


class ProjectRef(BaseModel):
    """The project a conversation belongs to."""

    id: str
    name: str


def _project_name(value: str) -> str:
    name = projects.clean_project_name(value)
    if not name:
        raise ValueError("a project needs a name")
    return name


class ProjectWrite(BaseModel):
    name: Annotated[str, Field(max_length=200), AfterValidator(_project_name)]
    instructions: str = Field(default="", max_length=projects.INSTRUCTIONS_MAX)


class ProjectSummary(BaseModel):
    id: str
    name: str
    # Its chats and files.
    chats: int
    files: int
    updated_at: datetime


class ProjectList(BaseModel):
    items: list[ProjectSummary]
    # The most projects one person has.
    limit: int


class ProjectChat(BaseModel):
    id: str
    title: str
    updated_at: datetime


class Project(BaseModel):
    """A project with its files and chats; the text of a file is read by no one here."""

    id: str
    name: str
    instructions: str
    created_at: datetime
    updated_at: datetime
    files: list[FileOut]
    chats: list[ProjectChat]
    # The most files one project holds.
    files_limit: int


class ConversationDetail(ConversationSummary):
    messages: list[MessageOut]
    # The data class of the conversation's next model request; it never drops.
    data_class: str
    # The preset the conversation was started with; null without one.
    preset: ConversationPresetOut | None = None
    # The memory of the platform counts here, where the installation has one.
    memory: bool = True
    # The project the conversation belongs to; null without one.
    project: ProjectRef | None = None


class ConversationList(BaseModel):
    items: list[ConversationSummary]
    # Pass it as `page_token` for the next page; null: this was the last one.
    next_page_token: str | None = None


class ConversationSearch(BaseModel):
    """A search over the own conversations. The terms travel in the body, never in the address,
    which proxies log."""

    query: str = Field(max_length=search.QUERY_MAX_CHARS)
    limit: int = Field(default=20, ge=1, le=50)
    page_token: str | None = Field(default=None, max_length=paging.TOKEN_MAX)


class SnippetPart(BaseModel):
    text: str
    # One of the matching places.
    match: bool


class SearchHit(ConversationSummary):
    # The message that holds the snippet; null: only the title matches.
    message_id: str | None
    role: Literal["user", "assistant"] | None
    # Plain text of the message, never markup.
    snippet: list[SnippetPart]


class SearchResults(BaseModel):
    items: list[SearchHit]
    next_page_token: str | None = None


class ConversationCreate(BaseModel):
    title: str = Field(default="", max_length=200)
    model: str | None = Field(default=None, max_length=200)
    # The servers chosen before the conversation existed (the start page); null: the defaults.
    servers: list[SelectionItem] | None = Field(default=None, max_length=100)
    # The preset to start with (its id): it gives the instructions, and the model and servers
    # that `model` and `servers` do not name.
    preset: str | None = Field(default=None, max_length=120)
    # Whether tool servers are chosen for each question; null: the person's default, and off
    # where `servers` are named. Off with a preset.
    auto_tools: bool | None = None
    # false: without the memory of the platform.
    memory: bool = True
    # The project (its id) the new conversation belongs to.
    project: str | None = Field(default=None, max_length=36)


class ConversationPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    model: str | None = Field(default=None, max_length=200)
    memory: bool | None = None


class MailView(BaseModel):
    """What the person has open in the *Post* area while asking (opaque ids of the mail API)."""

    model_config = ConfigDict(extra="forbid")

    folder_id: str | None = Field(default=None, max_length=2800)
    # The folder's name as the person sees it ("Posteingang"); a label for the model only.
    folder_name: str = Field(default="", max_length=200)
    message_id: str | None = Field(default=None, max_length=2800)


class MessageCreate(BaseModel):
    content: str = Field(min_length=1)
    model: str | None = Field(default=None, max_length=200)
    locale: str = Field(default="de", max_length=10)
    # Only for the conversation beside a mailbox.
    mail: MailView | None = None


class MessageSend(MessageCreate):
    # Uploaded files of the conversation the message carries, in their order.
    files: list[str] = Field(default_factory=list, max_length=20)


class MessageEdit(MessageCreate):
    """An own message with new text; it is sent again and every later message is removed."""

    # The newest message the person saw; another one means the conversation changed since.
    last_message_id: str = Field(min_length=1, max_length=36)


class Regenerate(BaseModel):
    model: str | None = Field(default=None, max_length=200)
    locale: str = Field(default="de", max_length=10)
    mail: MailView | None = None


class DeletedCount(BaseModel):
    deleted: int


# --- Analyses -------------------------------------------------------------------------------


class ColumnInfo(BaseModel):
    name: str
    type: Literal["number", "date", "text"]
    # "percent": fractions shown as percentages (0.25 = 25 %).
    format: Literal["percent"] | None = None
    count: int
    empty: int
    distinct: int
    integer: bool = False
    sum: float | None = None
    mean: float | None = None
    min: float | str | None = None
    max: float | str | None = None
    # All distinct values (as keys for filters) when there are at most 200.
    categories: list[str] | None = None
    top: list[tuple[str, int]] | None = None


class AnalysisSummary(BaseModel):
    id: str
    title: str
    conversation_id: str
    source_kind: str
    source_name: str
    source_size: int
    row_count: int
    column_count: int
    created_at: datetime
    updated_at: datetime


class AnalysisListItem(AnalysisSummary):
    # From when the retention period deletes it unless there is activity; null: never.
    delete_after: datetime | None = None


class AnalysisList(BaseModel):
    items: list[AnalysisListItem]


class AnalysisDetail(AnalysisSummary):
    source_info: dict[str, Any]
    columns: list[ColumnInfo]
    view: ViewSpec
    result: ViewResult


class AnalysisPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    view: ViewSpec | None = None


class RowsPage(BaseModel):
    total: int
    offset: int
    rows: list[list[float | int | str | None]]


class ModelContextOut(BaseModel):
    text: str
    rows_sent: int
    rows_total: int
    chars: int


# --- Mail -----------------------------------------------------------------------------------

_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_HOST = re.compile(rf"^(?=.{{1,253}}$){_LABEL}(?:\.{_LABEL})*$")
_ATOM = r'[^@\s<>()\[\],;:"\\]'
_EMAIL = re.compile(rf"^{_ATOM}{{1,64}}@{_ATOM}{{1,253}}\.{_ATOM}{{2,63}}$")


def mail_address(value: str) -> str:
    value = value.strip()
    if not _EMAIL.fullmatch(value):
        raise ValueError("not a mail address")
    return value


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def _no_line_breaks(value: str) -> str:
    if any(c in value for c in "\r\n\x00"):
        raise ValueError("line breaks are not allowed")
    return value.strip()


class MailServerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str = Field(min_length=1, max_length=253)
    port: int = Field(ge=1, le=65535)
    security: Literal["ssl", "starttls", "none"] = "ssl"
    username: str = Field(default="", max_length=320)
    # Empty when an account is changed: the stored password stays.
    password: str = Field(default="", max_length=1024, repr=False)

    @field_validator("host")
    @classmethod
    def _host(cls, value: str) -> str:
        value = value.strip().rstrip(".").lower()
        if _is_ip(value):
            return value
        try:
            value = value.encode("idna").decode("ascii")
        except UnicodeError as exc:
            raise ValueError("not a host name") from exc
        if not _HOST.fullmatch(value):
            raise ValueError("not a host name")
        return value

    @field_validator("username")
    @classmethod
    def _username(cls, value: str) -> str:
        return _no_line_breaks(value)


class MailAccountIn(BaseModel):
    """An IMAP or POP3 account; outlook.com is connected through its sign-in instead."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["imap", "pop3"]
    label: str = Field(default="", max_length=200)
    address: str = Field(max_length=320)
    sender_name: str = Field(default="", max_length=200)
    incoming: MailServerIn
    # None: the account only reads.
    outgoing: MailServerIn | None = None
    outgoing_same_login: bool = True
    save_sent: bool = True

    @field_validator("address")
    @classmethod
    def _address(cls, value: str) -> str:
        return mail_address(value)

    @field_validator("label", "sender_name")
    @classmethod
    def _plain(cls, value: str) -> str:
        return _no_line_breaks(value)


class MailAccountPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str | None = Field(default=None, max_length=200)
    sender_name: str | None = Field(default=None, max_length=200)

    @field_validator("label", "sender_name")
    @classmethod
    def _plain(cls, value: str | None) -> str | None:
        return None if value is None else _no_line_breaks(value)


class MailServerOut(BaseModel):
    host: str
    port: int
    security: Literal["ssl", "starttls", "none"]
    username: str


class MailAccountOut(BaseModel):
    id: str
    kind: Literal["imap", "pop3", "outlook"]
    label: str
    address: str
    sender_name: str
    capabilities: Capabilities
    incoming: MailServerOut | None
    outgoing: MailServerOut | None
    outgoing_same_login: bool
    save_sent: bool
    created_at: datetime


class MailAccountList(BaseModel):
    items: list[MailAccountOut]


class MailFolderList(BaseModel):
    items: list[Folder]


class MailFlagsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unread: bool


class MailRef(BaseModel):
    folder_id: str = Field(min_length=1, max_length=2048)
    message_id: str = Field(min_length=1, max_length=2048)


class MailSendIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to: list[str] = Field(min_length=1, max_length=100)
    cc: list[str] = Field(default_factory=list, max_length=100)
    bcc: list[str] = Field(default_factory=list, max_length=100)
    subject: str = Field(default="", max_length=998)
    body: str = Field(default="", max_length=500_000)
    # The message this one answers: threads it and marks the original as answered.
    reply_to: MailRef | None = None

    @field_validator("to", "cc", "bcc")
    @classmethod
    def _addresses(cls, values: list[str]) -> list[str]:
        return list(dict.fromkeys(mail_address(v) for v in values))

    @field_validator("subject")
    @classmethod
    def _subject(cls, value: str) -> str:
        return _no_line_breaks(value)


class MailSendOut(BaseModel):
    sent_at: datetime
    recipients: int
    # Recipients the server refused while it accepted the others.
    refused: list[str]


class MailAssistIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task: Literal["summary", "reply"]
    # For a reply: what the answer should say ("zusagen, aber erst ab Montag").
    hint: str = Field(default="", max_length=2000)
    locale: str = Field(default="de", max_length=10)
    model: str | None = Field(default=None, max_length=200)


class MailAssistOut(BaseModel):
    text: str
    model: str


class OAuthStart(BaseModel):
    url: str


class MailConversationOut(BaseModel):
    conversation_id: str
