"""OpenID Connect client for a confidential client: authorization code flow with PKCE (S256),
token refresh, the userinfo endpoint and back-channel logout tokens."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import secrets
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt

logger = logging.getLogger(__name__)

# Asymmetric algorithms only: HS* and "none" would allow algorithm confusion.
_ALLOWED_ALGS = ["RS256", "RS384", "RS512", "ES256", "ES384", "ES512", "PS256", "PS384", "PS512"]
_DISCOVERY_TTL = 3600.0
_JWKS_TTL = 300.0
_BACKCHANNEL_EVENT = "http://schemas.openid.net/event/backchannel-logout"

# Claims of the person's profile that are kept with the session and shown on the profile page,
# with the type each must have. Everything else the identity provider sends is dropped.
_PROFILE_STR = (
    "preferred_username",
    "name",
    "given_name",
    "family_name",
    "email",
    "locale",
    "zoneinfo",
    "phone_number",
)
_PROFILE_BOOL = ("email_verified", "phone_number_verified")
_PROFILE_INT = ("updated_at", "auth_time")
_PROFILE_MAX_CHARS = 320
_PROFILE_MAX_GROUPS = 100


class OIDCError(Exception):
    """A step with the identity provider could not be completed."""


class SessionEnded(OIDCError):
    """The identity provider no longer accepts the session's refresh token: the person signed
    out there, the session expired or was ended by an administrator."""


@dataclass(frozen=True, slots=True)
class LoginRequest:
    url: str
    state: str
    nonce: str
    code_verifier: str


@dataclass(frozen=True, slots=True)
class Identity:
    """What a successful sign-in or refresh yields."""

    sub: str
    name: str
    email: str
    roles: list[str]
    # The identity provider's session id (`sid`), the key of back-channel logout.
    sid: str | None
    profile: dict[str, Any]
    id_token: str = field(repr=False)
    access_token: str = field(repr=False)
    refresh_token: str | None = field(repr=False)
    access_expires_at: float

    def tokens(self) -> dict[str, Any]:
        """The tokens and the profile as they are stored, encrypted, with the session."""
        return {
            "id_token": self.id_token,
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "access_expires_at": self.access_expires_at,
            "profile": self.profile,
        }


@dataclass(frozen=True, slots=True)
class LogoutRequest:
    """A verified back-channel logout token: end the sessions of `sid`, or of `sub` without."""

    sub: str | None
    sid: str | None


class OIDCClient:
    def __init__(
        self,
        *,
        issuer: str,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
        scope: str,
        ca_file: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._issuer = issuer
        self._client_id = client_id
        self._client_secret = client_secret
        self._redirect_uri = redirect_uri
        self._scope = scope
        self._http = httpx.AsyncClient(
            timeout=10.0, verify=ca_file or True, transport=transport, follow_redirects=False
        )
        self._discovery: dict[str, Any] | None = None
        self._discovery_at = 0.0
        self._jwks: jwt.PyJWKSet | None = None
        self._jwks_at = 0.0
        self._lock = asyncio.Lock()

    @property
    def issuer(self) -> str:
        return self._issuer

    async def aclose(self) -> None:
        await self._http.aclose()

    # --- discovery and keys -------------------------------------------------

    async def _metadata(self) -> dict[str, Any]:
        if self._discovery and time.monotonic() - self._discovery_at < _DISCOVERY_TTL:
            return self._discovery
        async with self._lock:
            if self._discovery and time.monotonic() - self._discovery_at < _DISCOVERY_TTL:
                return self._discovery
            url = f"{self._issuer}/.well-known/openid-configuration"
            data = await self._get_json(url)
            if data.get("issuer") != self._issuer:
                raise OIDCError("discovery document names another issuer")
            self._discovery = data
            self._discovery_at = time.monotonic()
            return data

    async def _signing_key(self, kid: str | None) -> jwt.PyJWK:
        for attempt in (0, 1):
            fresh = self._jwks is not None and time.monotonic() - self._jwks_at < _JWKS_TTL
            if attempt == 1 or not fresh:
                meta = await self._metadata()
                self._jwks = jwt.PyJWKSet.from_dict(await self._get_json(meta["jwks_uri"]))
                self._jwks_at = time.monotonic()
            jwks = self._jwks
            if jwks is None:
                continue
            for key in jwks.keys:
                if kid is None or key.key_id == kid:
                    return key
        raise OIDCError("no signing key for the token")

    async def _get_json(self, url: str) -> dict[str, Any]:
        try:
            response = await self._http.get(url)
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise OIDCError(f"identity provider not reachable: {url}") from exc
        if not isinstance(data, dict):
            raise OIDCError(f"unexpected response from {url}")
        return data

    # --- the flow -----------------------------------------------------------

    async def login_request(self) -> LoginRequest:
        meta = await self._metadata()
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
            .rstrip(b"=")
            .decode("ascii")
        )
        params = {
            "response_type": "code",
            "client_id": self._client_id,
            "redirect_uri": self._redirect_uri,
            "scope": self._scope,
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        url = f"{meta['authorization_endpoint']}?{urlencode(params)}"
        return LoginRequest(url=url, state=state, nonce=nonce, code_verifier=verifier)

    async def exchange_code(self, *, code: str, code_verifier: str, nonce: str) -> Identity:
        tokens = await self._token_request(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self._redirect_uri,
                "code_verifier": code_verifier,
            },
            refused="token endpoint refused the code",
        )
        id_token = str(tokens.get("id_token") or "")
        access_token = str(tokens.get("access_token") or "")
        if not id_token or not access_token:
            raise OIDCError("token response without id_token or access_token")

        id_claims = await self._decode(id_token, audience=self._client_id)
        if not secrets.compare_digest(str(id_claims.get("nonce", "")), nonce):
            raise OIDCError("nonce mismatch")
        access_claims = await self._check_access_token(access_token, sub=str(id_claims["sub"]))
        return self._identity(tokens, id_token, id_claims, access_token, access_claims)

    async def refresh(self, *, refresh_token: str, sub: str, previous_id_token: str) -> Identity:
        """New tokens for a session. Raises `SessionEnded` when the identity provider refuses
        the refresh token, `OIDCError` when it cannot be asked."""
        tokens = await self._token_request(
            {"grant_type": "refresh_token", "refresh_token": refresh_token},
            refused="token endpoint refused the refresh token",
        )
        access_token = str(tokens.get("access_token") or "")
        if not access_token:
            raise OIDCError("refresh response without access_token")
        access_claims = await self._check_access_token(access_token, sub=sub)
        id_token = str(tokens.get("id_token") or "")
        if id_token:
            id_claims = await self._decode(id_token, audience=self._client_id)
            if id_claims.get("sub") != sub:
                raise OIDCError("refreshed id token names another subject")
        else:
            # No new id token: keep the one from the sign-in for the logout hint and its claims.
            # It was verified at the sign-in and has been stored encrypted since.
            id_token = previous_id_token
            try:
                id_claims = jwt.decode(previous_id_token, options={"verify_signature": False})
            except jwt.PyJWTError as exc:
                raise OIDCError("refresh response without id_token") from exc
            if id_claims.get("sub") != sub:
                raise OIDCError("stored id token names another subject")
        # Not every identity provider rotates refresh tokens; keep the old one then.
        if not tokens.get("refresh_token"):
            tokens = {**tokens, "refresh_token": refresh_token}
        return self._identity(tokens, id_token, id_claims, access_token, access_claims)

    async def userinfo(self, *, access_token: str, sub: str) -> dict[str, Any]:
        """The person's current claims from the userinfo endpoint (OIDC Core 5.3)."""
        meta = await self._metadata()
        endpoint = meta.get("userinfo_endpoint")
        if not endpoint:
            raise OIDCError("identity provider has no userinfo endpoint")
        try:
            response = await self._http.get(
                endpoint,
                headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
            )
        except httpx.HTTPError as exc:
            raise OIDCError("userinfo endpoint not reachable") from exc
        if response.status_code != 200:
            raise OIDCError(f"userinfo endpoint refused the token ({response.status_code})")
        try:
            claims = response.json()
        except ValueError as exc:
            # A signed or encrypted userinfo response is not configured for this client.
            raise OIDCError("userinfo response is not JSON") from exc
        if not isinstance(claims, dict):
            raise OIDCError("unexpected userinfo response")
        # OIDC Core 5.3.4: the sub of the userinfo response must be the session's subject.
        if claims.get("sub") != sub:
            raise OIDCError("userinfo response names another subject")
        return claims

    async def exchange(
        self, *, subject_token: str, audience: str, scope: str = ""
    ) -> tuple[str, float]:
        """A token for one audience in exchange for the person's access token (RFC 8693).

        Keycloak's standard token exchange: the client exchanges its own token; `audience` only
        narrows the audiences the client may obtain. Returns the token and when it runs out.
        """
        form = {
            "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
            "subject_token": subject_token,
            "subject_token_type": "urn:ietf:params:oauth:token-type:access_token",
            "requested_token_type": "urn:ietf:params:oauth:token-type:access_token",
            "audience": audience,
        }
        if scope:
            form["scope"] = scope
        tokens = await self._token_request(form, refused="token exchange refused")
        access_token = str(tokens.get("access_token") or "")
        if not access_token:
            raise OIDCError("token exchange without access_token")
        expires_in = tokens.get("expires_in")
        lifetime = float(expires_in) if isinstance(expires_in, int | float) else 60.0
        return access_token, time.time() + lifetime

    async def verify_logout_token(self, token: str) -> LogoutRequest:
        """Checks a back-channel logout token (OpenID Connect Back-Channel Logout 1.0, 2.6)."""
        claims = await self._decode(token, audience=self._client_id, require=["exp", "iat", "jti"])
        events = claims.get("events")
        if not isinstance(events, dict) or not isinstance(events.get(_BACKCHANNEL_EVENT), dict):
            raise OIDCError("logout token without the back-channel logout event")
        if "nonce" in claims:
            raise OIDCError("logout token carries a nonce")
        sub = claims.get("sub")
        sid = claims.get("sid")
        if not sub and not sid:
            raise OIDCError("logout token names neither sub nor sid")
        return LogoutRequest(sub=str(sub) if sub else None, sid=str(sid) if sid else None)

    # --- helpers ------------------------------------------------------------

    async def _token_request(self, form: dict[str, str], *, refused: str) -> dict[str, Any]:
        meta = await self._metadata()
        try:
            response = await self._http.post(
                meta["token_endpoint"], data=form, auth=(self._client_id, self._client_secret)
            )
        except httpx.HTTPError as exc:
            raise OIDCError("token endpoint not reachable") from exc
        if response.status_code != 200:
            error = ""
            try:
                body = response.json()
                error = str(body.get("error") or "") if isinstance(body, dict) else ""
            except ValueError:
                pass
            if form["grant_type"] == "refresh_token" and error == "invalid_grant":
                raise SessionEnded(refused)
            raise OIDCError(f"{refused} ({response.status_code} {error})".rstrip())
        try:
            tokens = response.json()
        except ValueError as exc:
            raise OIDCError("token response is not JSON") from exc
        if not isinstance(tokens, dict):
            raise OIDCError("unexpected token response")
        return tokens

    async def _check_access_token(self, access_token: str, *, sub: str) -> dict[str, Any]:
        access_claims = await self._decode(access_token, audience=None)
        if access_claims.get("sub") != sub:
            raise OIDCError("access token and id token name different subjects")
        azp = access_claims.get("azp")
        if azp is not None and azp != self._client_id:
            raise OIDCError("access token was issued to another client")
        return access_claims

    def _identity(
        self,
        tokens: dict[str, Any],
        id_token: str,
        id_claims: dict[str, Any],
        access_token: str,
        access_claims: dict[str, Any],
    ) -> Identity:
        expires_in = int(tokens.get("expires_in") or 300)
        sid = id_claims.get("sid") or access_claims.get("sid")
        refresh_token = tokens.get("refresh_token")
        return Identity(
            sub=str(id_claims["sub"]),
            name=display_name(id_claims),
            email=str(id_claims.get("email") or ""),
            roles=sorted(_roles(access_claims) | _roles(id_claims)),
            sid=str(sid) if sid else None,
            profile=profile_claims(id_claims),
            id_token=id_token,
            access_token=access_token,
            refresh_token=str(refresh_token) if refresh_token else None,
            access_expires_at=time.time() + expires_in,
        )

    async def _decode(
        self,
        token: str,
        *,
        audience: str | None,
        require: list[str] | None = None,
    ) -> dict[str, Any]:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise OIDCError("malformed token") from exc
        if header.get("alg") not in _ALLOWED_ALGS:
            raise OIDCError("token signed with an algorithm that is not allowed")
        key = await self._signing_key(header.get("kid"))
        try:
            claims: dict[str, Any] = jwt.decode(
                token,
                key=key.key,
                algorithms=_ALLOWED_ALGS,
                issuer=self._issuer,
                audience=audience,
                options={
                    "verify_aud": audience is not None,
                    "require": require or ["exp", "iat", "sub"],
                },
                leeway=30,
            )
        except jwt.PyJWTError as exc:
            raise OIDCError(f"token rejected: {exc}") from exc
        return claims

    async def logout_url(
        self, *, id_token: str | None, post_logout_redirect_uri: str
    ) -> str | None:
        try:
            meta = await self._metadata()
        except OIDCError:
            return None
        endpoint = meta.get("end_session_endpoint")
        if not endpoint:
            return None
        params = {
            "client_id": self._client_id,
            "post_logout_redirect_uri": post_logout_redirect_uri,
        }
        if id_token:
            params["id_token_hint"] = id_token
        return f"{endpoint}?{urlencode(params)}"


