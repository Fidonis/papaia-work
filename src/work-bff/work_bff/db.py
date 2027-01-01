"""Database tables of work-db and the async engine.

PostgreSQL in production, SQLite for development and tests. The schema is brought up to date
at start-up by the versioned migrations in `work_bff.migrations`: a change of a model here needs
a migration there (`tests/work-bff/test_migrations.py` compares both).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Connection,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Select,
    String,
    Text,
    event,
    false,
    select,
    true,
)
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.sql.elements import ColumnElement

if TYPE_CHECKING:
    from work_bff.migrations import Migration


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_id() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    type_annotation_map = {datetime: DateTime(timezone=True)}  # noqa: RUF012


class Conversation(Base):
    __tablename__ = "conversations"
    # The pages of the conversation list and of the search (`work_bff.paging`).
    __table_args__ = (Index("ix_conversations_owner_updated", "owner", "updated_at", "id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    owner: Mapped[str] = mapped_column(String(255), index=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    model: Mapped[str | None] = mapped_column(String(200), default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    # Tool servers are chosen for each question as well (`mcp/choice.py`; migration 0006).
    tools_auto: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # The person has made their own selection here: the choice no longer adds the web search.
    # Conversations from before the column count as such.
    tools_own: Mapped[bool] = mapped_column(Boolean, default=False, server_default=true())
    # The person holds the memory of the platform out of it (`engine/memory.py`).
    without_memory: Mapped[bool] = mapped_column(server_default=false())
    # Taken out of debug of all conversations (`work_bff.trace_deletions`; migration 0017).
    debug_excluded: Mapped[bool] = mapped_column(server_default=false())

    messages: Mapped[list[Message]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="Message.position",
        passive_deletes=True,
    )


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(16))  # user | assistant
    content: Mapped[str] = mapped_column(Text, default="")
    reasoning: Mapped[str | None] = mapped_column(Text, default=None)
    # complete | streaming | stopped | failed
    status: Mapped[str] = mapped_column(String(16), default="complete")
    error: Mapped[str | None] = mapped_column(String(64), default=None)
    model: Mapped[str | None] = mapped_column(String(200), default=None)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, default=None)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    # When the person last edited the message (migration 0001); None: never edited.
    edited_at: Mapped[datetime | None] = mapped_column(default=None)
    # Of an answer: the files of the conversation the model got only in part or not at all
    # (`engine/attachments.py`; migration 0004). None: it got every file as it is.
    file_notes: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSON(none_as_null=True), default=None
    )

    # Of an answer: the tool servers chosen for its question (`mcp/choice.py`; migration 0006).
    tool_picks: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSON(none_as_null=True), default=None
    )

    # Of an answer: its trace, the span of the answer in it and when that began
    # (`work_bff.tracing`; migration 0011), and the period of the trace mode it was started in
    # (migration 0012). The step after a decision on a write has the trace of the paused one.
    # None: no trace.
    trace_id: Mapped[str | None] = mapped_column(String(32), default=None)
    trace_span_id: Mapped[str | None] = mapped_column(String(16), default=None)
    trace_started_ns: Mapped[int | None] = mapped_column(BigInteger, default=None)
    trace_period: Mapped[int | None] = mapped_column(Integer, default=None)
    # The debug release the answer began under (`work_bff.trace_debug`; migration 0013).
    # Also of a message of the person: the release it was written or edited under.
    trace_debug_id: Mapped[str | None] = mapped_column(String(36), default=None)
    # Of an answer: how the person rated it, for their own view (`work_bff.ratings`; migration
    # 0015). None: not rated, or taken back.
    rating: Mapped[str | None] = mapped_column(String(8), default=None)  # up | down
    # The data class of the text (`work_bff.trace_content`; migration 0016): of a message of the
    # person the class of what people type then, of an answer the highest class of everything its
    # model calls saw. None: not known, as for an answer the memory of the platform went along with.
    data_class: Mapped[str | None] = mapped_column(String(32), default=None)

    conversation: Mapped[Conversation] = relationship(back_populates="messages")


# The word index covers the first 100,000 characters of a message (one of the person is at most
# that long), and no more than 150,000 bytes of them: a tsvector holds 1 MB, and one that would
# pass it refuses the message and stops the search migration. A hyphenated word counts as itself
# and as its parts, in two languages: four times its bytes at most, and half as much again where
# lower case is the longer form of a letter. Beyond 150,000 bytes, as in most scripts but the
# Latin one, the first 150,000 / 4 characters are covered.
SEARCH_TEXT_CHARS = 100_000
SEARCH_TEXT_BYTES = 150_000
_WORD_TEXT = (
    f"left(content, CASE WHEN octet_length(left(content, {SEARCH_TEXT_CHARS})) > "
    f"{SEARCH_TEXT_BYTES} THEN {SEARCH_TEXT_BYTES // 4} ELSE {SEARCH_TEXT_CHARS} END)"
)
# What the conversation search needs on PostgreSQL (`work_bff.search`), kept outside the model:
# the ORM never reads or writes it, and SQLite has none of it. The search migration creates the
# same; here it brings `create_all` to the same schema.
_SEARCH_SCHEMA = (
    "CREATE EXTENSION IF NOT EXISTS pg_trgm",
    "ALTER TABLE messages ADD COLUMN search_vector tsvector GENERATED ALWAYS AS "
    f"(strip(to_tsvector('german'::regconfig, {_WORD_TEXT})) || "
    f"strip(to_tsvector('english'::regconfig, {_WORD_TEXT}))) STORED",
    "CREATE INDEX ix_messages_search_vector ON messages USING gin (search_vector)",
    "CREATE INDEX ix_messages_content_trgm ON messages USING gin (content gin_trgm_ops)",
)


@event.listens_for(Message.__table__, "after_create")
def _create_search_schema(_table: Any, connection: Connection, **_kw: Any) -> None:
    if connection.dialect.name == "postgresql":
        for statement in _SEARCH_SCHEMA:
            connection.exec_driver_sql(statement)


class MessageFile(Base):
    """A file the person brought to a conversation, with the text read from it (migration 0004).

    It belongs to the conversation and, once sent, to the message that carries it: deleting
    either removes it. `message_id` None: uploaded but not sent (yet); such a row is swept after
    a day (`work_bff.files.store`). `text` is foreign content.
    """

    __tablename__ = "message_files"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    message_id: Mapped[str | None] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), index=True, default=None
    )
    # Order on the message.
    position: Mapped[int] = mapped_column(Integer, default=0)
    name: Mapped[str] = mapped_column(String(255))
    # Detected from the content, never taken from the name.
    media_type: Mapped[str] = mapped_column(String(128))
    size: Mapped[int] = mapped_column(Integer)
    pages: Mapped[int | None] = mapped_column(Integer, default=None)
    # The text does not hold all of the file: the extraction cut it.
    truncated: Mapped[bool] = mapped_column(Boolean, default=False)
    text_chars: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    # Loaded only where they are sent to the model or exported.
    text: Mapped[str] = mapped_column(Text, default="", deferred=True)
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    # Where each page of a PDF starts in `text` and, last, where the last one ends, in
    # characters (migration 0007); None: the pages are not known.
    page_offsets: Mapped[list[int] | None] = mapped_column(JSON(none_as_null=True), default=None)
    # The search by meaning (`work_bff.files.index`): None: the vectors are still to be made |
    # ready: every passage has one | words: none can be made, the file is searched by words.
    search_state: Mapped[str | None] = mapped_column(String(16), default=None)
    # Passages with a vector, of `search_total`.
    search_done: Mapped[int | None] = mapped_column(Integer, default=None)
    search_total: Mapped[int | None] = mapped_column(Integer, default=None)
    # The cutting and the embedding model the vectors belong to.
    search_model: Mapped[str | None] = mapped_column(String(200), default=None)


class FileVectors(Base):
    """The vectors of consecutive passages of a file (`work_bff.files.search`; migration 0007):
    `count` of them from passage `first`, as float32. Derived from the file's text, so it goes
    with its file, and nothing of it is exported."""

    __tablename__ = "file_vectors"

    file_id: Mapped[str] = mapped_column(
        ForeignKey("message_files.id", ondelete="CASCADE"), primary_key=True
    )
    first: Mapped[int] = mapped_column(Integer, primary_key=True)
    count: Mapped[int] = mapped_column(Integer)
    data: Mapped[bytes] = mapped_column(LargeBinary)


class ConversationClass(Base):
    """The highest data class the model requests of a conversation carried
    (`x-papaia-data-class`, `engine/classes.py`). It is raised and never lowered, so the class
    of a conversation does not drop between steps. A table of its own: until 0.5.0 the schema was
    created without migrations, which added missing tables but never missing columns."""

    __tablename__ = "conversation_classes"

    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True
    )
    data_class: Mapped[str] = mapped_column(String(32))
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)


class Analysis(Base):
    """A dataset the person brought, the view on it and the conversation beside it.

    The conversation belongs to the analysis: deleting the conversation deletes the analysis,
    and the conversation list leaves such conversations out.
    """

    __tablename__ = "analyses"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    owner: Mapped[str] = mapped_column(String(255), index=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), unique=True
    )
    # upload: a file of the person; later also datasets read as the person (concept §10.2).
    source_kind: Mapped[str] = mapped_column(String(32), default="upload")
    source_name: Mapped[str] = mapped_column(String(255), default="")
    source_size: Mapped[int] = mapped_column(Integer, default=0)
    source_info: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    columns: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    # Loaded only where the rows are needed.
    rows: Mapped[list[list[Any]]] = mapped_column(JSON, default=list, deferred=True)
    view: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)


class Preference(Base):
    """Personal settings of one person, validated by `work_bff.api.settings.PersonalSettings`."""

    __tablename__ = "preferences"

    sub: Mapped[str] = mapped_column(String(255), primary_key=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)


class DashboardLayout(Base):
    """The start page of one person, validated by `work_bff.dashboard.Dashboard`.

    No row: the person keeps the default start page.
    """

    __tablename__ = "dashboards"

    sub: Mapped[str] = mapped_column(String(255), primary_key=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)


class MailAccount(Base):
    """A mailbox of the person: IMAP, POP3 (both sending through SMTP) or outlook.com.

    Configured in the workplace for now; accounts move to papaia Me and the connection
    registry later (concept D11). `settings` holds the servers and options, never a secret.
    """

    __tablename__ = "mail_accounts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    owner: Mapped[str] = mapped_column(String(255), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # imap | pop3 | outlook
    label: Mapped[str] = mapped_column(String(200), default="")
    address: Mapped[str] = mapped_column(String(320))
    sender_name: Mapped[str] = mapped_column(String(200), default="")
    settings: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    # SecretBox-encrypted JSON: passwords, or the tokens of Microsoft's identity platform.
    secrets: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)


class MailConversation(Base):
    """The conversation beside one mail account in the *Post* area.

    Like an analysis conversation it is left out of the conversation list. Each question sends
    the open folder and mail along; work-engine adds them to the instructions.
    """

    __tablename__ = "mail_conversations"

    account_id: Mapped[str] = mapped_column(
        ForeignKey("mail_accounts.id", ondelete="CASCADE"), primary_key=True
    )
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), unique=True
    )
    owner: Mapped[str] = mapped_column(String(255), index=True)


class MailSeen(Base):
    """Read marks of POP3 messages: POP3 keeps none, so work-bff keeps them per account."""

    __tablename__ = "mail_seen"

    account_id: Mapped[str] = mapped_column(
        ForeignKey("mail_accounts.id", ondelete="CASCADE"), primary_key=True
    )
    uid: Mapped[str] = mapped_column(String(255), primary_key=True)
    seen_at: Mapped[datetime] = mapped_column(default=utcnow)


# --- MCP servers (concept W2) ----------------------------------------------------------------
# All of them are new tables: until 0.5.0 the schema was created without migrations, so existing
# tables were not changed (create_all added missing tables, never missing columns).


class McpServer(Base):
    """An MCP server in the directory, with its approval (W2 §7, §8).

    `state`: new | approved | paused | review | removed. `mode`: forward | exchange | oauth |
    key | none. `config` holds the settings of the mode (OAuth endpoints and scopes, the key's
    header), never a secret; `secrets` holds the administrator's key or a client secret,
    encrypted with WORK_MCP_CREDENTIALS_KEY.
    """

    __tablename__ = "mcp_servers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    # Short name, the prefix of the tool names the model sees.
    slug: Mapped[str] = mapped_column(String(40), unique=True)
    # platform:<addon>/<id>@<version> | manual
    origin: Mapped[str] = mapped_column(String(200))
    # The entry in its source that this row follows; None for servers added by hand.
    source_key: Mapped[str | None] = mapped_column(String(200), index=True, default=None)
    title: Mapped[str] = mapped_column(String(200), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    url: Mapped[str] = mapped_column(String(500))
    # Servers of the installation (from the directory, or added on an internal host).
    internal: Mapped[bool] = mapped_column(Boolean, default=True)
    mode: Mapped[str] = mapped_column(String(16), default="forward")
    # What the source proposed, kept to tell a change of the source from the approval.
    mode_hint: Mapped[str] = mapped_column(String(16), default="forward")
    audience: Mapped[str | None] = mapped_column(String(200), default=None)
    max_class: Mapped[str] = mapped_column(String(32), default="internal")
    state: Mapped[str] = mapped_column(String(16), default="new", index=True)
    # unknown | reachable | unreachable | auth_error
    health: Mapped[str] = mapped_column(String(16), default="unknown")
    health_detail: Mapped[str] = mapped_column(String(200), default="")
    checked_at: Mapped[datetime | None] = mapped_column(default=None)
    default_on: Mapped[bool] = mapped_column(Boolean, default=False)
    # False: an administrator keeps the server out of the automatic choice (migration 0006).
    auto_pick: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    # all | roles | request
    access: Mapped[str] = mapped_column(String(16), default="all")
    roles: Mapped[list[str]] = mapped_column(JSON, default=list)
    # use | ignore | replace
    instructions_mode: Mapped[str] = mapped_column(String(16), default="use")
    instructions_text: Mapped[str] = mapped_column(Text, default="")
    # Hash of the server's own instructions at the approval; a change sends it to review.
    instructions_hash: Mapped[str | None] = mapped_column(String(64), default=None)
    config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    secrets: Mapped[str | None] = mapped_column(Text, default=None)
    approved_by: Mapped[str | None] = mapped_column(String(255), default=None)
    approved_at: Mapped[datetime | None] = mapped_column(default=None)
    removed_at: Mapped[datetime | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)


class McpTool(Base):
    """A tool of a server: what was seen last and what an administrator approved (W2 §8.3).

    The model gets the approved description and schema, never text fetched later. A tool is
    offered only while it is enabled and the fingerprint seen matches the approved one.
    """

    __tablename__ = "mcp_tools"

    server_id: Mapped[str] = mapped_column(
        ForeignKey("mcp_servers.id", ondelete="CASCADE"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(128), primary_key=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    input_schema: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    output_schema: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=None)
    annotations: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    # read | write, as confirmed by the administrator.
    access: Mapped[str] = mapped_column(String(8), default="read")
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    fingerprint: Mapped[str | None] = mapped_column(String(64), default=None)
    approved_by: Mapped[str | None] = mapped_column(String(255), default=None)
    approved_at: Mapped[datetime | None] = mapped_column(default=None)
    # The definition as the server sent it last, shown for review.
    seen: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    seen_fingerprint: Mapped[str] = mapped_column(String(64), default="")
    seen_at: Mapped[datetime] = mapped_column(default=utcnow)


class McpAccessGrant(Base):
    """A person allowed to use an "auf Anfrage" server."""

    __tablename__ = "mcp_access_grants"

    server_id: Mapped[str] = mapped_column(
        ForeignKey("mcp_servers.id", ondelete="CASCADE"), primary_key=True
    )
    sub: Mapped[str] = mapped_column(String(255), primary_key=True)
    granted_by: Mapped[str] = mapped_column(String(255))
    granted_at: Mapped[datetime] = mapped_column(default=utcnow)


class McpAccessRequest(Base):
    __tablename__ = "mcp_access_requests"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    server_id: Mapped[str] = mapped_column(
        ForeignKey("mcp_servers.id", ondelete="CASCADE"), index=True
    )
    sub: Mapped[str] = mapped_column(String(255), index=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    reason: Mapped[str] = mapped_column(Text, default="")
    # open | granted | declined
    state: Mapped[str] = mapped_column(String(16), default="open")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    decided_by: Mapped[str | None] = mapped_column(String(255), default=None)
    decided_at: Mapped[datetime | None] = mapped_column(default=None)


class McpCredential(Base):
    """A person's provider token or personal key for one server (W2 §11.4)."""

    __tablename__ = "mcp_credentials"

    sub: Mapped[str] = mapped_column(String(255), primary_key=True)
    server_id: Mapped[str] = mapped_column(
        ForeignKey("mcp_servers.id", ondelete="CASCADE"), primary_key=True
    )
    # oauth | key
    kind: Mapped[str] = mapped_column(String(8))
    # SecretBox-encrypted JSON: tokens and expiry, or the key.
    secrets: Mapped[str] = mapped_column(Text)
    account: Mapped[str] = mapped_column(String(255), default="")
    scopes: Mapped[str] = mapped_column(String(1000), default="")
    connected_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(default=None)


