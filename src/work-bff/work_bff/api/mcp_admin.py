"""*Verwaltung > Werkzeuge* (concept W2 §8, D25): the approval of MCP servers and their tools,
for administrators with WORK_ADMIN_ROLE."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Annotated, Any, get_args
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Response, status
from papaia_kit.authz import Effect
from sqlalchemy import func, select

from work_bff.api.mcp import mcp_error, service
from work_bff.api.mcp_schemas import (
    AccessRequestList,
    AccessRequestOut,
    AdminCatalogue,
    AdminOAuth,
    AdminServer,
    AdminServerList,
    AdminTool,
    ApproveIn,
    CatalogueBlock,
    KeyIn,
    RegisterIn,
    RequestDecision,
    ServerCreate,
    ServerPatch,
    ToolPatches,
)
from work_bff.audit import operation_event
from work_bff.auth.deps import CurrentPrincipal
from work_bff.auth.sessions import Principal
from work_bff.db import (
    McpAccessGrant,
    McpAccessRequest,
    McpOAuthClient,
    McpServer,
    McpTool,
    as_utc,
    utcnow,
)
from work_bff.guard import audited, require_effect
from work_bff.mcp import builtin, websearch
from work_bff.mcp.directory import (
    CATALOGUE_MODE,
    blocked,
    catalogue_of,
    declared,
    proposed_access,
    slugify,
)
from work_bff.mcp.model import INTERNAL_ONLY, McpError, ToolInfo, class_rank, text_hash
from work_bff.mcp.net import is_internal_url
from work_bff.state import AppState, get_state

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/admin/mcp", tags=["mcp-admin"])
State = Annotated[AppState, Depends(get_state)]


async def current_admin(principal: CurrentPrincipal, state: State) -> Principal:
    if state.settings.admin_role not in principal.roles:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="missing_role")
    return principal


Admin = Annotated[Principal, Depends(current_admin)]
_BLOCKS: dict[str, CatalogueBlock] = {name: name for name in get_args(CatalogueBlock)}


# --- views ----------------------------------------------------------------------------------


def _tool_state(tool: McpTool, declared: frozenset[str] | None = None) -> str:
    """`declared`: the tools of the server's catalogue entry; None for a server added by hand."""
    if declared is not None and tool.name not in declared:
        return "undeclared"
    if not tool.enabled:
        return "new" if tool.fingerprint is None else "off"
    if tool.fingerprint != tool.seen_fingerprint:
        return "changed"
    return "offered"


def _tool_out(tool: McpTool, declared: frozenset[str] | None = None) -> AdminTool:
    # The approved text while the tool is approved and unchanged; otherwise what the server
    # sent last, for the review.
    state = _tool_state(tool, declared)
    seen = ToolInfo.from_wire(tool.seen) if tool.seen else None
    use_seen = seen is not None and state != "offered"
    source = seen if use_seen and seen else None
    return AdminTool(
        name=tool.name,
        title=source.title if source else tool.title,
        description=source.description if source else tool.description,
        input_schema=source.input_schema if source else tool.input_schema,
        output_schema=source.output_schema if source else tool.output_schema,
        annotations=source.annotations if source else tool.annotations,
        access=tool.access,  # type: ignore[arg-type]  # stored values are read|write
        enabled=tool.enabled,
        state=state,
        seen_at=as_utc(tool.seen_at),
    )


def _catalogue_out(server: McpServer) -> AdminCatalogue | None:
    entry = catalogue_of(server)
    if entry is None:
        return None
    return AdminCatalogue(
        entry=str(entry.get("entry") or ""),
        provider=str(entry.get("provider") or ""),
        version=str(entry.get("version") or ""),
        content_hash=str(entry.get("content_hash") or ""),
        blocked=_BLOCKS.get(blocked(server) or ""),
    )


