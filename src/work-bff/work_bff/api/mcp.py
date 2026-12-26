"""MCP servers for people (concept W2 §10, §11.3): the servers they may use, the selection per
conversation, their own defaults, sign-in at providers and personal keys."""

from __future__ import annotations

import logging
import secrets
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import delete, select, update

from work_bff.api.mcp_schemas import (
    AccessRequestIn,
    ConnectionList,
    ConnectionOut,
    ConnectStart,
    Defaults,
    KeyIn,
    McpServerList,
    McpServerOut,
    McpToolBrief,
    Selection,
    SelectionItem,
)
from work_bff.auth.deps import CurrentPrincipal
from work_bff.auth.sessions import Principal
from work_bff.correlation import request_correlation_id
from work_bff.db import Conversation, McpAccessRequest, McpPersonDefault, McpServer
from work_bff.erasure import journaled
from work_bff.erasure.person import object_ref
from work_bff.errors import Path, Source, WorkError, translate
from work_bff.mcp import builtin, websearch
from work_bff.mcp.model import McpError
from work_bff.mcp.service import McpService
from work_bff.state import AppState, get_state

logger = logging.getLogger(__name__)
router = APIRouter(tags=["mcp"])
State = Annotated[AppState, Depends(get_state)]

_OAUTH_TTL = 600


def service(state: AppState) -> McpService:
    if state.mcp is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="mcp_off")
    return state.mcp


def is_admin(state: AppState, principal: Principal) -> bool:
    return state.settings.admin_role in principal.roles


async def usable_server(state: AppState, principal: Principal, server_id: str) -> McpServer:
    """An approved server the person may use; administrators also reach servers that are not
    approved yet, for the test sign-in (§11.1)."""
    mcp = service(state)
    server = await mcp.server(server_id)
    if server is None or server.state == "removed" or builtin.is_builtin(server.id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    if is_admin(state, principal):
        return server
    granted, _ = await mcp.granted(principal.sub)
    if not mcp.offered(server) or not mcp.allowed(server, principal.roles, granted):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    return server


def mcp_error(exc: McpError) -> WorkError:
    """An integration's failure as an answer. A token the integration refused is a 403
    (WORK-MCP-102), never a 401: work-web reads a 401 as the end of the workplace's session."""
    return WorkError.of(Source.MCP, exc.code, detail=exc.detail, status=exc.status)


# --- servers ----------------------------------------------------------------------------------


@router.get("/api/v1/mcp/servers", response_model=McpServerList)
async def list_servers(
    principal: CurrentPrincipal, state: State, refresh: bool = False
) -> McpServerList:
    mcp = service(state)
    people = await mcp.person_servers(principal, refresh=refresh)
    own = await mcp.defaults(principal)
    entry, default = state.settings.web_search_server, state.settings.web_search_default
    off = {p.server.id for p in people if websearch.off_in_new(p.server, entry, default)}
    items = [
        McpServerOut(
            id=p.server.id,
            title=p.server.title,
            description=p.server.description,
            external=not p.server.internal,
            mode=p.server.mode,  # type: ignore[arg-type]  # stored values are mode names
            max_class=p.server.max_class,
            state=p.state,
            detail=p.detail,
            # The start page builds its selection from these two.
            default_on=p.server.default_on and p.server.id not in off,
            personal_default=None if p.server.id in off else own.get(p.server.id),
            web_search=websearch.is_search(p.server, entry),
            new_off=p.server.id in off,
            auto_pick=state.settings.tool_choice == "on"
            and p.server.auto_pick
            and not builtin.is_builtin(p.server.id),
            key_scope=(p.server.config or {}).get("key_scope", "admin")
            if p.server.mode == "key"
            else None,
            tools=[
                McpToolBrief(
                    name=t.name,
                    title=t.title,
                    access=t.access,  # type: ignore[arg-type]  # stored values are access names
                    max_class=t.input_class or t.max_class,
                )
                for t in p.tools
            ],
        )
        for p in people
    ]
    return McpServerList(
        items=items,
        max_tools=state.settings.mcp_max_tools,
        warn_tools=state.settings.mcp_warn_tools,
    )


@router.post("/api/v1/mcp/servers/{server_id}/access-request", status_code=204)
async def request_access(
    server_id: str, body: AccessRequestIn, principal: CurrentPrincipal, state: State
) -> Response:
    mcp = service(state)
    server = await mcp.server(server_id)
    if server is None or not mcp.offered(server) or server.access != "request":
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    async with state.db.sessionmaker() as db, db.begin():
        open_request = await db.scalar(
            select(McpAccessRequest).where(
                McpAccessRequest.server_id == server_id,
                McpAccessRequest.sub == principal.sub,
                McpAccessRequest.state == "open",
            )
        )
        if open_request is None:
            db.add(
                McpAccessRequest(
                    server_id=server_id,
                    sub=principal.sub,
                    name=principal.name,
                    reason=body.reason.strip(),
                )
            )
    return Response(status_code=204)


# --- selection per conversation ---------------------------------------------------------------


async def _own_conversation(
    state: AppState, principal: Principal, conversation_id: str
) -> Conversation:
    async with state.db.sessionmaker() as db:
        found = await db.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id, Conversation.owner == principal.sub
            )
        )
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    return found