def profile_claims(claims: dict[str, Any]) -> dict[str, Any]:
    """The profile claims of a token or userinfo response, each checked for its type."""
    profile: dict[str, Any] = {}
    for key in _PROFILE_STR:
        value = claims.get(key)
        if isinstance(value, str) and value.strip():
            profile[key] = value.strip()[:_PROFILE_MAX_CHARS]
    for key in _PROFILE_BOOL:
        value = claims.get(key)
        if isinstance(value, bool):
            profile[key] = value
    for key in _PROFILE_INT:
        value = claims.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            profile[key] = value
    groups = claims.get("groups")
    if isinstance(groups, list):
        names = [g.strip()[:_PROFILE_MAX_CHARS] for g in groups if isinstance(g, str) and g.strip()]
        if names:
            profile["groups"] = sorted(set(names))[:_PROFILE_MAX_GROUPS]
    return profile


def _roles(claims: dict[str, Any]) -> set[str]:
    roles: set[str] = set()
    flat = claims.get("roles")
    if isinstance(flat, list):
        roles.update(str(r) for r in flat)
    realm = claims.get("realm_access")
    if isinstance(realm, dict) and isinstance(realm.get("roles"), list):
        roles.update(str(r) for r in realm["roles"])
    return roles


def display_name(claims: dict[str, Any]) -> str:
    """The name to show: the full name, else the user name, the address or the subject."""
    for key in ("name", "preferred_username", "email"):
        value = claims.get(key)
        if value:
            return str(value)
    return str(claims["sub"])
