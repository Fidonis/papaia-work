"""Stand-ins for MCP servers and an OAuth authorization server, behind one mock transport.

Requests are routed by their Host header, so the same fakes answer the internal client and the
external client, whose transport replaces the host with the checked address.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs

import httpx

Handler = Callable[[httpx.Request], httpx.Response]


def tool(name: str, description: str = "", *, read_only: bool | None = True) -> dict[str, Any]:
    annotations = {} if read_only is None else {"readOnlyHint": read_only}
    return {
        "name": name,
        "description": description or f"Tool {name}",
        "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}}},
        "annotations": annotations,
    }


class FakeMcpServer:
    """Streamable HTTP with sessions (revision 2025-06-18)."""

    def __init__(
        self,
        tools: list[dict[str, Any]],
        *,
        token: str | None = None,
        instructions: str = "",
        resource_metadata: str | None = None,
        sse: bool = False,
    ) -> None:
        self.tools = tools
        self.token = token
        self.instructions = instructions
        self.resource_metadata = resource_metadata
        self.sse = sse
        self.calls: list[tuple[str, dict[str, Any]]] = []
        # `_meta` of each tools/call request, in order.
        self.metas: list[Any] = []
        # Runs at every tools/call, before the answer.
        self.on_call: Callable[[], None] | None = None
        self.authorizations: list[str | None] = []
        self.result_text = "result"
        self.prm: dict[str, Any] | None = None
        # A JSON-RPC error for tools/call instead of a result.
        self.call_error: dict[str, Any] | None = None

    def _answer(self, message: dict[str, Any], **headers: str) -> httpx.Response:
        if self.sse:
            body = f"event: message\ndata: {json.dumps(message)}\n\n"
            return httpx.Response(
                200, content=body.encode(), headers={"content-type": "text/event-stream", **headers}
            )
        return httpx.Response(200, json=message, headers=headers)

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and "/.well-known/oauth-protected-resource" in request.url.path:
            return httpx.Response(200, json=self.prm) if self.prm else httpx.Response(404)
        if request.method == "DELETE":
            return httpx.Response(200)
        authorization = request.headers.get("authorization")
        self.authorizations.append(authorization)
        if self.token is not None and authorization != f"Bearer {self.token}":
            challenge = 'Bearer realm="mcp", error="invalid_token"'
            if self.resource_metadata:
                challenge += f', resource_metadata="{self.resource_metadata}"'
            return httpx.Response(401, headers={"www-authenticate": challenge})
        body = json.loads(request.content)
        method = body.get("method")
        if method == "initialize":
            return self._answer(
                {
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "fake", "version": "1.0"},
                        "instructions": self.instructions,
                    },
                },
                **{"mcp-session-id": "session-1"},
            )
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "tools/list":
            return self._answer(
                {"jsonrpc": "2.0", "id": body["id"], "result": {"tools": self.tools}}
            )
        if method == "tools/call":
            params = body["params"]
            self.calls.append((params["name"], params.get("arguments") or {}))
            self.metas.append(params.get("_meta"))
            if self.on_call is not None:
                self.on_call()
            if self.call_error is not None:
                return self._answer({"jsonrpc": "2.0", "id": body["id"], "error": self.call_error})
            return self._answer(
                {
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {
                        "content": [
                            {"type": "text", "text": f"{self.result_text} of {params['name']}"}
                        ]
                    },
                }
            )
        return httpx.Response(400)


class FakeAuthServer:
    """An OAuth authorization server with DCR, CIMD and refresh tokens."""

    def __init__(self, issuer: str = "https://auth.example.org") -> None:
        self.issuer = issuer
        self.codes: dict[str, dict[str, Any]] = {}
        self.registrations: list[dict[str, Any]] = []
        self.token_requests: list[dict[str, list[str]]] = []
        self.revoked: list[str] = []
        self.cimd = True
        self.send_iss = False
        self.access_token = "provider-token"
        self.refuse_refresh = False

    def metadata(self) -> dict[str, Any]:
        return {
            "issuer": self.issuer,
            "authorization_endpoint": f"{self.issuer}/authorize",
            "token_endpoint": f"{self.issuer}/token",
            "registration_endpoint": f"{self.issuer}/register",
            "revocation_endpoint": f"{self.issuer}/revoke",
            "code_challenge_methods_supported": ["S256"],
            "client_id_metadata_document_supported": self.cimd,
            "authorization_response_iss_parameter_supported": self.send_iss,
            "token_endpoint_auth_methods_supported": ["none", "client_secret_basic"],
        }

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/.well-known/oauth-authorization-server":
            return httpx.Response(200, json=self.metadata())
        if path == "/register":
            body = json.loads(request.content)
            self.registrations.append(body)
            return httpx.Response(
                201,
                json={
                    "client_id": "dcr-client",
                    "client_secret": "dcr-secret",
                    "token_endpoint_auth_method": "client_secret_basic",
                },
            )
        if path == "/token":
            form = parse_qs(request.content.decode())
            self.token_requests.append(form)
            grant = form.get("grant_type", [""])[0]
            if grant == "refresh_token" and self.refuse_refresh:
                return httpx.Response(400, json={"error": "invalid_grant"})
            if grant == "authorization_code" and form.get("code", [""])[0] not in self.codes:
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(
                200,
                json={
                    "access_token": self.access_token,
                    "refresh_token": "provider-refresh",
                    "expires_in": 3600,
                    "token_type": "Bearer",
                },
            )
        if path == "/revoke":
            self.revoked.append(parse_qs(request.content.decode()).get("token", [""])[0])
            return httpx.Response(200)
        return httpx.Response(404)


class Router:
    """Dispatches by host name; unknown hosts answer 404."""

    def __init__(self) -> None:
        self.hosts: dict[str, Handler] = {}
        self.requests: list[httpx.Request] = []

    def add(self, host: str, handler: Handler) -> None:
        self.hosts[host] = handler

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        host = request.headers.get("host", request.url.host).split(":")[0]
        target = self.hosts.get(host)
        return target(request) if target else httpx.Response(404)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)


def public_resolver(host: str, port: int) -> list[str]:
    """Every host is public, except names starting with "private"."""
    return ["10.0.0.5"] if host.startswith("private") else ["93.184.216.34"]


def tool_call(name: str, arguments: dict[str, Any], call_id: str = "call_1") -> dict[str, Any]:
    return {
        "choices": [
            {
                "index": 0,
                "delta": {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": call_id,
                            "type": "function",
                            "function": {"name": name, "arguments": json.dumps(arguments)},
                        }
                    ]
                },
                "finish_reason": "tool_calls",
            }
        ]
    }