class McpOAuthClient(Base):
    """papaia-work's registration at one authorization server, keyed by issuer (W2 §11.2)."""

    __tablename__ = "mcp_oauth_clients"

    issuer: Mapped[str] = mapped_column(String(500), primary_key=True)
    # preregistered | cimd | dcr
    kind: Mapped[str] = mapped_column(String(16))
    client_id: Mapped[str] = mapped_column(String(500))
    # SecretBox-encrypted JSON with the client secret, if there is one.
    secrets: Mapped[str | None] = mapped_column(Text, default=None)
    auth_method: Mapped[str] = mapped_column(String(32), default="none")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class ConversationServer(Base):
    """A server switched on in a conversation (W2 §10)."""

    __tablename__ = "conversation_servers"

    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True
    )
    server_id: Mapped[str] = mapped_column(
        ForeignKey("mcp_servers.id", ondelete="CASCADE"), primary_key=True
    )
    # Names of the tools switched on, None: every approved tool of the server.
    tools: Mapped[list[str] | None] = mapped_column(JSON, default=None)


class McpPersonDefault(Base):
    """A person's own default for new conversations: on or off, per server."""

    __tablename__ = "mcp_person_defaults"

    sub: Mapped[str] = mapped_column(String(255), primary_key=True)
    server_id: Mapped[str] = mapped_column(
        ForeignKey("mcp_servers.id", ondelete="CASCADE"), primary_key=True
    )
    on: Mapped[bool] = mapped_column(Boolean)
    # False: saved before migration 0006, when a value may only have repeated the
    # administrator's default (`McpService.defaults` says which of those count).
    explicit: Mapped[bool] = mapped_column(Boolean, default=True, server_default=false())