@router.get("/api/v1/conversations/{conversation_id}/servers", response_model=Selection)
async def get_selection(
    conversation_id: str, principal: CurrentPrincipal, state: State
) -> Selection:
    mcp = service(state)
    conversation = await _own_conversation(state, principal, conversation_id)
    chosen = await mcp.selection(conversation_id)
    return Selection(
        items=[SelectionItem(server_id=k, tools=v) for k, v in chosen.items()],
        auto=conversation.tools_auto and state.settings.tool_choice == "on",
    )


async def checked_selection(
    state: AppState, principal: Principal, items: list[SelectionItem]
) -> dict[str, list[str] | None]:
    """A selection the person may make: servers they may use, known tools, within the limit.
    A server that refuses the person is left out: an earlier selection may still hold it, and
    the person cannot see it to take it out."""
    mcp = service(state)
    people = {p.server.id: p for p in await mcp.person_servers(principal, refused=True)}
    chosen: dict[str, list[str] | None] = {}
    count = 0
    for item in items:
        person_server = people.get(item.server_id)
        if person_server is not None and person_server.refused:
            continue
        if person_server is None or person_server.state in ("request", "requested"):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="server_not_allowed")
        names = {t.name for t in person_server.tools}
        tools = [t for t in item.tools if t in names] if item.tools is not None else None
        count += len(tools) if tools is not None else len(names)
        chosen[item.server_id] = tools
    if count > state.settings.mcp_max_tools:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="too_many_tools")
    return chosen


@router.put("/api/v1/conversations/{conversation_id}/servers", response_model=Selection)
async def put_selection(
    conversation_id: str, body: Selection, principal: CurrentPrincipal, state: State
) -> Selection:
    mcp = service(state)
    await _own_conversation(state, principal, conversation_id)
    chosen = await checked_selection(state, principal, body.items)
    await mcp.set_selection(conversation_id, chosen)
    auto = body.auto and state.settings.tool_choice == "on"
    async with state.db.sessionmaker() as db, db.begin():
        # Without touching `updated_at`: switching tools is no activity of the conversation.
        await db.execute(
            update(Conversation)
            .where(Conversation.id == conversation_id)
            .values(
                tools_auto=auto,
                # Without the choice it is the person's own selection, for good.
                tools_own=Conversation.tools_own if body.auto else True,
                updated_at=Conversation.updated_at,
            )
        )
    # The file search may have been switched on: its vectors are made then.
    state.indexer.wake()
    return Selection(
        items=[SelectionItem(server_id=k, tools=v) for k, v in chosen.items()], auto=auto
    )