async def _server_out(state: AppState, server: McpServer, *, with_tools: bool) -> AdminServer:
    mcp = service(state)
    config: dict[str, Any] = server.config or {}
    oauth = None
    if isinstance(config.get("oauth"), dict):
        data = config["oauth"]
        async with state.db.sessionmaker() as db:
            client = await db.get(McpOAuthClient, str(data.get("issuer") or ""))
        oauth = AdminOAuth(
            issuer=str(data.get("issuer") or ""),
            resource=str(data.get("resource") or ""),
            registration=client.kind if client else None,  # type: ignore[arg-type]
            client_id=client.client_id if client else None,
            cimd_supported=bool(data.get("cimd_supported")),
            dcr_supported=bool(data.get("registration_endpoint")),
            iss_supported=bool(data.get("iss_supported")),
            scopes_supported=[str(s) for s in data.get("scopes_supported") or []],
        )
    tools: list[AdminTool] = []
    if with_tools:
        names = declared(server)
        async with state.db.sessionmaker() as db:
            rows = await db.scalars(
                select(McpTool).where(McpTool.server_id == server.id).order_by(McpTool.name)
            )
            tools = [_tool_out(t, names) for t in rows]
    seen_instructions = str(config.get("seen_instructions") or "")
    approved_hash = server.instructions_hash
    return AdminServer(
        id=server.id,
        slug=server.slug,
        origin=server.origin,
        title=server.title,
        description=server.description,
        url=server.url,
        internal=server.internal,
        internal_host=is_internal_url(server.url, state.settings.mcp_internal_host_list),
        mode=server.mode,  # type: ignore[arg-type]
        mode_hint=server.mode_hint,  # type: ignore[arg-type]
        audience=server.audience,
        max_class=server.max_class,
        class_limit=websearch.class_limit(server, state.settings.web_search_server),
        state=server.state,
        health=server.health,
        health_detail=server.health_detail,
        checked_at=as_utc(server.checked_at) if server.checked_at else None,
        default_on=server.default_on,
        auto_pick=server.auto_pick,
        new_off=websearch.off_in_new(
            server, state.settings.web_search_server, state.settings.web_search_default
        ),
        access=server.access,  # type: ignore[arg-type]
        roles=list(server.roles or []),
        instructions_mode=server.instructions_mode,  # type: ignore[arg-type]
        instructions_text=server.instructions_text,
        seen_instructions=seen_instructions,
        instructions_changed=bool(approved_hash and approved_hash != text_hash(seen_instructions)),
        identity_headers=bool(config.get("identity_headers")),
        key_header=str(config.get("key_header") or "Authorization"),
        key_scheme=config.get("key_scheme") or "bearer",
        key_scope=config.get("key_scope") or "admin",
        admin_key_set=bool(server.secrets),
        scopes=[str(s) for s in config.get("scopes") or []],
        discovered=bool(config.get("discovered_at")),
        oauth=oauth,
        catalogue=_catalogue_out(server),
        connected=await mcp.credentials.count(server.id) if mcp.credentials else 0,
        approved_by=server.approved_by,
        approved_at=as_utc(server.approved_at) if server.approved_at else None,
        tools=tools,
        work_client=state.settings.oidc_client_id,
    )