class MessageTool(Base):
    """One tool call of an answer, shown as a line in the conversation and as a
    confirmation card while a write waits for the person.

    `status`: done | failed | stopped | pending | confirmed | declined. `error` holds the code
    of the kit's error envelope (rows written before it: the internal code, translated when
    read). Arguments are kept for the person's own view. `result` is the text of the tool as the
    model received it, and `call_name` the name the model called (both migration 0002): later
    steps of the conversation send them again (`engine/history.py`). Both are empty for a call
    that returned no text of the tool.
    """

    __tablename__ = "message_tools"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    message_id: Mapped[str] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer)
    server_id: Mapped[str | None] = mapped_column(String(36), default=None)
    server_title: Mapped[str] = mapped_column(String(200), default="")
    tool: Mapped[str] = mapped_column(String(128))
    tool_title: Mapped[str] = mapped_column(String(200), default="")
    access: Mapped[str] = mapped_column(String(8), default="read")
    external: Mapped[bool] = mapped_column(Boolean, default=False)
    data_class: Mapped[str] = mapped_column(String(32), default="internal")
    status: Mapped[str] = mapped_column(String(16))
    error: Mapped[str | None] = mapped_column(String(64), default=None)
    arguments: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    call_name: Mapped[str | None] = mapped_column(String(64), default=None)
    # Foreign content; loaded only where it is sent to the model or exported.
    result: Mapped[str | None] = mapped_column(Text, default=None, deferred=True)


