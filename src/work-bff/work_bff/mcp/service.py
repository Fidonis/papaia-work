"""The MCP servers of the workplace as one service (W2 §6).

- **Installation level**: at start-up the directory is reconciled with the platform catalogue
  (`directory.py`, read through the kit's `ServicesReader`), again within a minute of a new
  catalogue version and every `WORK_MCP_RECONCILE_SECONDS`; each approved server is probed
  without a token (§9.4, steps 1 and 2).
- **Person level**: the first time a person's servers are asked for, and again after
  `WORK_MCP_IDLE_SECONDS` without use, the tools are listed as the person and checked against
  the approved fingerprints (step 3).
- **Calls** run as the person with the identity of the server's mode (§9.1); `exchange` takes its
  tokens from the kit's token exchange (`auth/exchange.py`).
- **OAuth**: sign-in, refresh and disconnect for servers with their own authorization server.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import weakref
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import partial
from typing import Any
from urllib.parse import urlsplit

import anyio
import httpx
from papaia_kit.catalog import ServicesReader
from papaia_kit.correlation import mcp_meta
from papaia_kit.errors import ErrorClass
from papaia_kit.exchange import ExchangeError
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff.auth.exchange import TokenExchange
from work_bff.auth.keeper import NoAccessToken, SessionKeeper, session_access_token
from work_bff.auth.oidc import OIDCClient
from work_bff.auth.sessions import Principal, SessionStore
from work_bff.calc.tools import TOOLS as CALCULATION_TOOLS
from work_bff.config import Settings
from work_bff.correlation import add_correlation_header, current_correlation_id
from work_bff.db import (
    ConversationServer,
    McpAccessGrant,
    McpAccessRequest,
    McpOAuthClient,
    McpPersonDefault,
    McpServer,
    McpTool,
    as_utc,
    utcnow,
)
from work_bff.mcp import builtin, directory, websearch
from work_bff.mcp.client import McpSession, probe
from work_bff.mcp.credentials import CredentialStore, DbCredentialStore
from work_bff.mcp.knowledge_map import KnowledgeMap
from work_bff.mcp.model import (
    DATA_CLASSES,
    INTERNAL_ONLY,
    McpAuthRequired,
    McpError,
    ToolInfo,
    ToolResult,
    text_hash,
)
from work_bff.mcp.net import ExternalTransport, Resolver, is_internal_url, system_resolver
from work_bff.mcp.oauth import (
    Authorization,
    Discovery,
    OAuthClient,
    Registration,
    TokenRefused,
    challenge_params,
)
from work_bff.security import SecretBox

logger = logging.getLogger(__name__)

PROBE_EVERY = 300.0
LOOP_EVERY = 60.0
# The class a tool's result may reach: that of the model route it goes to, or for a result
# that goes to the person alone what the caller clears. A server serves nothing above it.
ROUTE_CLASS_HEADER = "X-Papaia-Route-Class"
_REFRESH_BEFORE = 60.0
# Refusals of the token exchange with an internal code of their own; any other is
# `exchange_failed`. `identity_revoked`: the identity provider no longer accepts the session's
# token; `session_ended`: that token has run out.
_EXCHANGE_REFUSALS: dict[ErrorClass, str] = {
    ErrorClass.IDENTITY_REVOKED: "identity_revoked",
    ErrorClass.UNAUTHENTICATED: "session_ended",
}
# The kit's reason when the identity provider refuses the exchange itself (an OAuth error other
# than an inactive session token or a failed client authentication): the workplace's client may
# not exchange for the audience. In the papaia stack the client lacks the pairing with the
# audience. That is an incomplete setup, not a failing service: neither a repeat nor the person
# changes it, so it answers as one (`exchange_refused`, WORK-MCP-003), not as WORK-AUTH-101.
_REFUSED_BY_PROVIDER = "exchange_refused"


class SignInRequired(McpError):
    """The person has not connected this server yet, or the provider no longer accepts it."""

    def __init__(self, detail: str = "") -> None:
        super().__init__("sign_in_required", detail, 409)


@dataclass(frozen=True, slots=True)
class Offered:
    """A tool the person may use, with the approved text."""

    server_id: str
    server_slug: str
    server_title: str
    external: bool
    max_class: str
    name: str
    title: str
    description: str
    input_schema: dict[str, Any]
    access: str
    # The id of the catalogue entry its server follows; empty for a server added by hand.
    entry: str = ""
    # The highest class of content a call may carry, where it is below `max_class`.
    input_class: str = ""


# The detail of a server that refused the person (HTTP 403 to their own call, `client.py`).
REFUSED = "forbidden"


@dataclass(slots=True)
class PersonServer:
    server: McpServer
    # connected | sign_in | unreachable | error | unavailable | request | requested
    state: str
    detail: str = ""
    tools: list[Offered] = field(default_factory=list)
    instructions: str = ""
    connected_account: str = ""

    @property
    def refused(self) -> bool:
        """The server answered the person's own call with 403: it is there, but not for them."""
        return self.state == "error" and self.detail == REFUSED


@dataclass(slots=True)
class _Cached:
    version: int
    roles: tuple[str, ...]
    expires: float
    state: str
    detail: str
    tools: list[Offered]
    instructions: str