async def _get(state: AppState, server_id: str) -> McpServer:
    server = await service(state).server(server_id)
    if server is None or builtin.is_builtin(server.id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    return server


# --- servers --------------------------------------------------------------------------------


@router.get("/servers", response_model=AdminServerList)
async def list_servers(_: Admin, state: State) -> AdminServerList:
    mcp = service(state)
    async with state.db.sessionmaker() as db:
        rows = list(await db.scalars(select(McpServer).order_by(McpServer.title)))
        open_requests = await db.scalar(
            select(func.count())
            .select_from(McpAccessRequest)
            .where(McpAccessRequest.state == "open")
        )
    return AdminServerList(
        items=[
            await _server_out(state, r, with_tools=False)
            for r in rows
            if not builtin.is_builtin(r.id)
        ],
        allow_external=state.settings.mcp_allow_external,
        credentials=mcp.credentials is not None,
        requests_open=int(open_requests or 0),
    )


@router.post(
    "/servers",
    response_model=AdminServer,
    status_code=status.HTTP_201_CREATED,
    dependencies=[audited("add_mcp_server", Effect.WRITE)],
)
async def create_server(body: ServerCreate, admin: Admin, state: State) -> AdminServer:
    """A server added by hand: on an internal host, or external when the operator allows it."""
    mcp = service(state)
    url = body.url.strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="url_invalid")
    internal = is_internal_url(url, state.settings.mcp_internal_host_list)
    if not internal:
        if not state.settings.mcp_allow_external:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="external_off")
        if parts.scheme != "https":
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="https_required")
    async with state.db.sessionmaker() as db, db.begin():
        taken = set(await db.scalars(select(McpServer.slug)))
        base = slugify(body.title)
        slug, n = base, 2
        while slug in taken:
            slug = f"{base[:27]}-{n}"
            n += 1
        server = McpServer(
            slug=slug,
            origin="manual",
            source_key=None,
            title=body.title.strip(),
            description=body.description.strip(),
            url=url,
            internal=internal,
            # External servers start with their own sign-in; internal ones without a token.
            mode="none" if internal else "oauth",
            mode_hint="none" if internal else "oauth",
            # Data leaves the installation: `internal` unless the administrator decides (D24).
            max_class="internal",
            instructions_mode="use" if internal else "ignore",
            state="new",
            config={},
        )
        db.add(server)
    logger.info("MCP server added by %s: %s", admin.sub, server.slug)
    await mcp.probe(server.id)
    return await _server_out(state, await _get(state, server.id), with_tools=True)


@router.get("/servers/{server_id}", response_model=AdminServer)
async def get_server(server_id: str, _: Admin, state: State) -> AdminServer:
    return await _server_out(state, await _get(state, server_id), with_tools=True)


@router.patch(
    "/servers/{server_id}",
    response_model=AdminServer,
    dependencies=[
        audited("change_mcp_server", Effect.WRITE, object_type="mcp_server", param="server_id")
    ],
)
async def patch_server(
    server_id: str, body: ServerPatch, admin: Admin, state: State
) -> AdminServer:
    mcp = service(state)
    current = await _get(state, server_id)
    if current.source_key and (
        body.mode not in (None, CATALOGUE_MODE)
        or (body.audience is not None and body.audience.strip() != current.audience)
    ):
        # A catalogue entry is reached with its own audience by token exchange; `forward` and
        # the other modes stay for servers added by hand.
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="from_directory")
    mode = body.mode or current.mode
    internal_host = is_internal_url(current.url, state.settings.mcp_internal_host_list)
    if mode in INTERNAL_ONLY and not (current.internal and internal_host):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="not_internal")
    if body.identity_headers and not (current.internal and internal_host):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="not_internal")
    if mode == "exchange" and not (body.audience or current.audience):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="audience_missing")
    if mode in ("oauth", "key") and mcp.credentials is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="credentials_off")
    limit = websearch.class_limit(current, state.settings.web_search_server)
    if limit and body.max_class and class_rank(body.max_class) > class_rank(limit):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="above_catalogue_class")
    async with state.db.sessionmaker() as db, db.begin():
        server = await db.get(McpServer, server_id)
        if server is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
        config = dict(server.config or {})
        for name in (
            "title",
            "description",
            "audience",
            "max_class",
            "access",
            "default_on",
            "auto_pick",
        ):
            value = getattr(body, name)
            if value is not None:
                setattr(server, name, value.strip() if isinstance(value, str) else value)
        if body.mode is not None:
            server.mode = body.mode
        if body.roles is not None:
            server.roles = sorted({r.strip() for r in body.roles if r.strip()})
        if body.instructions_mode is not None:
            server.instructions_mode = body.instructions_mode
        if body.instructions_text is not None:
            server.instructions_text = body.instructions_text
        for name in ("identity_headers", "key_header", "key_scheme", "key_scope", "scopes"):
            value = getattr(body, name)
            if value is not None:
                config[name] = value
        server.config = config
        server.updated_at = utcnow()
    logger.info("MCP server %s changed by %s", current.slug, admin.sub)
    mcp.changed()
    return await _server_out(state, await _get(state, server_id), with_tools=True)