class MessageToolFile(Base):
    """A file a tool call produced (code that ran, a document that was made; migration 0010),
    kept for the person to download. It belongs to the tool line, so it goes with the answer and
    its conversation. `data` is foreign content.
    """

    __tablename__ = "message_tool_files"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    message_tool_id: Mapped[str] = mapped_column(
        ForeignKey("message_tools.id", ondelete="CASCADE"), index=True
    )
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer, default=0)
    name: Mapped[str] = mapped_column(String(255))
    # A raster picture by its content, else what the tool named.
    media_type: Mapped[str] = mapped_column(String(128))
    size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    data_class: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)


class PendingAction(Base):
    """A write tool call waiting for the person's confirmation (W1 §7.4).

    `context` holds the messages of the step up to the call, so the step can go on after the
    decision exactly where it stopped.
    """

    __tablename__ = "pending_actions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    owner: Mapped[str] = mapped_column(String(255), index=True)
    message_tool_id: Mapped[str] = mapped_column(
        ForeignKey("message_tools.id", ondelete="CASCADE"), unique=True
    )
    server_id: Mapped[str] = mapped_column(String(36))
    tool: Mapped[str] = mapped_column(String(128))
    call_id: Mapped[str] = mapped_column(String(128))
    arguments: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    model: Mapped[str] = mapped_column(String(200))
    context: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class WebSession(Base):
    """A signed-in browser. The cookie holds a random value; only its hash is stored."""

    # Was "sessions" before the identity provider's session id and the refresh time were added.
    # Without migrations then, the new name gave existing databases a fresh table: everybody
    # signed in once more, and the old table is left unused.
    __tablename__ = "web_sessions"

    id_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    sub: Mapped[str] = mapped_column(String(255), index=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    email: Mapped[str] = mapped_column(String(255), default="")
    roles: Mapped[list[str]] = mapped_column(JSON, default=list)
    csrf_token: Mapped[str] = mapped_column(String(64))
    # Fernet-encrypted JSON with the tokens of the identity provider and the person's profile
    # claims; never sent to the browser.
    tokens: Mapped[str | None] = mapped_column(Text, default=None)
    # The identity provider's session id: back-channel logout names it.
    sid: Mapped[str | None] = mapped_column(String(255), index=True, default=None)
    # When the access token runs out and the session is checked with the identity provider
    # again; None for sessions without a refresh token (dev sign-in).
    refresh_at: Mapped[datetime | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(default=utcnow)
    expires_at: Mapped[datetime] = mapped_column()


# --- papaia Me (personal-area contract, version 2) ------------------------------------------


class MeRequest(Base):
    """A write of papaia Me by its `Idempotency-Key`, kept 24 hours per person, method and path.

    `done` False: the first request still runs. `response` holds the first answer for a repeat,
    without the values of content fields (`work_bff.me.idempotency`).
    """

    __tablename__ = "me_requests"

    sub: Mapped[str] = mapped_column(String(255), primary_key=True)
    method: Mapped[str] = mapped_column(String(8), primary_key=True)
    path: Mapped[str] = mapped_column(String(255), primary_key=True)
    key: Mapped[str] = mapped_column(String(36), primary_key=True)
    body_hash: Mapped[str] = mapped_column(String(64))
    done: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[int | None] = mapped_column(Integer, default=None)
    response: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)


class MeReceipt(Base):
    """The receipt of a deletion through papaia Me: the person's proof, never the content."""

    __tablename__ = "me_receipts"

    receipt_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    sub: Mapped[str] = mapped_column(String(255), index=True)
    operation_id: Mapped[str] = mapped_column(String(64))
    # delete (one item of a collection) | erase (a data category)
    kind: Mapped[str] = mapped_column(String(16))
    # The group and item, or the category.
    target: Mapped[str] = mapped_column(String(128))
    deleted: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class ErasureState(Base):
    """How far work-db has applied the erasure journal (`work_bff.erasure`).

    `applied_seq` is the `seq` of the last journal entry whose deletion is in this database: it
    is written in the transaction of the deletion, so a restored database names exactly the
    entries it still has to apply.
    """

    __tablename__ = "erasure_state"

    module: Mapped[str] = mapped_column(String(40), primary_key=True)
    applied_seq: Mapped[int] = mapped_column(BigInteger, default=0)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)


