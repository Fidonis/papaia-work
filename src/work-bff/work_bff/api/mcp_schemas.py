"""Request and response models of the MCP routes (concept W2 §13.2)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

# Studio's data classes, as in work_bff.mcp.model.DATA_CLASSES.
DataClass = Literal[
    "public",
    "internal",
    "partner_contact",
    "personal",
    "employee",
    "confidential",
    "special",
    "professional_secret",
]

ModeName = Literal["forward", "exchange", "oauth", "key", "none"]


# --- people -------------------------------------------------------------------------------


class McpToolBrief(BaseModel):
    name: str
    title: str
    access: Literal["read", "write"]
    # The highest data class of content a call may carry; a writing tool may take less than
    # its server.
    max_class: str


class McpServerOut(BaseModel):
    id: str
    title: str
    description: str
    external: bool
    mode: ModeName
    max_class: str
    # connected | sign_in | unreachable | error | unavailable | request | requested
    state: str
    detail: str = ""
    default_on: bool
    # The person's own default: true, false, or null (as the administrator set it).
    personal_default: bool | None = None
    # The web search of the core; `new_off`: the installation keeps it off in new conversations.
    web_search: bool = False
    new_off: bool = False
    # May be chosen for a question (neither built in nor excluded by an administrator).
    auto_pick: bool = False
    key_scope: Literal["admin", "personal"] | None = None
    tools: list[McpToolBrief] = Field(default_factory=list)


class McpServerList(BaseModel):
    items: list[McpServerOut]
    max_tools: int
    warn_tools: int


class SelectionItem(BaseModel):
    server_id: str = Field(max_length=36)
    # Names of the tools switched on; null: every approved tool of the server.
    tools: list[str] | None = Field(default=None, max_length=500)


class Selection(BaseModel):
    items: list[SelectionItem] = Field(default_factory=list, max_length=100)
    # Servers are chosen for each question as well. A selection saved without it ends that:
    # the person's own choice takes precedence.
    auto: bool = False


class Defaults(BaseModel):
    # server id -> on, off, or null for "as the administrator set it"
    items: dict[str, bool | None] = Field(default_factory=dict, max_length=200)


class ConnectionOut(BaseModel):
    server_id: str
    title: str
    kind: Literal["oauth", "key"]
    account: str
    scopes: str
    connected_at: datetime
    last_used_at: datetime | None


class ConnectionList(BaseModel):
    items: list[ConnectionOut]


class KeyIn(BaseModel):
    key: str = Field(min_length=1, max_length=4000)


class AccessRequestIn(BaseModel):
    reason: str = Field(default="", max_length=1000)


class ConnectStart(BaseModel):
    url: str


class ActionDecision(BaseModel):
    decision: Literal["confirm", "decline"]
    locale: str = Field(default="de", max_length=16)


# --- administrators -----------------------------------------------------------------------


class AdminTool(BaseModel):
    name: str
    title: str
    description: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any] | None
    annotations: dict[str, Any]
    access: Literal["read", "write"]
    enabled: bool
    # offered | new | changed | off | gone | undeclared (the server's catalogue entry does not
    # declare it: never offered)
    state: str
    seen_at: datetime


class AdminOAuth(BaseModel):
    issuer: str
    resource: str
    registration: Literal["preregistered", "cimd", "dcr"] | None = None
    client_id: str | None = None
    cimd_supported: bool
    dcr_supported: bool
    iss_supported: bool
    scopes_supported: list[str]


# Why a catalogue entry cannot be used now: not_approved (its `azp` does not name the
# workplace's client), no_person (its `identity` does not contain `person`), stopped.
CatalogueBlock = Literal["not_approved", "no_person", "stopped"]


class AdminCatalogue(BaseModel):
    """The platform catalogue entry a server follows (W2 §7.1)."""

    entry: str
    provider: str
    version: str
    content_hash: str
    # null: usable.
    blocked: CatalogueBlock | None = None


class AdminServer(BaseModel):
    id: str
    slug: str
    origin: str
    title: str
    description: str
    url: str
    internal: bool
    # The address is one where forward, exchange and identity headers may go.
    internal_host: bool
    mode: ModeName
    mode_hint: ModeName
    audience: str | None
    max_class: str
    # The web search: no higher class can be set than the catalogue declares for it.
    class_limit: str | None = None
    state: str
    health: str
    health_detail: str
    checked_at: datetime | None
    default_on: bool
    # False: never chosen automatically for a question.
    auto_pick: bool = True
    # The web search, kept off in new conversations by the installation whatever is set here.
    new_off: bool = False
    access: Literal["all", "roles", "request"]
    roles: list[str]
    instructions_mode: Literal["use", "ignore", "replace"]
    instructions_text: str
    seen_instructions: str
    instructions_changed: bool
    identity_headers: bool
    key_header: str
    key_scheme: Literal["bearer", "plain"]
    key_scope: Literal["admin", "personal"]
    admin_key_set: bool
    scopes: list[str]
    discovered: bool
    oauth: AdminOAuth | None = None
    # Servers of the platform catalogue; null for servers an administrator added.
    catalogue: AdminCatalogue | None = None
    connected: int = 0
    approved_by: str | None
    approved_at: datetime | None
    tools: list[AdminTool] = Field(default_factory=list)
    # The workplace's client at the identity provider: the client an operator pairs with the
    # server's audience when the catalogue or the exchange refuses it.
    work_client: str = ""
    # Set by an approval that listed the tools itself and failed: the code of the failure
    # (for example `exchange_refused`, `sign_in_required`); no tools are known then.
    discovery_error: str | None = None


class AdminServerList(BaseModel):
    items: list[AdminServer]
    allow_external: bool
    credentials: bool
    requests_open: int


class ServerCreate(BaseModel):
    url: str = Field(min_length=8, max_length=500)
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)


class ServerPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    mode: ModeName | None = None
    audience: str | None = Field(default=None, max_length=200)
    max_class: DataClass | None = None
    access: Literal["all", "roles", "request"] | None = None
    roles: list[str] | None = Field(default=None, max_length=50)
    default_on: bool | None = None
    auto_pick: bool | None = None
    instructions_mode: Literal["use", "ignore", "replace"] | None = None
    instructions_text: str | None = Field(default=None, max_length=10_000)
    identity_headers: bool | None = None
    key_header: str | None = Field(default=None, pattern=r"^[A-Za-z0-9-]{1,64}$")
    key_scheme: Literal["bearer", "plain"] | None = None
    key_scope: Literal["admin", "personal"] | None = None
    scopes: list[str] | None = Field(default=None, max_length=100)


class ApproveIn(BaseModel):
    """Options of the approval, so that one step offers a reading server (§8.3)."""

    # Approve every new tool proposed as reading (catalogue operations, else the server's hint).
    read_tools: bool = False
    # Switch the server on in new conversations; null: leave the setting as it is.
    default_on: bool | None = None


class ToolPatch(BaseModel):
    name: str = Field(max_length=128)
    enabled: bool | None = None
    access: Literal["read", "write"] | None = None


class ToolPatches(BaseModel):
    items: list[ToolPatch] = Field(max_length=500)


class RegisterIn(BaseModel):
    kind: Literal["auto", "cimd", "dcr", "preregistered"] = "auto"
    client_id: str = Field(default="", max_length=500)
    client_secret: str = Field(default="", max_length=2000)


class AccessRequestOut(BaseModel):
    id: str
    server_id: str
    server_title: str
    sub: str
    name: str
    reason: str
    state: str
    created_at: datetime


class AccessRequestList(BaseModel):
    items: list[AccessRequestOut]


class RequestDecision(BaseModel):
    decision: Literal["grant", "decline"]