@router.post("/servers/{server_id}/probe", response_model=AdminServer)
async def probe_server(server_id: str, _: Admin, state: State) -> AdminServer:
    await service(state).probe(server_id)
    return await _server_out(state, await _get(state, server_id), with_tools=True)


@router.post("/servers/{server_id}/discover", response_model=AdminServer)
async def discover(server_id: str, admin: Admin, state: State) -> AdminServer:
    """Lists the tools as the administrator, for the approval (§8.3)."""
    mcp = service(state)
    server = await _get(state, server_id)
    try:
        await mcp.discover(admin, server)
    except McpError as exc:
        raise mcp_error(exc) from exc
    return await _server_out(state, await _get(state, server_id), with_tools=True)


@router.post("/servers/{server_id}/sign-in/discover", response_model=AdminServer)
async def discover_sign_in(server_id: str, _: Admin, state: State) -> AdminServer:
    mcp = service(state)
    server = await _get(state, server_id)
    try:
        await mcp.discover_sign_in(server)
    except McpError as exc:
        raise mcp_error(exc) from exc
    return await _server_out(state, await _get(state, server_id), with_tools=True)


@router.post(
    "/servers/{server_id}/sign-in/register",
    response_model=AdminServer,
    dependencies=[
        audited("register_mcp_sign_in", Effect.WRITE, object_type="mcp_server", param="server_id")
    ],
)
async def register(server_id: str, body: RegisterIn, admin: Admin, state: State) -> AdminServer:
    mcp = service(state)
    server = await _get(state, server_id)
    try:
        registration = await mcp.register(
            server, kind=body.kind, client_id=body.client_id, client_secret=body.client_secret
        )
    except McpError as exc:
        raise mcp_error(exc) from exc
    logger.info("MCP server %s registered (%s) by %s", server.slug, registration.kind, admin.sub)
    return await _server_out(state, await _get(state, server_id), with_tools=True)


@router.put(
    "/servers/{server_id}/key",
    status_code=204,
    dependencies=[
        audited("set_mcp_server_key", Effect.WRITE, object_type="mcp_server", param="server_id")
    ],
)
async def put_admin_key(server_id: str, body: KeyIn, admin: Admin, state: State) -> Response:
    mcp = service(state)
    if mcp.box is None:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="credentials_off")
    async with state.db.sessionmaker() as db, db.begin():
        server = await db.get(McpServer, server_id)
        if server is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
        server.secrets = mcp.box.encrypt_json({"key": body.key})
    logger.info("MCP server key replaced by %s", admin.sub)
    mcp.changed()
    return Response(status_code=204)