# --- presets (concept §7.6, migration 0005) ---------------------------------------------------


class Preset(Base):
    """Instructions, tools and a model under one name.

    `id` is the declared id of an imported preset (`work_bff.presets`), a UUID for one created
    here. The content is in `preset_versions`; this row holds what the administrator decided
    (`state`, `roles`), which an update of the source never changes. `current_version_id` is
    offered; `source_version_id` is what the source provides now, and `base_version_id` the
    version of it the current one was taken from or kept against (both None for one created
    here). A preset its source no longer provides keeps its row and is marked `removed_at`, so
    that it comes back as it was.
    """

    __tablename__ = "presets"

    id: Mapped[str] = mapped_column(String(120), primary_key=True)
    # None: a preset of the organisation. A subject: one private to that person.
    owner: Mapped[str | None] = mapped_column(String(255), index=True, default=None)
    source_type: Mapped[str] = mapped_column(String(16))  # manual | addon | operator
    source_name: Mapped[str] = mapped_column(String(120), default="")
    state: Mapped[str] = mapped_column(String(16), default="new")  # new | enabled | disabled
    # Roles the preset is offered to; empty: everybody who may use the workplace.
    roles: Mapped[list[str]] = mapped_column(JSON, default=list)
    current_version_id: Mapped[str] = mapped_column(String(36))
    source_version_id: Mapped[str | None] = mapped_column(String(36), default=None)
    base_version_id: Mapped[str | None] = mapped_column(String(36), default=None)
    removed_at: Mapped[datetime | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)


