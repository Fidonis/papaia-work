"""A small MCP client over streamable HTTP.

It speaks the revisions 2025-11-25, 2025-06-18 and 2025-03-26, which the servers of the suite
(FastMCP) and the external servers in use answer: `initialize`, then requests carrying
`Mcp-Session-Id` and `MCP-Protocol-Version`. A session lives for one piece of work (listing
the tools, or one tool call) and is closed afterwards; nothing is kept open between requests.

Answers come as JSON or as a server-sent event stream; both are read up to a byte limit. The
client declares no capabilities, so servers do not send it requests of their own (sampling,
elicitation); requests and notifications that arrive anyway are ignored.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx
from papaia_kit.errors import is_well_formed_code

from work_bff import __version__
from work_bff.mcp.model import McpAuthRequired, McpError, ServerInfo, ToolInfo, ToolResult

logger = logging.getLogger(__name__)

PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
_MAX_TOOL_PAGES = 20
_MAX_TOOLS = 500
# An `error.v1` envelope is a few hundred bytes; no more of a refusal is read.
_MAX_REFUSAL = 16 * 1024
# Name of the pagination parameter of tools/list in the MCP specification.
_PAGE_PARAM = "cursor"


class McpSession:
    def __init__(
        self,
        http: httpx.AsyncClient,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        timeout: float = 10.0,
        max_bytes: int = 256 * 1024,
    ) -> None:
        self._http = http
        self._url = url
        self._headers = dict(headers or {})
        self._timeout = timeout
        self._max_bytes = max_bytes
        self._session_id: str | None = None
        self._protocol: str | None = None
        self._next_id = 1
        self.info: ServerInfo | None = None

    async def __aenter__(self) -> McpSession:
        await self.open()
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.close()

    # --- lifecycle --------------------------------------------------------------------------

    async def open(self) -> ServerInfo:
        result = await self._request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSIONS[0],
                "capabilities": {},
                "clientInfo": {"name": "papaia-work", "version": __version__},
            },
        )
        version = str(result.get("protocolVersion") or "")
        if version not in PROTOCOL_VERSIONS:
            raise McpError("protocol_unsupported", version or "no version")
        self._protocol = version
        server = result.get("serverInfo") if isinstance(result.get("serverInfo"), dict) else {}
        self.info = ServerInfo(
            protocol_version=version,
            name=str((server or {}).get("name") or ""),
            version=str((server or {}).get("version") or ""),
            instructions=str(result.get("instructions") or ""),
        )
        await self._notify("notifications/initialized")
        return self.info

    async def close(self) -> None:
        if not self._session_id:
            return
        try:
            await self._http.delete(self._url, headers=self._base_headers(), timeout=5.0)
        except httpx.HTTPError:
            pass  # the server drops idle sessions on its own
        self._session_id = None

    # --- requests ---------------------------------------------------------------------------

    async def list_tools(self) -> list[ToolInfo]:
        tools: list[ToolInfo] = []
        page: str | None = None
        for _ in range(_MAX_TOOL_PAGES):
            params: dict[str, Any] = {_PAGE_PARAM: page} if page else {}
            result = await self._request("tools/list", params)
            for item in result.get("tools") or []:
                if isinstance(item, dict) and item.get("name"):
                    tools.append(ToolInfo.from_wire(item))
            page = result.get("nextCursor") or None
            if not page or len(tools) >= _MAX_TOOLS:
                break
        return tools[:_MAX_TOOLS]

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        seconds: float | None = None,
        meta: dict[str, str] | None = None,
    ) -> ToolResult:
        """`meta` goes into the request's `_meta` (the correlation id for internal servers)."""
        params: dict[str, Any] = {"name": name, "arguments": arguments}
        if meta:
            params["_meta"] = dict(meta)
        result = await self._request("tools/call", params, seconds=seconds)
        content = [c for c in result.get("content") or [] if isinstance(c, dict)]
        structured = result.get("structuredContent")
        meta = result.get("_meta") if isinstance(result.get("_meta"), dict) else {}
        data_class = (meta or {}).get("papaia/data_class")
        return ToolResult(
            content=content,
            structured=structured if isinstance(structured, dict) else None,
            is_error=bool(result.get("isError")),
            data_class=str(data_class) if isinstance(data_class, str) else None,
        )

    # --- transport --------------------------------------------------------------------------

    def _base_headers(self) -> dict[str, str]:
        headers = {**self._headers, "Accept": "application/json, text/event-stream"}
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        if self._protocol:
            headers["MCP-Protocol-Version"] = self._protocol
        return headers

    async def _notify(self, method: str) -> None:
        body = {"jsonrpc": "2.0", "method": method}
        try:
            response = await self._http.post(
                self._url, json=body, headers=self._base_headers(), timeout=self._timeout
            )
        except httpx.HTTPError as exc:
            raise McpError("unreachable", type(exc).__name__) from exc
        await response.aclose()
        if response.status_code >= 400 and response.status_code != 405:
            raise McpError("server_error", f"{method}: {response.status_code}")

    async def _request(
        self, method: str, params: dict[str, Any], *, seconds: float | None = None
    ) -> dict[str, Any]:
        request_id = self._next_id
        self._next_id += 1
        body = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        try:
            async with self._http.stream(
                "POST",
                self._url,
                json=body,
                headers=self._base_headers(),
                timeout=seconds or self._timeout,
            ) as response:
                if response.status_code >= 400:
                    raise await self._refused(response, method)
                session_id = response.headers.get("mcp-session-id")
                if session_id and method == "initialize":
                    self._session_id = session_id
                kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
                if kind == "text/event-stream":
                    message = await self._from_stream(response, request_id)
                else:
                    message = json.loads(await self._read(response))
        except httpx.TimeoutException as exc:
            raise McpError("timeout", method, 504) from exc
        except httpx.HTTPError as exc:
            raise McpError("unreachable", type(exc).__name__) from exc
        except ValueError as exc:
            raise McpError("protocol_error", f"{method}: answer is not JSON") from exc
        return _result(message, request_id, method)

    async def _refused(self, response: httpx.Response, method: str) -> McpError:
        envelope = await _refusal_code(response)
        if response.status_code == 401:
            challenge = response.headers.get("www-authenticate", "")
            return McpAuthRequired(challenge, envelope=envelope)
        if response.status_code == 403:
            return McpError("forbidden", method, 403, envelope=envelope)
        if response.status_code == 404 and self._session_id:
            return McpError("session_expired", method)
        detail = f"{method}: {response.status_code}"
        return McpError("server_error", detail, envelope=envelope)

    async def _read(self, response: httpx.Response) -> bytes:
        data = bytearray()
        async for chunk in response.aiter_bytes():
            data.extend(chunk)
            if len(data) > self._max_bytes:
                raise McpError("result_too_large", f"more than {self._max_bytes} bytes")
        return bytes(data)

    async def _from_stream(self, response: httpx.Response, request_id: int) -> Any:
        size = 0
        data: list[str] = []
        async for line in response.aiter_lines():
            size += len(line) + 1
            if size > self._max_bytes:
                raise McpError("result_too_large", f"more than {self._max_bytes} bytes")
            if line.startswith("data:"):
                data.append(line[5:].lstrip(" "))
                continue
            if line.strip() or not data:
                continue  # comments, event names, ids; or an empty line between events
            raw = "\n".join(data)
            data = []
            try:
                message = json.loads(raw)
            except ValueError:
                continue
            if (
                isinstance(message, dict)
                and message.get("id") == request_id
                and ("result" in message or "error" in message)
            ):
                return message
        if data:
            message = json.loads("\n".join(data))
            if isinstance(message, dict) and message.get("id") == request_id:
                return message
        raise McpError("protocol_error", "stream ended without an answer")