@router.post(
    "/servers/{server_id}/approve",
    response_model=AdminServer,
    dependencies=[
        audited("approve_mcp_server", Effect.WRITE, object_type="mcp_server", param="server_id")
    ],
)
async def approve(
    server_id: str, admin: Admin, state: State, body: ApproveIn | None = None
) -> AdminServer:
    """Approves the server as it was last listed; its instructions are pinned (D27).

    A server without known tools is listed first, as the administrator. When that
    fails (no sign-in at the provider yet, no pairing for the audience, ...), the server is
    approved without known tools: the model sees none of them, the answer names the failure,
    and the empty instructions are pinned, so the first listing that brings instructions sends
    the server back to review. With `read_tools`, every new tool proposed as reading is approved
    in the same step, and the approval of the tools leaves an audit row of its own."""
    options = body or ApproveIn()
    tools_approval = (
        await require_effect(state, admin, "approve_mcp_tools", Effect.WRITE)
        if options.read_tools
        else None
    )
    enabled: list[str] = []
    mcp = service(state)
    current = await _get(state, server_id)
    if current.state == "removed":
        raise HTTPException(status.HTTP_409_CONFLICT, detail="server_removed")
    discovery_error: str | None = None
    async with state.db.sessionmaker() as db:
        known = await db.scalar(
            select(func.count()).select_from(McpTool).where(McpTool.server_id == server_id)
        )
    if not (current.config or {}).get("discovered_at") or not known:
        try:
            await mcp.discover(admin, current)
        except McpError as exc:
            discovery_error = exc.code
            logger.info("MCP server %s: tools not listed on approval (%s)", current.slug, exc.code)
    names = declared(current)
    async with state.db.sessionmaker() as db, db.begin():
        server = await db.get(McpServer, server_id)
        if server is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
        if server.state == "removed":
            raise HTTPException(status.HTTP_409_CONFLICT, detail="server_removed")
        now = utcnow()
        config = dict(server.config or {})
        seen = str(config.get("seen_instructions") or "")
        config["approved_instructions"] = seen
        server.config = config
        server.instructions_hash = text_hash(seen)
        server.state = "approved"
        server.approved_by = admin.sub
        server.approved_at = now
        server.updated_at = now
        if options.default_on is not None:
            server.default_on = options.default_on
        if options.read_tools:
            for tool in await db.scalars(select(McpTool).where(McpTool.server_id == server_id)):
                # Reading as stored and as proposed for what the server sent last: the entry's
                # operations may have changed since the tool was first listed.
                if (
                    _tool_state(tool, names) == "new"
                    and tool.access == "read"
                    and tool.seen
                    and proposed_access(server, ToolInfo.from_wire(tool.seen)) == "read"
                ):
                    _enable(tool, admin.sub, now)
                    enabled.append(tool.name)
    logger.info("MCP server %s approved by %s", server.slug, admin.sub)
    if tools_approval is not None and enabled:
        logger.info("MCP server %s: %d reading tools approved", server.slug, len(enabled))
        await state.audit.record_alone(
            operation_event(
                tools_approval.principal,
                tools_approval.request,
                object_ref={"type": "mcp_server", "id": server_id},
            ),
            state.db.sessionmaker,
        )
    mcp.changed()
    await mcp.probe(server_id)
    out = await _server_out(state, await _get(state, server_id), with_tools=True)
    out.discovery_error = discovery_error
    return out


async def _set_state(state: AppState, server_id: str, new: str, allowed: tuple[str, ...]) -> None:
    async with state.db.sessionmaker() as db, db.begin():
        server = await db.get(McpServer, server_id)
        if server is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
        if server.state not in allowed:
            raise HTTPException(status.HTTP_409_CONFLICT, detail="state_conflict")
        server.state = new
        server.updated_at = utcnow()
    service(state).changed()


@router.post(
    "/servers/{server_id}/pause",
    response_model=AdminServer,
    dependencies=[
        audited("pause_mcp_server", Effect.WRITE, object_type="mcp_server", param="server_id")
    ],
)
async def pause(server_id: str, admin: Admin, state: State) -> AdminServer:
    """The kill switch: gone from every menu with the next turn (§8.1)."""
    await _set_state(state, server_id, "paused", ("approved",))
    logger.info("MCP server %s paused by %s", server_id, admin.sub)
    return await _server_out(state, await _get(state, server_id), with_tools=True)


@router.post(
    "/servers/{server_id}/resume",
    response_model=AdminServer,
    dependencies=[
        audited("resume_mcp_server", Effect.WRITE, object_type="mcp_server", param="server_id")
    ],
)
async def resume(server_id: str, admin: Admin, state: State) -> AdminServer:
    await _set_state(state, server_id, "approved", ("paused",))
    logger.info("MCP server %s resumed by %s", server_id, admin.sub)
    return await _server_out(state, await _get(state, server_id), with_tools=True)


@router.delete(
    "/servers/{server_id}/connections",
    status_code=204,
    dependencies=[
        audited("disconnect_mcp_server", Effect.DELETE, object_type="mcp_server", param="server_id")
    ],
)
async def disconnect_all(server_id: str, admin: Admin, state: State) -> Response:
    mcp = service(state)
    await _get(state, server_id)
    removed = await mcp.credentials.delete_server(server_id) if mcp.credentials else 0
    logger.info("MCP server %s: %d connections removed by %s", server_id, removed, admin.sub)
    mcp.changed()
    return Response(status_code=204)