def _approved_instructions(server: McpServer) -> str:
    if server.instructions_mode == "replace":
        return server.instructions_text
    if server.instructions_mode == "use":
        return str((server.config or {}).get("approved_instructions") or "")
    return ""


def _builtin_tools(server: McpServer) -> list[Offered]:
    tools = [builtin.SEARCH_FILES] if server.id == builtin.FILES_ID else CALCULATION_TOOLS.values()
    return [
        Offered(
            server_id=server.id,
            server_slug=server.slug,
            server_title=server.title,
            external=False,
            max_class=server.max_class,
            name=tool.name,
            title=tool.title,
            description=tool.description,
            input_schema=tool.input_schema,
            access="read",
        )
        for tool in tools
    ]


class McpService:
    def __init__(
        self,
        *,
        settings: Settings,
        sessionmaker: async_sessionmaker[AsyncSession],
        sessions: SessionStore,
        keeper: SessionKeeper | None,
        oidc: OIDCClient | None,
        transport: httpx.AsyncBaseTransport | None = None,
        resolver: Resolver | None = None,
        exchange_transport: httpx.BaseTransport | None = None,
        catalog: ServicesReader | None = None,
    ) -> None:
        self.settings = settings
        self._sessionmaker = sessionmaker
        # The platform catalogue (WORK_MCP_DIRECTORY_FILE); None: no servers of the installation.
        self._catalog = catalog
        self._catalog_digest: str | None = None
        self._sessions = sessions
        self._keeper = keeper
        self._oidc = oidc
        self.box = SecretBox(settings.mcp_keys, b"mcp-credentials") if settings.mcp_keys else None
        self.credentials: CredentialStore | None = (
            DbCredentialStore(sessionmaker, self.box) if self.box else None
        )
        # Only servers of the installation get the request's correlation id.
        self.internal_http = httpx.AsyncClient(
            verify=settings.mcp_ca_file or True,
            transport=transport,
            follow_redirects=False,
            timeout=settings.mcp_list_timeout,
            event_hooks={"request": [add_correlation_header]},
        )
        inner = transport or httpx.AsyncHTTPTransport()
        self.external_http = httpx.AsyncClient(
            transport=ExternalTransport(inner, resolver or system_resolver),
            follow_redirects=False,
            timeout=settings.mcp_list_timeout,
        )
        # Servers of the installation with an authorization server of their own (MediaWiki)
        # are reached on the internal network; external ones only at public addresses.
        self._oauth_internal = OAuthClient(
            self.internal_http,
            redirect_uri=settings.mcp_redirect_uri,
            client_metadata_url=settings.mcp_client_metadata_url,
        )
        self._oauth_external = OAuthClient(
            self.external_http,
            redirect_uri=settings.mcp_redirect_uri,
            client_metadata_url=settings.mcp_client_metadata_url,
        )
        self.version = 0
        self._cache: dict[tuple[str, str], _Cached] = {}
        # Mode `exchange`: the kit's token exchange, which needs the identity provider.
        self.exchange = (
            TokenExchange(
                oidc,
                client_id=settings.oidc_client_id,
                client_secret=settings.oidc_client_secret,
                ca_file=settings.oidc_ca_file,
                transport=exchange_transport,
            )
            if oidc is not None
            else None
        )
        self._locks: weakref.WeakValueDictionary[tuple[str, str], asyncio.Lock] = (
            weakref.WeakValueDictionary()
        )
        self._task: asyncio.Task[None] | None = None
        self._reconciled_at = 0.0
        # The binding to the knowledge map; None (and never built) while it is off.
        self.knowledge_map: KnowledgeMap | None = (
            KnowledgeMap(self) if settings.knowledge_map_binding else None
        )

    @property
    def sessionmaker(self) -> async_sessionmaker[AsyncSession]:
        """work-db, where the approvals are."""
        return self._sessionmaker

    # --- lifecycle ----------------------------------------------------------------------------

    async def start(self) -> None:
        await self.reconcile()
        self._task = asyncio.create_task(self._loop(), name="mcp-directory")

    async def aclose(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        await self.internal_http.aclose()
        await self.external_http.aclose()
        if self.exchange is not None:
            self.exchange.close()

    def changed(self) -> None:
        """An approval or the directory changed: every person's tool list is read again."""
        self.version += 1

    async def reconcile(self) -> int:
        """Brings the directory in line with the catalogue's MCP entries.

        The kit's reader keeps the last valid catalogue while the file is invalid. Without any
        valid version since the start (an invalid file, not a missing one) the directory stays
        as it is instead of losing every server of the catalogue."""
        if await builtin.ensure(
            self._sessionmaker,
            calculation=self.settings.calculation_tools == "on",
            files=self.settings.file_search == "on",
        ):
            self.changed()
        reader = self._catalog
        catalog = await anyio.to_thread.run_sync(reader.refresh) if reader is not None else None
        self._reconciled_at = time.monotonic()
        if reader is not None and catalog is None and not reader.status.absent:
            logger.warning("MCP directory unchanged: the platform catalogue is not valid")
            return 0
        self._catalog_digest = catalog.digest if catalog is not None else None
        entries = directory.read_catalogue(catalog, client_id=self.settings.oidc_client_id)
        # The web search and the sandbox are on in new conversations once approved, unless an
        # administrator says otherwise (`websearch.starts_on`); the search never above its
        # declared data class.
        search = self.settings.web_search_server
        changes = await directory.reconcile(
            self._sessionmaker,
            entries,
            on_when_new=(search, self.settings.sandbox_server),
            class_limit=partial(websearch.class_limit, entry=search),
        )
        if changes:
            self.changed()
        return changes

    async def _catalogue_changed(self) -> bool:
        """A new catalogue version since the last reconciliation (the reader checks the file
        at most every 30 s), so that new entries appear within a minute."""
        reader = self._catalog
        if reader is None:
            return False
        catalog = await anyio.to_thread.run_sync(reader.get)
        return catalog is not None and catalog.digest != self._catalog_digest

    async def _loop(self) -> None:
        while True:
            try:
                await self.probe_due()
            except Exception:
                logger.exception("probing MCP servers failed")
            await asyncio.sleep(LOOP_EVERY)
            try:
                due = time.monotonic() - self._reconciled_at >= self.settings.mcp_reconcile_seconds
                if due or await self._catalogue_changed():
                    await self.reconcile()
            except Exception:
                logger.exception("reading the MCP directory failed")

    # --- installation level -------------------------------------------------------------------

    def _http(self, server: McpServer) -> httpx.AsyncClient:
        return self.internal_http if server.internal else self.external_http

    def oauth(self, server: McpServer) -> OAuthClient:
        return self._oauth_internal if server.internal else self._oauth_external

    def oauth_document(self) -> dict[str, Any]:
        """The Client ID Metadata Document served at WORK_PUBLIC_URL/oauth/client-metadata.json."""
        return self._oauth_external.client_metadata()

    async def probe_due(self) -> None:
        now = utcnow()
        async with self._sessionmaker() as db:
            servers = list(await db.scalars(select(McpServer).where(McpServer.state == "approved")))
        for server in servers:
            if builtin.is_builtin(server.id):
                continue
            fresh = server.checked_at and (now - as_utc(server.checked_at)).total_seconds() < (
                PROBE_EVERY if server.health == "reachable" else LOOP_EVERY - 1
            )
            if not fresh:
                await self.probe(server.id)

    async def probe(self, server_id: str) -> McpServer | None:
        """Asks the server without a token and records its health (§9.4, step 2)."""
        server = await self.server(server_id)
        if server is None:
            return None
        health, detail = "reachable", ""
        config = dict(server.config or {})
        try:
            status, header = await probe(
                self._http(server), server.url, seconds=self.settings.mcp_list_timeout
            )
            if status == 401:
                if server.mode == "none":
                    health, detail = "auth_error", "401"
                hint = challenge_params(header).get("resource_metadata")
                if hint and server.mode in INTERNAL_ONLY:
                    config["prm_issuers"] = await self._issuers(server, hint)
            elif status != 200:
                health, detail = "unreachable", str(status)
        except McpError as exc:
            health, detail = "unreachable", exc.code
        async with self._sessionmaker() as db, db.begin():
            row = await db.get(McpServer, server_id)
            if row is None:
                return None
            if row.health != health:
                logger.info("MCP server %s: %s %s", row.slug, health, detail)
            row.health = health
            row.health_detail = detail[:200]
            row.checked_at = utcnow()
            row.config = config
            return row

    async def _issuers(self, server: McpServer, metadata_url: str) -> list[str]:
        """The authorization servers an internal server names in its metadata (D18)."""
        if urlsplit(metadata_url).netloc != urlsplit(server.url).netloc:
            return ["(metadata on another host)"]
        try:
            response = await self.internal_http.get(metadata_url)
            data = response.json() if response.status_code == 200 else {}
        except (httpx.HTTPError, ValueError):
            return []
        values = data.get("authorization_servers") if isinstance(data, dict) else None
        return [str(v).rstrip("/") for v in values or []]

    # --- reading the catalogue ----------------------------------------------------------------

    async def server(self, server_id: str) -> McpServer | None:
        async with self._sessionmaker() as db:
            return await db.get(McpServer, server_id)

    async def granted(self, sub: str) -> tuple[set[str], set[str]]:
        async with self._sessionmaker() as db:
            grants = set(
                await db.scalars(select(McpAccessGrant.server_id).where(McpAccessGrant.sub == sub))
            )
            requested = set(
                await db.scalars(
                    select(McpAccessRequest.server_id).where(
                        McpAccessRequest.sub == sub, McpAccessRequest.state == "open"
                    )
                )
            )
        return grants, requested

    @staticmethod
    def offered(server: McpServer) -> bool:
        """Approved, and its catalogue entry (if it has one) can be used now."""
        return server.state == "approved" and directory.blocked(server) is None

    @staticmethod
    def allowed(server: McpServer, roles: Sequence[str], granted: set[str]) -> bool:
        if server.access == "all":
            return True
        if server.access == "roles":
            return bool(set(server.roles or []) & set(roles))
        return server.id in granted

    async def person_servers(
        self, principal: Principal, *, refresh: bool = False, refused: bool = False
    ) -> list[PersonServer]:
        """The approved servers the person may use or ask for, with their state (§9.4). A
        server whose catalogue entry cannot be used now is not among them.

        Nor is a server that refuses the person (403 to their own call): the module checks its
        rights itself, and a person without a role for it should neither see it nor read it as
        broken. `refused=True` keeps them, for the callers that clean a stored choice up."""
        async with self._sessionmaker() as db:
            approved = await db.scalars(
                select(McpServer).where(McpServer.state == "approved").order_by(McpServer.title)
            )
            servers = [s for s in approved if self.offered(s)]
        granted, requested = await self.granted(principal.sub)
        results: list[PersonServer] = []
        to_warm: list[McpServer] = []
        for server in servers:
            if self.allowed(server, principal.roles, granted):
                to_warm.append(server)
            elif server.access == "request":
                state = "requested" if server.id in requested else "request"
                results.append(PersonServer(server=server, state=state))
        warmed = await asyncio.gather(
            *(self._person_state(principal, s, refresh=refresh) for s in to_warm)
        )
        results.extend(p for p in warmed if refused or not p.refused)
        order = {s.id: i for i, s in enumerate(servers)}
        results.sort(key=lambda p: order.get(p.server.id, 0))
        return results

    async def choosable(self, principal: Principal) -> list[tuple[McpServer, list[str]]]:
        """The approved servers the person may use, each with the names of its tools that may
        be offered, without asking any server: what the automatic choice reads (`choice.py`)."""
        async with self._sessionmaker() as db:
            servers = [
                s
                for s in await db.scalars(
                    select(McpServer).where(McpServer.state == "approved").order_by(McpServer.title)
                )
                if self.offered(s)
            ]
            approved = list(
                await db.scalars(select(McpTool).where(McpTool.enabled).order_by(McpTool.name))
            )
        granted, _ = await self.granted(principal.sub)
        found: list[tuple[McpServer, list[str]]] = []
        for server in servers:
            if not self.allowed(server, principal.roles, granted):
                continue
            if builtin.is_builtin(server.id):
                found.append((server, [t.name for t in _builtin_tools(server)]))
                continue
            declared = directory.declared(server)
            search = websearch.is_search(server, self.settings.web_search_server)
            names = [
                t.name
                for t in approved
                if t.server_id == server.id
                and t.fingerprint == t.seen_fingerprint
                and (declared is None or t.name in declared)
                and (not search or t.name == websearch.TOOL)
            ]
            found.append((server, names))
        return found

    async def person_server(self, principal: Principal, server: McpServer) -> PersonServer:
        """One server as the person has it (`person_servers`), without asking the others. The
        caller has checked that it is offered and allowed to the person."""
        return await self._person_state(principal, server, refresh=False)

    async def _person_state(
        self, principal: Principal, server: McpServer, *, refresh: bool
    ) -> PersonServer:
        key = (principal.sub, server.id)
        cached = self._cache.get(key)
        now = time.monotonic()
        if (
            not refresh
            and cached is not None
            and cached.version == self.version
            and cached.roles == principal.roles
            and cached.expires > now
        ):
            return PersonServer(
                server, cached.state, cached.detail, cached.tools, cached.instructions
            )
        state, detail, tools, instructions = await self._warm(principal, server)
        # A state that may change soon (no sign-in yet, unreachable) is asked again sooner.
        lifetime = self.settings.mcp_idle_seconds if state == "connected" else 30.0
        self._cache[key] = _Cached(
            self.version, principal.roles, now + lifetime, state, detail, tools, instructions
        )
        return PersonServer(server, state, detail, tools, instructions)

    def forget(self, sub: str, server_id: str | None = None) -> None:
        for key in [
            k for k in self._cache if k[0] == sub and (server_id is None or k[1] == server_id)
        ]:
            self._cache.pop(key, None)

    def signed_out(self, sub: str) -> None:
        """A session of the person ended: drop the exchanged tokens and the tool lists (§9.4)."""
        if self.exchange is not None:
            self.exchange.forget(sub)
        if self.knowledge_map is not None:
            self.knowledge_map.forget(sub)
        self.forget(sub)

    async def _warm(
        self, principal: Principal, server: McpServer
    ) -> tuple[str, str, list[Offered], str]:
        if builtin.is_builtin(server.id):
            return "connected", "", _builtin_tools(server), ""
        try:
            tools, instructions = await self._list_as(principal, server)
        except SignInRequired:
            return "sign_in", "", [], ""
        except McpAuthRequired:
            return ("sign_in" if server.mode == "oauth" else "error"), "auth_required", [], ""
        except McpError as exc:
            state = "unreachable" if exc.code in ("unreachable", "timeout") else "error"
            if exc.code in (
                "no_token",
                "not_internal",
                "foreign_issuer",
                "credentials_off",
                "exchange_refused",
            ):
                state = "unavailable"
            return state, exc.code, [], ""
        offered = await self._record_seen(server, tools, instructions)
        if offered is None:  # the instructions changed: the server went back to review
            return "unavailable", "review", [], ""
        return "connected", "", offered, _approved_instructions(server)

    async def _list_as(self, principal: Principal, server: McpServer) -> tuple[list[ToolInfo], str]:
        headers = await self.identity(server, principal)
        session = McpSession(
            self._http(server),
            server.url,
            headers=headers,
            timeout=self.settings.mcp_list_timeout,
            max_bytes=self.settings.mcp_max_result_bytes,
        )
        async with session:
            tools = await session.list_tools()
            instructions = session.info.instructions if session.info else ""
        return tools, instructions

    async def _record_seen(
        self, server: McpServer, tools: list[ToolInfo], instructions: str
    ) -> list[Offered] | None:
        """Stores what the server sent and returns the tools that may be offered."""
        try:
            return await self._store_seen(server, tools, instructions)
        except IntegrityError:
            # Another listing of the server recorded a new tool at the same moment (two widgets
            # or two persons): its row is there now.
            return await self._store_seen(server, tools, instructions)

    async def _store_seen(
        self, server: McpServer, tools: list[ToolInfo], instructions: str
    ) -> list[Offered] | None:
        now = utcnow()
        live = {t.name: t for t in tools}
        offered: list[Offered] = []
        # A catalogue server's tools that its entry does not declare are never offered.
        declared = directory.declared(server)
        async with self._sessionmaker() as db, db.begin():
            row = await db.get(McpServer, server.id)
            if row is None:
                return []
            config = dict(row.config or {})
            seen_hash = text_hash(instructions or "")
            config["seen_instructions"] = instructions
            config["seen_instructions_hash"] = seen_hash
            row.config = config
            if (
                row.state == "approved"
                and row.instructions_mode != "ignore"
                and row.instructions_hash is not None
                and row.instructions_hash != seen_hash
            ):
                row.state = "review"
                row.updated_at = now
                logger.warning("MCP server %s changed its instructions; back to review", row.slug)
                self.changed()
                return None
            existing = {
                t.name: t
                for t in await db.scalars(select(McpTool).where(McpTool.server_id == server.id))
            }
            # Of the web search the model gets the search alone.
            search = websearch.is_search(row, self.settings.web_search_server)
            entry = str((directory.catalogue_of(row) or {}).get("entry") or "")
            for name, info in live.items():
                tool = existing.get(name)
                if tool is None:
                    access = directory.proposed_access(server, info)
                    tool = McpTool(server_id=server.id, name=name, access=access, enabled=False)
                    db.add(tool)
                fp = info.fingerprint
                if tool.seen_fingerprint != fp:
                    if tool.fingerprint is None:
                        # Never approved: the proposal follows what the server sends now, so a
                        # tool first announced as reading does not keep that when it writes.
                        tool.access = directory.proposed_access(server, info)
                    tool.seen = info.wire()
                    tool.seen_fingerprint = fp
                    if tool.fingerprint and tool.fingerprint != fp:
                        logger.warning("MCP tool %s/%s changed; not offered", row.slug, name)
                tool.seen_at = now
                if (
                    tool.enabled
                    and tool.fingerprint == fp
                    and (declared is None or name in declared)
                    and (not search or name == websearch.TOOL)
                ):
                    offered.append(
                        Offered(
                            server_id=row.id,
                            server_slug=row.slug,
                            server_title=row.title,
                            external=not row.internal,
                            max_class=row.max_class,
                            name=name,
                            title=tool.title or name,
                            description=tool.description,
                            input_schema=tool.input_schema or {"type": "object"},
                            access=tool.access,
                            entry=entry,
                            input_class=directory.takes_up_to(row, name, tool.access),
                        )
                    )
        return offered

    async def discover(self, principal: Principal, server: McpServer) -> list[ToolInfo]:
        """Lists the tools as the administrator, for the approval (§8.3)."""
        tools, instructions = await self._list_as(principal, server)
        await self._record_seen(server, tools, instructions)
        async with self._sessionmaker() as db, db.begin():
            row = await db.get(McpServer, server.id)
            if row is not None:
                row.config = {**(row.config or {}), "discovered_at": utcnow().isoformat()}
        self.changed()
        return tools

    async def discover_sign_in(self, server: McpServer) -> Discovery:
        """Finds the server's authorization server and stores what it offers (§11.1)."""
        status, header = await probe(
            self._http(server), server.url, seconds=self.settings.mcp_list_timeout
        )
        if status != 401:
            raise McpError("no_sign_in", f"the server answered {status} without a token", 422)
        discovery = await self.oauth(server).discover(server.url, header)
        async with self._sessionmaker() as db, db.begin():
            row = await db.get(McpServer, server.id)
            if row is not None:
                config = dict(row.config or {})
                config["oauth"] = discovery.as_config()
                row.config = config
        return discovery

    async def register(
        self,
        server: McpServer,
        *,
        kind: str,
        client_id: str = "",
        client_secret: str = "",
    ) -> Registration:
        """papaia-work's client at the server's authorization server (§11.2)."""
        discovery = Discovery.from_config((server.config or {}).get("oauth") or {})
        if kind == "preregistered":
            if not client_id:
                raise McpError("client_id_missing", "", 422)
            registration = Registration(
                kind="preregistered",
                client_id=client_id,
                client_secret=client_secret or None,
                auth_method="client_secret_basic" if client_secret else "none",
            )
        else:
            public = self.settings.public_url.startswith("https://") and not server.internal
            allow_cimd = kind in ("auto", "cimd") and public
            if kind == "cimd" and not (discovery.cimd_supported and public):
                raise McpError("cimd_unavailable", "", 422)
            if kind == "dcr":
                allow_cimd = False
            registration = await self.oauth(server).register(discovery, allow_cimd=allow_cimd)
        await self.save_registration(discovery.issuer, registration)
        return registration

    # --- identity -----------------------------------------------------------------------------

    @staticmethod
    def _refuse_blocked(server: McpServer) -> None:
        """A catalogue entry that cannot be used gets no call and no exchanged token."""
        reason = directory.blocked(server)
        if reason == directory.NOT_APPROVED:
            raise McpError("not_approved", "azp does not name the workplace's client", 409)
        if reason == directory.NO_PERSON:
            raise McpError("no_person", "identity does not contain person", 409)
        if reason is not None:
            raise McpError("stopped", "the providing module is stopped", 503)

    async def identity(self, server: McpServer, principal: Principal) -> dict[str, str]:
        """The headers that carry the person's identity to this server (§9.1)."""
        self._refuse_blocked(server)
        mode = server.mode
        config = server.config or {}
        identity_headers = mode == "none" and bool(config.get("identity_headers"))
        if mode in INTERNAL_ONLY or identity_headers:
            internal = is_internal_url(server.url, self.settings.mcp_internal_host_list)
            if not (server.internal and internal):
                raise McpError("not_internal", server.url, 409)
        if mode in INTERNAL_ONLY:
            issuers = config.get("prm_issuers")
            if issuers and (self._oidc is None or self._oidc.issuer not in issuers):
                raise McpError("foreign_issuer", ",".join(issuers)[:200], 409)
        if mode == "forward":
            return {"Authorization": f"Bearer {await self._session_token(principal)}"}
        if mode == "exchange":
            return {"Authorization": f"Bearer {await self._exchanged_token(server, principal)}"}
        if mode == "oauth":
            return {"Authorization": f"Bearer {await self._oauth_token(server, principal)}"}
        if mode == "key":
            return await self._key_headers(server, principal)
        if identity_headers:
            return {"X-User-Id": principal.sub, "X-User-Email": principal.email}
        return {}

    async def _session_token(self, principal: Principal) -> str:
        try:
            return await session_access_token(self._sessions, self._keeper, principal)
        except NoAccessToken as exc:
            if exc.reason == "session_ended":
                raise McpError("session_ended", "", 401) from None
            # The dev sign-in has no token to pass on.
            raise McpError("no_token", "the session holds no access token", 409) from None

    async def _exchanged_token(self, server: McpServer, principal: Principal) -> str:
        """A token for the server's audience alone (§9.3); the kit caches it per person and
        audience, bound to the session's access token."""
        if not server.audience:
            raise McpError("no_token", "token exchange needs the identity provider", 409)
        return await self.audience_token(principal, server.audience)

    async def audience_token(self, principal: Principal, audience: str) -> str:
        """A token for `audience` alone, exchanged for the person's own (§9.3), cached by the
        kit per person and audience."""
        if self.exchange is None:
            raise McpError("no_token", "token exchange needs the identity provider", 409)
        subject = await self._session_token(principal)
        try:
            token = await self.exchange.token(
                subject, audience, correlation_id=current_correlation_id()
            )
        except ExchangeError as exc:
            # `reason` is one of the kit's fixed words, never a text of the identity provider.
            code = _EXCHANGE_REFUSALS.get(exc.error_class, "exchange_failed")
            if (
                exc.error_class is ErrorClass.FORBIDDEN_OR_NOT_FOUND
                and exc.reason == _REFUSED_BY_PROVIDER
            ):
                code = "exchange_refused"
                logger.warning(
                    "token exchange for audience %s refused: the identity provider grants the "
                    "client %s no exchange for it (in the papaia stack: no confirmed pairing)",
                    audience,
                    self.settings.oidc_client_id,
                )
            raise McpError(code, exc.reason, exc.status) from None
        return token.access_token

    def _lock(self, key: tuple[str, str]) -> asyncio.Lock:
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    async def _oauth_token(self, server: McpServer, principal: Principal) -> str:
        if self.credentials is None:
            raise McpError("credentials_off", "WORK_MCP_CREDENTIALS_KEY is not set", 409)
        credential = await self.credentials.get(principal.sub, server.id)
        if credential is None or credential.kind != "oauth":
            raise SignInRequired()
        if float(credential.secrets.get("expires_at") or 0) - time.time() > _REFRESH_BEFORE:
            return str(credential.secrets["access_token"])
        async with self._lock((principal.sub, server.id)):
            credential = await self.credentials.get(principal.sub, server.id)
            if credential is None:
                raise SignInRequired()
            secrets_ = credential.secrets
            if float(secrets_.get("expires_at") or 0) - time.time() > _REFRESH_BEFORE:
                return str(secrets_["access_token"])
            refresh_token = secrets_.get("refresh_token")
            if not refresh_token:
                raise SignInRequired("expired")
            discovery = Discovery.from_config((server.config or {}).get("oauth") or {})
            registration = await self.registration(discovery.issuer)
            try:
                tokens = await self.oauth(server).refresh(
                    discovery, registration, str(refresh_token)
                )
            except TokenRefused as exc:
                await self.credentials.delete(principal.sub, server.id)
                if exc.error == "invalid_client":
                    await self.forget_registration(discovery.issuer)
                raise SignInRequired(exc.error) from exc
            await self.credentials.put(
                principal.sub, server.id, kind="oauth", secrets=tokens.as_secret()
            )
            return tokens.access_token

    async def _key_headers(self, server: McpServer, principal: Principal) -> dict[str, str]:
        config = server.config or {}
        if config.get("key_scope") == "personal":
            if self.credentials is None:
                raise McpError("credentials_off", "WORK_MCP_CREDENTIALS_KEY is not set", 409)
            credential = await self.credentials.get(principal.sub, server.id)
            if credential is None or credential.kind != "key":
                raise SignInRequired("key")
            key = str(credential.secrets.get("key") or "")
        else:
            secrets_ = (
                self.box.decrypt_json(server.secrets) if self.box and server.secrets else None
            ) or {}
            key = str(secrets_.get("key") or "")
            if not key:
                raise McpError("key_missing", "", 409)
        header = str(config.get("key_header") or "Authorization")
        scheme = str(
            config.get("key_scheme") or ("bearer" if header.lower() == "authorization" else "plain")
        )
        return {header: f"Bearer {key}" if scheme == "bearer" else key}

    # --- OAuth registration and sign-in -------------------------------------------------------

    async def registration(self, issuer: str) -> Registration:
        async with self._sessionmaker() as db:
            row = await db.get(McpOAuthClient, issuer)
        if row is None:
            raise McpError("not_registered", issuer, 409)
        secret = None
        if row.secrets and self.box:
            secret = (self.box.decrypt_json(row.secrets) or {}).get("client_secret")
        return Registration(
            kind=row.kind,
            client_id=row.client_id,
            client_secret=secret,
            auth_method=row.auth_method,
        )

    async def save_registration(self, issuer: str, registration: Registration) -> None:
        if registration.client_secret and self.box is None:
            raise McpError("credentials_off", "WORK_MCP_CREDENTIALS_KEY is not set", 409)
        sealed = (
            self.box.encrypt_json({"client_secret": registration.client_secret})
            if registration.client_secret and self.box
            else None
        )
        async with self._sessionmaker() as db, db.begin():
            row = await db.get(McpOAuthClient, issuer)
            if row is None:
                row = McpOAuthClient(issuer=issuer, kind=registration.kind, client_id="")
                db.add(row)
            row.kind = registration.kind
            row.client_id = registration.client_id
            row.secrets = sealed
            row.auth_method = registration.auth_method

    async def forget_registration(self, issuer: str) -> None:
        async with self._sessionmaker() as db, db.begin():
            await db.execute(delete(McpOAuthClient).where(McpOAuthClient.issuer == issuer))

    async def start_sign_in(self, principal: Principal, server: McpServer) -> Authorization:
        if server.mode != "oauth":
            raise McpError("not_oauth", "", 409)
        if self.credentials is None:
            raise McpError("credentials_off", "WORK_MCP_CREDENTIALS_KEY is not set", 409)
        discovery = Discovery.from_config((server.config or {}).get("oauth") or {})
        registration = await self.registration(discovery.issuer)
        scopes = [str(s) for s in (server.config or {}).get("scopes") or []]
        return self.oauth(server).authorization(discovery, registration, scopes)

    async def finish_sign_in(
        self, principal: Principal, server: McpServer, *, code: str, verifier: str, iss: str | None
    ) -> None:
        discovery = Discovery.from_config((server.config or {}).get("oauth") or {})
        # RFC 9207: a returned issuer must be the one the sign-in started with.
        if iss is not None and iss.rstrip("/") != discovery.issuer:
            raise McpError("issuer_mismatch", iss, 422)
        if iss is None and discovery.iss_supported:
            raise McpError("issuer_missing", "", 422)
        registration = await self.registration(discovery.issuer)
        tokens = await self.oauth(server).redeem(
            discovery, registration, code=code, verifier=verifier
        )
        if self.credentials is None:
            raise McpError("credentials_off", "", 409)
        await self.credentials.put(
            principal.sub, server.id, kind="oauth", secrets=tokens.as_secret(), scopes=tokens.scope
        )
        self.forget(principal.sub, server.id)
        logger.info("person connected MCP server %s", server.slug)

    async def disconnect(
        self, sub: str, server: McpServer, *, journal_seq: int | None = None
    ) -> bool:
        if self.credentials is None:
            return False
        credential = await self.credentials.get(sub, server.id)
        if credential is None:
            return False
        refresh_token = credential.secrets.get("refresh_token")
        if credential.kind == "oauth" and refresh_token:
            try:
                discovery = Discovery.from_config((server.config or {}).get("oauth") or {})
                registration = await self.registration(discovery.issuer)
                await self.oauth(server).revoke(discovery, registration, str(refresh_token))
            except McpError:
                pass  # deleted here either way
        await self.credentials.delete(sub, server.id, journal_seq=journal_seq)
        self.forget(sub, server.id)
        return True

    # --- calls --------------------------------------------------------------------------------

    async def call(
        self,
        principal: Principal,
        server: McpServer,
        tool: str,
        arguments: dict[str, Any],
        *,
        may_repeat: bool,
        route_class: str | None = None,
        seconds: float | None = None,
        extra_meta: dict[str, str] | None = None,
    ) -> ToolResult:
        """Runs one tool as the person. A reading call is repeated once after a refused
        token; a writing call never is (§9.2). Servers of the installation also get the
        request's correlation id in `_meta` (papaia-kit).

        `route_class` is the class of the model route the result goes to, or for a result that
        goes to the person alone the class of what they may be shown there. Only a server of the
        platform catalogue gets it (`ROUTE_CLASS_HEADER`); without one, or with a value off the
        scale, no header is sent and the server applies its own default. `seconds`: how long
        the call may take, instead of `WORK_MCP_CALL_TIMEOUT`. `extra_meta`: more entries of
        `_meta` for this call."""
        correlation_id = current_correlation_id()
        meta = mcp_meta(correlation_id) if server.internal and correlation_id else None
        if extra_meta:
            meta = {**(meta or {}), **extra_meta}
        named = route_class if route_class in DATA_CLASSES else None
        if directory.catalogue_of(server) is None:
            named = None
        for attempt in (1, 2):
            headers = await self.identity(server, principal)
            if named is not None:
                headers = {**headers, ROUTE_CLASS_HEADER: named}
            session = McpSession(
                self._http(server),
                server.url,
                headers=headers,
                timeout=self.settings.mcp_list_timeout,
                max_bytes=self.settings.mcp_max_result_bytes,
            )
            try:
                async with session:
                    result = await session.call_tool(
                        tool,
                        arguments,
                        seconds=seconds or self.settings.mcp_call_timeout,
                        meta=meta,
                    )
            except McpAuthRequired:
                if server.mode == "oauth":
                    raise SignInRequired("token_rejected") from None
                if attempt == 1 and may_repeat and server.mode in INTERNAL_ONLY:
                    if server.mode == "exchange" and self.exchange is not None:
                        # The repeat exchanges again instead of taking the refused token.
                        self.exchange.forget(principal.sub)
                    continue
                raise
            if self.credentials is not None and server.mode in ("oauth", "key"):
                await self.credentials.touch(principal.sub, server.id)
            return result
        raise McpError("auth_required", "", 401)

    async def platform_request(
        self, principal: Principal, server: McpServer
    ) -> tuple[httpx.AsyncClient, dict[str, str]]:
        """The client and the identity headers for a request to an endpoint of a server of the
        installation beside MCP (the files of the sandbox)."""
        return self._http(server), await self.identity(server, principal)

    # --- conversation selection ---------------------------------------------------------------

    async def selection(self, conversation_id: str) -> dict[str, list[str] | None]:
        async with self._sessionmaker() as db:
            rows = await db.scalars(
                select(ConversationServer).where(
                    ConversationServer.conversation_id == conversation_id
                )
            )
            return {r.server_id: r.tools for r in rows}

    async def set_selection(self, conversation_id: str, items: dict[str, list[str] | None]) -> None:
        async with self._sessionmaker() as db, db.begin():
            await db.execute(
                delete(ConversationServer).where(
                    ConversationServer.conversation_id == conversation_id
                )
            )
            for server_id, tools in items.items():
                db.add(
                    ConversationServer(
                        conversation_id=conversation_id, server_id=server_id, tools=tools
                    )
                )

    async def defaults(self, principal: Principal) -> dict[str, bool]:
        """The person's own choices for new conversations. A value saved before migration 0006
        that only repeats the administrator's default may never have been chosen ("Save as my
        default" stored every server): it stays stored and counts once it differs. For the web
        search of the core every stored value counts."""
        async with self._sessionmaker() as db:
            rows = await db.execute(
                select(McpPersonDefault, McpServer)
                .join(McpServer, McpServer.id == McpPersonDefault.server_id)
                .where(McpPersonDefault.sub == principal.sub)
            )
            return {
                own.server_id: own.on
                for own, server in rows.tuples()
                if own.explicit
                or own.on != server.default_on
                or websearch.is_search(server, self.settings.web_search_server)
            }

    async def apply_defaults(self, conversation_id: str, principal: Principal) -> None:
        """A new conversation starts with the administrator's defaults, changed by the
        person's own (§10.2)."""
        own = await self.defaults(principal)
        granted, _ = await self.granted(principal.sub)
        async with self._sessionmaker() as db:
            servers = list(await db.scalars(select(McpServer).where(McpServer.state == "approved")))
        wanted = [
            s
            for s in servers
            if self.offered(s)
            and self.allowed(s, principal.roles, granted)
            and websearch.starts_on(
                s, own, self.settings.web_search_server, self.settings.web_search_default
            )
        ]
        # Only the servers it would start with are asked whether they refuse the person: one
        # that is off by default and does not answer must not hold up a new conversation.
        people = await asyncio.gather(
            *(self._person_state(principal, s, refresh=False) for s in wanted)
        )
        chosen: dict[str, list[str] | None] = {p.server.id: None for p in people if not p.refused}
        if chosen:
            await self.set_selection(conversation_id, chosen)
