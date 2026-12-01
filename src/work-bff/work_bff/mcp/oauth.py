"""OAuth for MCP servers with an authorization server of their own (W2 §11).

The steps follow the MCP specification's authorization:

1. Protected Resource Metadata (RFC 9728): from `resource_metadata` in the server's
   `WWW-Authenticate`, else from `/.well-known/oauth-protected-resource/<path>` and the root.
2. Authorization server metadata (RFC 8414, then OpenID Connect discovery), in the order the
   specification gives for issuers with and without a path. S256 must be offered.
3. Registration, keyed by issuer: a client the administrator registered at the provider, a
   Client ID Metadata Document served by work-bff, or Dynamic Client Registration.
4. Code flow with PKCE (S256), `resource` in the authorization and the token request, and the
   `iss` check (RFC 9207) where the provider sends it.

All requests go through the client given to `OAuthClient`; for external servers that is the
client of `net.ExternalTransport` (HTTPS, public addresses only, no redirects).
"""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode, urlsplit, urlunsplit

import httpx

from work_bff.mcp.model import McpError

_PARAM = re.compile(r'(\w+)\s*=\s*(?:"([^"]*)"|([^\s,]+))')


@dataclass(frozen=True, slots=True)
class Discovery:
    resource: str
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    registration_endpoint: str | None
    revocation_endpoint: str | None
    cimd_supported: bool
    iss_supported: bool
    auth_methods: tuple[str, ...]
    scopes_supported: tuple[str, ...]

    def as_config(self) -> dict[str, Any]:
        return {
            "resource": self.resource,
            "issuer": self.issuer,
            "authorization_endpoint": self.authorization_endpoint,
            "token_endpoint": self.token_endpoint,
            "registration_endpoint": self.registration_endpoint,
            "revocation_endpoint": self.revocation_endpoint,
            "cimd_supported": self.cimd_supported,
            "iss_supported": self.iss_supported,
            "auth_methods": list(self.auth_methods),
            "scopes_supported": list(self.scopes_supported),
        }

    @classmethod
    def from_config(cls, config: dict[str, Any]) -> Discovery:
        try:
            return cls(
                resource=str(config["resource"]),
                issuer=str(config["issuer"]),
                authorization_endpoint=str(config["authorization_endpoint"]),
                token_endpoint=str(config["token_endpoint"]),
                registration_endpoint=config.get("registration_endpoint"),
                revocation_endpoint=config.get("revocation_endpoint"),
                cimd_supported=bool(config.get("cimd_supported")),
                iss_supported=bool(config.get("iss_supported")),
                auth_methods=tuple(config.get("auth_methods") or ()),
                scopes_supported=tuple(config.get("scopes_supported") or ()),
            )
        except KeyError as exc:
            raise McpError("not_discovered", "the server's sign-in is not set up", 409) from exc


@dataclass(frozen=True, slots=True)
class Registration:
    kind: str  # preregistered | cimd | dcr
    client_id: str
    client_secret: str | None = field(default=None, repr=False)
    auth_method: str = "none"


@dataclass(frozen=True, slots=True)
class Authorization:
    url: str
    state: str
    code_verifier: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class TokenSet:
    access_token: str = field(repr=False)
    refresh_token: str | None = field(repr=False)
    expires_at: float
    scope: str = ""

    def as_secret(self) -> dict[str, Any]:
        return {
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "expires_at": self.expires_at,
        }


class TokenRefused(McpError):
    """The provider refused a refresh token or the client (`invalid_grant`, `invalid_client`)."""

    def __init__(self, error: str) -> None:
        super().__init__("sign_in_required", error, 409)
        self.error = error


def challenge_params(www_authenticate: str) -> dict[str, str]:
    """Parameters of a `Bearer` challenge, e.g. `resource_metadata`."""
    return {m[0]: m[1] or m[2] for m in _PARAM.findall(www_authenticate or "")}


def _well_known(url: str, name: str, *, path_first: bool = True) -> list[str]:
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    base = urlunsplit((parts.scheme, parts.netloc, "", "", ""))
    found = []
    if path and path_first:
        found.append(f"{base}/.well-known/{name}{path}")
    found.append(f"{base}/.well-known/{name}")
    return found


def _same_resource(resource: str, server_url: str) -> bool:
    def norm(value: str) -> tuple[str, str, str]:
        parts = urlsplit(value)
        return parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/")

    a, b = norm(resource), norm(server_url)
    # The resource may name the server's URL or a prefix of it (RFC 9728, 3.3).
    return a[:2] == b[:2] and (b[2] == a[2] or b[2].startswith(a[2] + "/") or not a[2])