# --- the person's own defaults ----------------------------------------------------------------


@router.put("/api/v1/me/mcp-defaults", response_model=Defaults)
async def put_defaults(body: Defaults, principal: CurrentPrincipal, state: State) -> Defaults:
    mcp = service(state)
    people = await mcp.person_servers(principal)
    allowed = {p.server.id for p in people}
    # A choice the installation overrules is neither stored nor cleared.
    fixed = {
        p.server.id
        for p in people
        if websearch.off_in_new(
            p.server, state.settings.web_search_server, state.settings.web_search_default
        )
    }
    async with state.db.sessionmaker() as db, db.begin():
        for server_id, on in body.items.items():
            if server_id in fixed:
                continue
            await db.execute(
                delete(McpPersonDefault).where(
                    McpPersonDefault.sub == principal.sub, McpPersonDefault.server_id == server_id
                )
            )
            if on is not None and server_id in allowed:
                db.add(McpPersonDefault(sub=principal.sub, server_id=server_id, on=on))
    return Defaults(items=dict(await mcp.defaults(principal)))


# --- connections: sign-in at providers and personal keys --------------------------------------


@router.get("/api/v1/mcp/connections", response_model=ConnectionList)
async def connections(principal: CurrentPrincipal, state: State) -> ConnectionList:
    mcp = service(state)
    if mcp.credentials is None:
        return ConnectionList(items=[])
    items = []
    for credential in await mcp.credentials.list_for(principal.sub):
        server = await mcp.server(credential.server_id)
        if server is None:
            continue
        items.append(
            ConnectionOut(
                server_id=server.id,
                title=server.title,
                kind=credential.kind,  # type: ignore[arg-type]  # stored values are oauth|key
                account=credential.account,
                scopes=credential.scopes,
                connected_at=credential.connected_at,
                last_used_at=credential.last_used_at,
            )
        )
    return ConnectionList(items=items)


@router.post("/api/v1/mcp/servers/{server_id}/connect", response_model=ConnectStart)
async def connect(
    server_id: str, principal: CurrentPrincipal, state: State, response: Response
) -> ConnectStart:
    """Starts the sign-in at the server's provider; the browser opens the returned address."""
    mcp = service(state)
    server = await usable_server(state, principal, server_id)
    try:
        authorization = await mcp.start_sign_in(principal, server)
    except McpError as exc:
        raise mcp_error(exc) from exc
    pending = state.crypto.encrypt_json(
        {
            "state": authorization.state,
            "verifier": authorization.code_verifier,
            "server": server.id,
            # Bound to this browser session: a code from someone else's sign-in is refused.
            "session": principal.session_id_hash,
        }
    )
    response.set_cookie(
        state.settings.mcp_oauth_cookie_name,
        pending,
        max_age=_OAUTH_TTL,
        path="/",
        secure=state.settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )
    return ConnectStart(url=authorization.url)