async def _refusal_code(response: httpx.Response) -> str:
    """The code of the `error.v1` envelope an HTTP refusal carries; empty without one. Nothing
    else of the body is used: it is the server's text."""
    body = bytearray()
    try:
        async for chunk in response.aiter_bytes():
            body += chunk
            if len(body) > _MAX_REFUSAL:
                return ""
        code = json.loads(body)["code"]
    except (httpx.HTTPError, ValueError, KeyError, TypeError, RecursionError):
        return ""
    return code if isinstance(code, str) and is_well_formed_code(code) else ""


def _result(message: Any, request_id: int, method: str) -> dict[str, Any]:
    if isinstance(message, list):  # a batch answer: pick ours
        message = next(
            (m for m in message if isinstance(m, dict) and m.get("id") == request_id), None
        )
    if not isinstance(message, dict):
        raise McpError("protocol_error", f"{method}: unexpected answer")
    if "error" in message:
        error = message["error"] if isinstance(message["error"], dict) else {}
        text = str(error.get("message") or "error")[:200]
        data = error.get("data")
        envelope = data.get("code") if isinstance(data, dict) else None
        raise McpError(
            "rpc_error",
            f"{method}: {text}",
            envelope=envelope if isinstance(envelope, str) else "",
        )
    result = message.get("result")
    if not isinstance(result, dict):
        raise McpError("protocol_error", f"{method}: answer without a result")
    return result


async def probe(http: httpx.AsyncClient, url: str, *, seconds: float) -> tuple[int, str]:
    """Asks the server without a token. Returns the status and `WWW-Authenticate`.

    401 means "reachable, a token is needed"; 200 means it answers without one. No person's
    token is involved, so a server that expects one never starts an OAuth discovery here.
    """
    body = {
        "jsonrpc": "2.0",
        "id": 0,
        "method": "initialize",
        "params": {
            "protocolVersion": PROTOCOL_VERSIONS[0],
            "capabilities": {},
            "clientInfo": {"name": "papaia-work", "version": __version__},
        },
    }
    try:
        response = await http.post(
            url,
            json=body,
            headers={"Accept": "application/json, text/event-stream"},
            timeout=seconds,
        )
    except httpx.TimeoutException as exc:
        raise McpError("timeout", url, 504) from exc
    except httpx.HTTPError as exc:
        raise McpError("unreachable", type(exc).__name__) from exc
    status = response.status_code
    header = response.headers.get("www-authenticate", "")
    session_id = response.headers.get("mcp-session-id")
    await response.aclose()
    if status == 200 and session_id:
        try:
            await http.delete(url, headers={"Mcp-Session-Id": session_id}, timeout=5.0)
        except httpx.HTTPError:
            pass
    return status, header