class OAuthClient:
    def __init__(
        self, http: httpx.AsyncClient, *, redirect_uri: str, client_metadata_url: str
    ) -> None:
        self._http = http
        self._redirect_uri = redirect_uri
        self._metadata_url = client_metadata_url

    async def _json(self, url: str) -> dict[str, Any] | None:
        try:
            response = await self._http.get(url, headers={"Accept": "application/json"})
        except McpError:
            raise
        except httpx.HTTPError:
            return None
        if response.status_code != 200:
            return None
        try:
            data = response.json()
        except ValueError:
            return None
        return data if isinstance(data, dict) else None

    # --- discovery ----------------------------------------------------------------------------

    async def discover(self, server_url: str, www_authenticate: str = "") -> Discovery:
        hint = challenge_params(www_authenticate).get("resource_metadata")
        candidates = ([hint] if hint else []) + _well_known(server_url, "oauth-protected-resource")
        prm: dict[str, Any] | None = None
        for url in candidates:
            prm = await self._json(url)
            if prm:
                break
        if not prm:
            raise McpError("no_resource_metadata", server_url, 422)
        resource = str(prm.get("resource") or "")
        if not resource or not _same_resource(resource, server_url):
            raise McpError("resource_mismatch", resource or "missing", 422)
        servers = [str(s) for s in prm.get("authorization_servers") or [] if s]
        if not servers:
            raise McpError("no_authorization_server", server_url, 422)
        issuer = servers[0].rstrip("/")
        meta = await self._authorization_metadata(issuer)
        methods = meta.get("code_challenge_methods_supported") or []
        if "S256" not in methods:
            raise McpError("pkce_unsupported", issuer, 422)
        for key in ("authorization_endpoint", "token_endpoint"):
            if not str(meta.get(key) or "").startswith("https://"):
                raise McpError("metadata_invalid", key, 422)
        scopes = prm.get("scopes_supported") or meta.get("scopes_supported") or []
        return Discovery(
            resource=resource,
            issuer=issuer,
            authorization_endpoint=str(meta["authorization_endpoint"]),
            token_endpoint=str(meta["token_endpoint"]),
            registration_endpoint=meta.get("registration_endpoint"),
            revocation_endpoint=meta.get("revocation_endpoint"),
            cimd_supported=bool(meta.get("client_id_metadata_document_supported")),
            iss_supported=bool(meta.get("authorization_response_iss_parameter_supported")),
            auth_methods=tuple(meta.get("token_endpoint_auth_methods_supported") or ()),
            scopes_supported=tuple(str(s) for s in scopes),
        )

    async def _authorization_metadata(self, issuer: str) -> dict[str, Any]:
        parts = urlsplit(issuer)
        base = urlunsplit((parts.scheme, parts.netloc, "", "", ""))
        path = parts.path.rstrip("/")
        if path:
            candidates = [
                f"{base}/.well-known/oauth-authorization-server{path}",
                f"{base}/.well-known/openid-configuration{path}",
                f"{issuer}/.well-known/openid-configuration",
            ]
        else:
            candidates = [
                f"{base}/.well-known/oauth-authorization-server",
                f"{base}/.well-known/openid-configuration",
            ]
        for url in candidates:
            meta = await self._json(url)
            if meta:
                if str(meta.get("issuer") or "").rstrip("/") != issuer:
                    raise McpError("issuer_mismatch", issuer, 422)
                return meta
        raise McpError("no_authorization_metadata", issuer, 422)

    # --- registration -------------------------------------------------------------------------

    def client_metadata(self) -> dict[str, Any]:
        """The Client ID Metadata Document work-bff serves at its own URL."""
        return {
            "client_id": self._metadata_url,
            "client_name": "papaia-work",
            "redirect_uris": [self._redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
            "application_type": "web",
        }

    async def register(self, discovery: Discovery, *, allow_cimd: bool) -> Registration:
        """CIMD where the provider supports it and work-bff is reachable, else DCR."""
        if discovery.cimd_supported and allow_cimd:
            return Registration(kind="cimd", client_id=self._metadata_url)
        if not discovery.registration_endpoint:
            raise McpError("registration_unsupported", discovery.issuer, 422)
        confidential = "client_secret_basic" in discovery.auth_methods
        body = {
            "client_name": "papaia-work",
            "redirect_uris": [self._redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "client_secret_basic" if confidential else "none",
            "application_type": "web",
        }
        try:
            response = await self._http.post(str(discovery.registration_endpoint), json=body)
        except httpx.HTTPError as exc:
            raise McpError("registration_failed", type(exc).__name__) from exc
        try:
            data = response.json()
        except ValueError:
            data = {}
        if response.status_code not in (200, 201) or not isinstance(data, dict):
            raise McpError("registration_failed", str(response.status_code), 502)
        client_id = str(data.get("client_id") or "")
        if not client_id:
            raise McpError("registration_failed", "no client_id", 502)
        secret = data.get("client_secret")
        return Registration(
            kind="dcr",
            client_id=client_id,
            client_secret=str(secret) if secret else None,
            auth_method=str(
                data.get("token_endpoint_auth_method") or body["token_endpoint_auth_method"]
            ),
        )

    # --- the flow -----------------------------------------------------------------------------

    def authorization(
        self, discovery: Discovery, registration: Registration, scopes: list[str]
    ) -> Authorization:
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
            .rstrip(b"=")
            .decode("ascii")
        )
        params = {
            "response_type": "code",
            "client_id": registration.client_id,
            "redirect_uri": self._redirect_uri,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": discovery.resource,
        }
        if scopes:
            params["scope"] = " ".join(scopes)
        separator = "&" if "?" in discovery.authorization_endpoint else "?"
        url = f"{discovery.authorization_endpoint}{separator}{urlencode(params)}"
        return Authorization(url=url, state=state, code_verifier=verifier)

    async def redeem(
        self, discovery: Discovery, registration: Registration, *, code: str, verifier: str
    ) -> TokenSet:
        return await self._token(
            discovery,
            registration,
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self._redirect_uri,
                "code_verifier": verifier,
            },
        )

    async def refresh(
        self, discovery: Discovery, registration: Registration, refresh_token: str
    ) -> TokenSet:
        tokens = await self._token(
            discovery,
            registration,
            {"grant_type": "refresh_token", "refresh_token": refresh_token},
        )
        if not tokens.refresh_token:  # not every provider rotates refresh tokens
            tokens = TokenSet(tokens.access_token, refresh_token, tokens.expires_at, tokens.scope)
        return tokens

    async def revoke(self, discovery: Discovery, registration: Registration, token: str) -> None:
        if not discovery.revocation_endpoint:
            return
        data = {"token": token, "token_type_hint": "refresh_token"}
        try:
            await self._http.post(
                discovery.revocation_endpoint,
                data=self._client_auth(registration, data),
                **self._basic(registration),
            )
        except (httpx.HTTPError, McpError):
            pass  # the token is deleted here either way

    def _basic(self, registration: Registration) -> dict[str, Any]:
        """HTTP Basic for a client with a secret, unless it registered for the form body."""
        if registration.client_secret and registration.auth_method != "client_secret_post":
            return {"auth": (registration.client_id, registration.client_secret)}
        return {}

    def _client_auth(self, registration: Registration, data: dict[str, str]) -> dict[str, str]:
        form = dict(data)
        if registration.client_secret and registration.auth_method == "client_secret_post":
            form["client_id"] = registration.client_id
            form["client_secret"] = registration.client_secret
        elif not registration.client_secret:
            form["client_id"] = registration.client_id
        return form

    async def _token(
        self, discovery: Discovery, registration: Registration, data: dict[str, str]
    ) -> TokenSet:
        form = self._client_auth(registration, {**data, "resource": discovery.resource})
        try:
            response = await self._http.post(
                discovery.token_endpoint,
                data=form,
                **self._basic(registration),
                headers={"Accept": "application/json"},
            )
        except httpx.HTTPError as exc:
            raise McpError("unreachable", type(exc).__name__) from exc
        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.status_code != 200 or not isinstance(body, dict):
            error = str(body.get("error") or "") if isinstance(body, dict) else ""
            if error in ("invalid_grant", "invalid_client"):
                raise TokenRefused(error)
            raise McpError("token_failed", error or str(response.status_code), 502)
        access = str(body.get("access_token") or "")
        if not access:
            raise McpError("token_failed", "no access_token", 502)
        refresh = body.get("refresh_token")
        expires_in = body.get("expires_in")
        lifetime = int(expires_in) if isinstance(expires_in, int | float) else 3600
        return TokenSet(
            access_token=access,
            refresh_token=str(refresh) if refresh else None,
            expires_at=time.time() + lifetime,
            scope=str(body.get("scope") or ""),
        )