@router.get("/api/v1/mcp/oauth/callback", include_in_schema=False)
async def callback(
    request: Request,
    state: State,
    code: str | None = None,
    error: str | None = None,
    iss: str | None = None,
) -> Response:
    settings = state.settings
    cookie = settings.mcp_oauth_cookie_name
    raw = request.cookies.get(cookie)
    pending = state.crypto.decrypt_json(raw, ttl=_OAUTH_TTL) if raw else None
    server_id = str((pending or {}).get("server") or "")

    def back(result: str) -> Response:
        target = f"/verbindung?result={quote(result)}&server={quote(server_id)}"
        if result != "connected":
            # A failure travels as its envelope code with the correlation id of this request.
            target += f"&ref={quote(request_correlation_id(request))}"
        response = RedirectResponse(target, status_code=303)
        response.delete_cookie(cookie, path="/")
        return response

    def not_completed(reason: str) -> Response:
        logger.info(
            "MCP sign-in not completed: %s correlation_id=%s",
            reason,
            request_correlation_id(request),
        )
        return back(translate(Source.HTTP, reason).code)

    principal = await state.sessions.resolve(request.cookies.get(settings.session_cookie_name))
    if principal is None:
        return RedirectResponse("/auth/login?next=/verbindung", status_code=303)
    if state.mcp is None or settings.user_role not in principal.roles:
        return not_completed("unavailable")
    if error:
        logger.info("MCP sign-in returned error=%s", error)
        return not_completed("cancelled")
    returned_state = request.query_params.get("state")
    if not pending or not code or not returned_state:
        return not_completed("expired")
    if not secrets.compare_digest(str(pending.get("state", "")), returned_state):
        return not_completed("invalid")
    if not secrets.compare_digest(str(pending.get("session", "")), principal.session_id_hash):
        return not_completed("invalid")
    try:
        # The server comes from the pending sign-in, never from the request (W2 T19).
        server = await usable_server(state, principal, server_id)
        await state.mcp.finish_sign_in(
            principal, server, code=code, verifier=str(pending.get("verifier", "")), iss=iss
        )
    except HTTPException:
        return not_completed("unavailable")
    except McpError as exc:
        logger.info(
            "MCP server could not be connected: %s %s correlation_id=%s",
            exc.code,
            exc.detail,
            request_correlation_id(request),
        )
        return back(translate(Source.MCP, exc.code, Path.CALLBACK).code)
    return back("connected")


@router.delete("/api/v1/mcp/servers/{server_id}/connection", status_code=204)
async def disconnect(
    server_id: str, principal: CurrentPrincipal, state: State, request: Request
) -> Response:
    mcp = service(state)
    server = await mcp.server(server_id)
    if server is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    journal_seq = await _journal_sign_out(state, mcp, principal, server.id, request)
    if not await mcp.disconnect(principal.sub, server, journal_seq=journal_seq):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    return Response(status_code=204)


async def _journal_sign_out(
    state: AppState, mcp: McpService, principal: Principal, server_id: str, request: Request
) -> int | None:
    """The journal line of a sign-out from a tool, if the person is signed in there."""
    if mcp.credentials is None or await mcp.credentials.get(principal.sub, server_id) is None:
        return None
    return await journaled(
        state.erasure,
        object_ref("tool_sign_in", server_id),
        principal.sub,
        correlation_id=request_correlation_id(request),
    )


@router.put("/api/v1/mcp/servers/{server_id}/key", status_code=204)
async def put_key(
    server_id: str, body: KeyIn, principal: CurrentPrincipal, state: State
) -> Response:
    mcp = service(state)
    server = await usable_server(state, principal, server_id)
    if server.mode != "key" or (server.config or {}).get("key_scope") != "personal":
        raise HTTPException(status.HTTP_409_CONFLICT, detail="no_personal_key")
    if mcp.credentials is None:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="credentials_off")
    await mcp.credentials.put(principal.sub, server.id, kind="key", secrets={"key": body.key})
    mcp.forget(principal.sub, server.id)
    return Response(status_code=204)


@router.delete("/api/v1/mcp/servers/{server_id}/key", status_code=204)
async def delete_key(
    server_id: str, principal: CurrentPrincipal, state: State, request: Request
) -> Response:
    mcp = service(state)
    journal_seq = await _journal_sign_out(state, mcp, principal, server_id, request)
    if mcp.credentials is None or not await mcp.credentials.delete(
        principal.sub, server_id, journal_seq=journal_seq
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    mcp.forget(principal.sub, server_id)
    return Response(status_code=204)


# --- Client ID Metadata Document --------------------------------------------------------------


@router.get("/oauth/client-metadata.json", include_in_schema=False)
async def client_metadata(state: State) -> JSONResponse:
    """papaia-work as an OAuth client, for providers that read Client ID Metadata Documents."""
    mcp = service(state)
    return JSONResponse(mcp.oauth_document(), headers={"Cache-Control": "public, max-age=3600"})