@router.delete(
    "/servers/{server_id}",
    status_code=204,
    dependencies=[
        audited("remove_mcp_server", Effect.DELETE, object_type="mcp_server", param="server_id")
    ],
)
async def remove(server_id: str, admin: Admin, state: State) -> Response:
    """Only servers added by hand; servers of the directory follow their source."""
    mcp = service(state)
    server = await _get(state, server_id)
    if server.source_key:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="from_directory")
    async with state.db.sessionmaker() as db, db.begin():
        row = await db.get(McpServer, server_id)
        if row is not None:
            await db.delete(row)
    logger.info("MCP server %s removed by %s", server.slug, admin.sub)
    mcp.changed()
    return Response(status_code=204)


# --- tools ----------------------------------------------------------------------------------


def _enable(tool: McpTool, sub: str, now: datetime) -> None:
    """Approves the tool as it was last listed: the model gets exactly this text (§8.3)."""
    info = ToolInfo.from_wire(tool.seen)
    tool.title = info.title
    tool.description = info.description
    tool.input_schema = info.input_schema
    tool.output_schema = info.output_schema
    tool.annotations = info.annotations
    tool.fingerprint = tool.seen_fingerprint
    tool.enabled = True
    tool.approved_by = sub
    tool.approved_at = now


@router.patch(
    "/servers/{server_id}/tools",
    response_model=AdminServer,
    dependencies=[
        audited("approve_mcp_tools", Effect.WRITE, object_type="mcp_server", param="server_id")
    ],
)
async def patch_tools(server_id: str, body: ToolPatches, admin: Admin, state: State) -> AdminServer:
    """Approves tools as they were last listed: the model gets exactly this text (§8.3)."""
    mcp = service(state)
    await _get(state, server_id)
    now = utcnow()
    async with state.db.sessionmaker() as db, db.begin():
        tools = {
            t.name: t
            for t in await db.scalars(select(McpTool).where(McpTool.server_id == server_id))
        }
        for item in body.items:
            tool = tools.get(item.name)
            if tool is None:
                raise HTTPException(status.HTTP_404_NOT_FOUND, detail="tool_not_found")
            if item.access is not None:
                tool.access = item.access
            if item.enabled is True:
                _enable(tool, admin.sub, now)
            elif item.enabled is False:
                tool.enabled = False
    logger.info("MCP tools of %s changed by %s", server_id, admin.sub)
    mcp.changed()
    return await _server_out(state, await _get(state, server_id), with_tools=True)


# --- requests from people -------------------------------------------------------------------


@router.get("/requests", response_model=AccessRequestList)
async def list_requests(_: Admin, state: State) -> AccessRequestList:
    async with state.db.sessionmaker() as db:
        rows = await db.execute(
            select(McpAccessRequest, McpServer.title)
            .join(McpServer, McpServer.id == McpAccessRequest.server_id)
            .where(McpAccessRequest.state == "open")
            .order_by(McpAccessRequest.created_at)
        )
        items = [
            AccessRequestOut(
                id=r.id,
                server_id=r.server_id,
                server_title=title,
                sub=r.sub,
                name=r.name,
                reason=r.reason,
                state=r.state,
                created_at=as_utc(r.created_at),
            )
            for r, title in rows.all()
        ]
    return AccessRequestList(items=items)


@router.post(
    "/requests/{request_id}",
    status_code=204,
    dependencies=[
        audited(
            "decide_mcp_access_request",
            Effect.WRITE,
            object_type="mcp_access_request",
            param="request_id",
        )
    ],
)
async def decide_request(
    request_id: str, body: RequestDecision, admin: Admin, state: State
) -> Response:
    async with state.db.sessionmaker() as db, db.begin():
        request = await db.get(McpAccessRequest, request_id)
        if request is None or request.state != "open":
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
        request.state = "granted" if body.decision == "grant" else "declined"
        request.decided_by = admin.sub
        request.decided_at = utcnow()
        if body.decision == "grant":
            exists = await db.get(McpAccessGrant, (request.server_id, request.sub))
            if exists is None:
                db.add(
                    McpAccessGrant(
                        server_id=request.server_id, sub=request.sub, granted_by=admin.sub
                    )
                )
    logger.info("MCP access request %s: %s by %s", request_id, body.decision, admin.sub)
    service(state).changed()
    return Response(status_code=204)
