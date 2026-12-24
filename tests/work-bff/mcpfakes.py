"""Stand-ins for MCP servers, an OAuth authorization server and the installation's identity
provider, behind mock transports.

Requests to MCP servers are routed by their Host header, so the same fakes answer the internal
client and the external client, whose transport replaces the host with the checked address.
"""

from __future__ import annotations

import functools
import itertools
import json
import time
import uuid
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

Handler = Callable[[httpx.Request], httpx.Response]

ISSUER = "https://idp.test/realms/papaia"
ACCESS_TOKEN_TYPE = "urn:ietf:params:oauth:token-type:access_token"
BACKCHANNEL_EVENT = "http://schemas.openid.net/event/backchannel-logout"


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
        check: Callable[[str | None], bool] | None = None,
    ) -> None:
        self.tools = tools
        self.token = token
        # Decides on the Authorization header instead of comparing it with `token`.
        self.check = check
        self.instructions = instructions
        self.resource_metadata = resource_metadata
        self.sse = sse
        self.calls: list[tuple[str, dict[str, Any]]] = []
        # `_meta` of each tools/call request, in order.
        self.metas: list[Any] = []
        # The headers of each request with its method, in order.
        self.headers: list[tuple[str, httpx.Headers]] = []
        # Runs at every tools/call, before the answer.
        self.on_call: Callable[[], None] | None = None
        self.authorizations: list[str | None] = []
        self.result_text = "result"
        # The class the server names for its results (`_meta` `papaia/data_class`); None: none.
        self.result_class: str | None = None
        # Answers tools/call with a result marked as an error of the tool.
        self.is_error = False
        self.prm: dict[str, Any] | None = None
        # The whole `result` of a tools/call, from the tool's name and the Authorization
        # header; None: the text above.
        self.respond: Callable[[str, str | None], dict[str, Any]] | None = None
        # A JSON-RPC error for tools/call instead of a result.
        self.call_error: dict[str, Any] | None = None
        # Answers a valid token with 403: the person has no right on the server.
        self.forbidden = False
        # Answers a tool call with this HTTP refusal.
        self.call_refusal: httpx.Response | None = None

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
        if self.check is not None:
            allowed = self.check(authorization)
        else:
            allowed = self.token is None or authorization == f"Bearer {self.token}"
        if not allowed:
            challenge = 'Bearer realm="mcp", error="invalid_token"'
            if self.resource_metadata:
                challenge += f', resource_metadata="{self.resource_metadata}"'
            return httpx.Response(401, headers={"www-authenticate": challenge})
        if self.forbidden:
            return httpx.Response(403)
        body = json.loads(request.content)
        method = body.get("method")
        self.headers.append((str(method), request.headers))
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
            if self.call_refusal is not None:
                return self.call_refusal
            if self.call_error is not None:
                return self._answer({"jsonrpc": "2.0", "id": body["id"], "error": self.call_error})
            result: dict[str, Any] = {
                "content": [{"type": "text", "text": f"{self.result_text} of {params['name']}"}]
            }
            if self.result_class is not None:
                result["_meta"] = {"papaia/data_class": self.result_class}
            if self.is_error:
                result["isError"] = True
            if self.respond is not None:
                result = self.respond(params["name"], authorization)
            return self._answer({"jsonrpc": "2.0", "id": body["id"], "result": result})
        return httpx.Response(400)


def route_classes_of(server: FakeMcpServer, method: str = "tools/call") -> list[str | None]:
    """The route class each request of `method` named; None: no header."""
    return [
        headers.get("x-papaia-route-class") for name, headers in server.headers if name == method
    ]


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


@functools.cache
def _signing_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FakeIssuer:
    """The installation's identity provider: discovery, signing keys and token exchange
    (RFC 8693) as Keycloak answers it, for the client `papaia-work`."""

    def __init__(self, client_id: str = "papaia-work") -> None:
        self.client_id = client_id
        self.key = _signing_key()
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
        jwk.update({"kid": "k1", "use": "sig", "alg": "RS256"})
        self.jwks = {"keys": [jwk]}
        self.exchanges: list[dict[str, list[str]]] = []
        self.exchange_headers: list[httpx.Headers] = []
        # The person tokens handed out by `person_token`, in order.
        self.subjects: list[str] = []
        # An OAuth error code that refuses every exchange (`invalid_token`, `invalid_grant`),
        # answered with `refuse_status`.
        self.refuse: str | None = None
        self.refuse_status = 400
        self.expires_in = 300
        # `exp` of an issued token in seconds from now; None: `expires_in`.
        self.lifetime: int | None = None
        self._serial = itertools.count(1)

    def sign(self, claims: dict[str, Any]) -> str:
        return jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": "k1"})

    def person_token(self, sub: str = "dev-user", *, lifetime: int = 300) -> str:
        """An access token of the person's session at papaia-work, unique on every call."""
        now = int(time.time())
        token = self.sign(
            {
                "iss": ISSUER,
                "sub": sub,
                "azp": self.client_id,
                "aud": "account",
                "sid": "idp-session-1",
                "auth_time": now - 60,
                "iat": now,
                "exp": now + lifetime,
                "jti": f"session-{next(self._serial)}",
            }
        )
        self.subjects.append(token)
        return token

    def logout_token(self, sub: str = "dev-user") -> str:
        """A back-channel logout token for every session of `sub`."""
        now = int(time.time())
        return self.sign(
            {
                "iss": ISSUER,
                "aud": self.client_id,
                "iat": now,
                "exp": now + 120,
                "jti": str(uuid.uuid4()),
                "sub": sub,
                "events": {BACKCHANNEL_EVENT: {}},
            }
        )

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/.well-known/openid-configuration"):
            return httpx.Response(
                200,
                json={
                    "issuer": ISSUER,
                    "authorization_endpoint": f"{ISSUER}/protocol/openid-connect/auth",
                    "token_endpoint": f"{ISSUER}/protocol/openid-connect/token",
                    "jwks_uri": f"{ISSUER}/protocol/openid-connect/certs",
                },
            )
        if path.endswith("/certs"):
            return httpx.Response(200, json=self.jwks)
        if path.endswith("/token"):
            form = parse_qs(request.content.decode())
            self.exchanges.append(form)
            self.exchange_headers.append(request.headers)
            if self.refuse:
                return httpx.Response(self.refuse_status, json={"error": self.refuse})
            subject = jwt.decode(form["subject_token"][0], options={"verify_signature": False})
            now = int(time.time())
            token = self.sign(
                {
                    "iss": ISSUER,
                    "sub": subject["sub"],
                    "sid": subject.get("sid"),
                    "auth_time": subject.get("auth_time"),
                    "azp": self.client_id,
                    "aud": form["audience"][0],
                    "iat": now,
                    "exp": now + (self.lifetime or self.expires_in),
                    "jti": f"exchanged-{next(self._serial)}",
                }
            )
            return httpx.Response(
                200,
                json={
                    "access_token": token,
                    "expires_in": self.expires_in,
                    "token_type": "Bearer",
                    "issued_token_type": ACCESS_TOKEN_TYPE,
                },
            )
        return httpx.Response(404)


def exchanged_for(audience: str, client_id: str = "papaia-work") -> Callable[[str | None], bool]:
    """An MCP server's check: a bearer token with `audience` as its only audience."""

    def check(authorization: str | None) -> bool:
        if not authorization or not authorization.startswith("Bearer "):
            return False
        try:
            claims = jwt.decode(authorization[7:], options={"verify_signature": False})
        except jwt.PyJWTError:
            return False
        return bool(claims.get("aud") == audience and claims.get("azp") == client_id)

    return check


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