class PresetVersion(Base):
    """One content of a preset, never changed: conversations keep the one they started with."""

    __tablename__ = "preset_versions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    preset_id: Mapped[str] = mapped_column(ForeignKey("presets.id", ondelete="CASCADE"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    # The source's own version, or the number for one written here.
    label: Mapped[str] = mapped_column(String(40))
    # `work_bff.presets.model.PresetContent`.
    content: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class ConversationPreset(Base):
    """The preset a conversation was started with, in the version of that moment."""

    __tablename__ = "conversation_presets"

    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True
    )
    preset_id: Mapped[str] = mapped_column(String(120))
    version_id: Mapped[str] = mapped_column(
        ForeignKey("preset_versions.id", ondelete="CASCADE"), index=True
    )
    # What the conversation started without: titles of tool servers the person knows of, the
    # number of the others, and the model that is not offered to them.
    left_out: Mapped[list[str]] = mapped_column(JSON, default=list)
    left_out_other: Mapped[int] = mapped_column(Integer, default=0)
    model_left_out: Mapped[str | None] = mapped_column(String(200), default=None)


# --- projects (Fidonis/papaia#912, migration 0009) ---------------------------------------------


class Project(Base):
    """Chats of one topic, with instructions and files that apply to every one of them
    (`work_bff.projects`). It belongs to one person alone."""

    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    owner: Mapped[str] = mapped_column(String(255), index=True)
    name: Mapped[str] = mapped_column(String(200))
    instructions: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)


class ProjectFile(Base):
    """A file of a project with the text read from it; `text` is foreign content. A table of its
    own: a `MessageFile` belongs to one conversation, this one to every chat of its project."""

    __tablename__ = "project_files"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(255))
    # Detected from the content, never taken from the name.
    media_type: Mapped[str] = mapped_column(String(128))
    size: Mapped[int] = mapped_column(Integer)
    pages: Mapped[int | None] = mapped_column(Integer, default=None)
    truncated: Mapped[bool] = mapped_column(Boolean, default=False)
    text_chars: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    text: Mapped[str] = mapped_column(Text, default="", deferred=True)
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    page_offsets: Mapped[list[int] | None] = mapped_column(JSON(none_as_null=True), default=None)


class ConversationProject(Base):
    """The project a chat belongs to: one at most. Deleting the project keeps the chat."""

    __tablename__ = "conversation_projects"

    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True
    )
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )


class TraceSetting(Base):
    """What the installation records for the telemetry add-on (`work_bff.trace_mode`): one row, none
    while nobody has changed the mode. A temporary release beside the mode is no state of this row.
    """

    __tablename__ = "trace_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    mode: Mapped[str] = mapped_column(String(16))  # off | quality | off_restored
    # Counts the changes of the mode: an answer goes on with its trace only in the period in
    # which it began.
    period: Mapped[int] = mapped_column(Integer)
    changed_at: Mapped[datetime] = mapped_column(default=utcnow)
    # People may take a conversation out of debug of all (migration 0017).
    exclusion: Mapped[bool] = mapped_column(server_default=true(), default=True)


class ConversationTrace(Base):
    """A trace of a conversation, until the receiver has deleted it (`work_bff.trace_deletions`).
    It stands from the start of the answer on, also for answers that were removed. The database
    itself empties `conversation_id` when the conversation goes, whoever deletes it: from then on
    the trace is to be deleted at the receiver."""

    __tablename__ = "conversation_traces"

    trace_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    conversation_id: Mapped[str | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="SET NULL"), index=True, default=None
    )
    # The answer began without any debug, so its trace never holds content: a release that begins
    # later does not count for it. It outlives the answer, with its rating, as long as the
    # conversation stands. False also where nobody knows.
    measures_only: Mapped[bool] = mapped_column(Boolean, default=False)
    # Which of the two deletions of the contract is next, how often it was pending, and the second
    # since 1970 from which on it is sent.
    step: Mapped[int] = mapped_column(Integer, default=1)
    tries: Mapped[int] = mapped_column(Integer, default=0)
    due_at: Mapped[int] = mapped_column(BigInteger, default=0)


class TraceDebugOwn(Base):
    """Debug a person switched on for own conversations (`work_bff.trace_debug`): for one, or with a
    row without a conversation for all, which then has a row for each conversation that came up.
    Rows stay for a while after their end, so that the person can still pass the number on."""

    __tablename__ = "trace_debug_own"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    owner: Mapped[str] = mapped_column(String(255), index=True)
    conversation_id: Mapped[str | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True, default=None
    )
    # Of a conversation that came up under "all": the row of that.
    all_id: Mapped[str | None] = mapped_column(
        ForeignKey("trace_debug_own.id", ondelete="CASCADE"), index=True, default=None
    )
    # Drawn at random for each conversation and each time it is switched on; None for "all", and
    # for a conversation taken out of it before it had one.
    number: Mapped[str | None] = mapped_column(String(8), unique=True, default=None)
    # The period of the trace mode it belongs to: a change of the mode ends it.
    period: Mapped[int] = mapped_column(Integer)
    started_at: Mapped[datetime] = mapped_column(default=utcnow)
    # Seconds since 1970. Set once, never moved; the spans do not say it.
    expires_at: Mapped[int] = mapped_column(BigInteger)
    # When it ended, by hand or by itself; None while it stands.
    ended_at: Mapped[datetime | None] = mapped_column(default=None)


class TraceDebugCentral(Base):
    """A request for debug of all conversations of the workplace, its release and its end
    (`work_bff.trace_central`). At most one has no end; the others are the record."""

    __tablename__ = "trace_debug_central"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    # Forgotten some time after the end, and with the data of the person who wrote it.
    reason: Mapped[str | None] = mapped_column(Text, default=None)
    # Persons are None once their data was erased.
    requested_by: Mapped[str | None] = mapped_column(String(255), default=None)
    requested_by_name: Mapped[str | None] = mapped_column(String(255), default=None)
    requested_at: Mapped[datetime] = mapped_column(default=utcnow)
    approved_by: Mapped[str | None] = mapped_column(String(255), default=None)
    approved_by_name: Mapped[str | None] = mapped_column(String(255), default=None)
    approved_at: Mapped[datetime | None] = mapped_column(default=None)
    # Released by the person who asked for it, while `approvals.four_eyes` was off.
    self_approved: Mapped[bool] = mapped_column(Boolean, default=False)
    # The period of the trace mode it belongs to, and from the release on its end in seconds since
    # 1970. Set once, never moved.
    period: Mapped[int | None] = mapped_column(Integer, default=None)
    expires_at: Mapped[int | None] = mapped_column(BigInteger, default=None)
    # The highest class it shows, from the release on (migration 0016); None: `internal`.
    max_class: Mapped[str | None] = mapped_column(String(32), default=None)
    ended_at: Mapped[datetime | None] = mapped_column(default=None)
    # declined (also taken back) | lapsed | hand | expired | four_eyes | unreadable | mode
    ended: Mapped[str | None] = mapped_column(String(16), default=None)
    ended_by: Mapped[str | None] = mapped_column(String(255), default=None)


class Database:
    def __init__(self, url: str) -> None:
        # An error of a statement would otherwise carry its bound values, the person's messages
        # and search terms among them, into the log. PostgreSQL's own message is not covered.
        kwargs: dict[str, Any] = {"hide_parameters": True}
        if url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False}
        else:
            kwargs["pool_pre_ping"] = True
        self.engine: AsyncEngine = create_async_engine(url, **kwargs)
        if url.startswith("sqlite"):
            _prepare_sqlite(self.engine)
        self.sessionmaker = async_sessionmaker(self.engine, expire_on_commit=False)

    async def migrate(self, chain: Sequence[Migration] | None = None) -> list[str]:
        """Bring the schema to this image's version (`work_bff.migrations`); return the
        revisions applied. Raises `MigrationError` when it cannot."""
        from work_bff import migrations

        return await migrations.migrate(self.engine, chain)

    async def dispose(self) -> None:
        await self.engine.dispose()

    async def session(self) -> AsyncIterator[AsyncSession]:
        async with self.sessionmaker() as session:
            yield session


def _prepare_sqlite(engine: AsyncEngine) -> None:
    # SQLite ignores ON DELETE CASCADE unless the pragma is set per connection, and compares
    # without regard to case in ASCII only; the search folds with `work_casefold`.
    @event.listens_for(engine.sync_engine, "connect")
    def _on_connect(dbapi_connection: Any, _record: Any) -> None:
        cur = dbapi_connection.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()
        dbapi_connection.create_function("work_casefold", 1, str.casefold)


def as_utc(value: datetime) -> datetime:
    """SQLite returns naive datetimes; treat them as UTC."""
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def listed_filter(owner: str) -> tuple[ColumnElement[bool], ...]:
    """The person's conversations as the list, the frame's panel and the search take them.

    Conversations of an analysis or a mailbox are reached through those and left out.
    """
    return (
        Conversation.owner == owner,
        Conversation.id.not_in(select(Analysis.conversation_id)),
        Conversation.id.not_in(select(MailConversation.conversation_id)),
    )


def listed_conversations(owner: str) -> Select[Conversation]:
    """`listed_filter`'s conversations, newest first."""
    return (
        select(Conversation)
        .where(*listed_filter(owner))
        .order_by(Conversation.updated_at.desc(), Conversation.id.desc())
    )
