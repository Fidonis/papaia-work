"""Signing in to outlook.com through Microsoft's identity platform (OAuth 2.0 code flow, PKCE).

outlook.com no longer accepts passwords over IMAP or POP3, so the account is connected once in
the browser and work-bff keeps a refresh token (encrypted, like the passwords of other
accounts). Mail is then read and sent through Microsoft Graph with the person's delegated
rights; work-bff asks for mail only, not for files, calendar or contacts.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
from dataclasses import dataclass, field
from urllib.parse import urlencode

import httpx

from work_bff.mail.model import MailError

LOGIN_BASE = "https://login.microsoftonline.com"
GRAPH_BASE = "https://graph.microsoft.com/v1.0"
SCOPES = " ".join(
    [
        "offline_access",
        "https://graph.microsoft.com/User.Read",
        "https://graph.microsoft.com/Mail.ReadWrite",
        "https://graph.microsoft.com/Mail.Send",
    ]
)


@dataclass(frozen=True, slots=True)
class Authorization:
    url: str
    state: str
    code_verifier: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class TokenSet:
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: float


@dataclass(frozen=True, slots=True)
class Profile:
    address: str
    name: str


class MicrosoftOAuth:
    def __init__(
        self,
        *,
        http: httpx.AsyncClient,
        client_id: str,
        client_secret: str,
        tenant: str,
        redirect_uri: str,
    ) -> None:
        self._http = http
        self._client_id = client_id
        self._client_secret = client_secret
        self._tenant = tenant
        self._redirect_uri = redirect_uri

    @property
    def tenant(self) -> str:
        return self._tenant

    def _endpoint(self, name: str) -> str:
        return f"{LOGIN_BASE}/{self._tenant}/oauth2/v2.0/{name}"

    def authorization(self, login_hint: str = "") -> Authorization:
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
            .rstrip(b"=")
            .decode("ascii")
        )
        params = {
            "client_id": self._client_id,
            "response_type": "code",
            "redirect_uri": self._redirect_uri,
            "response_mode": "query",
            "scope": SCOPES,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "prompt": "select_account",
        }
        if login_hint:
            params["login_hint"] = login_hint
        url = f"{self._endpoint('authorize')}?{urlencode(params)}"
        return Authorization(url=url, state=state, code_verifier=verifier)

    async def _token(self, data: dict[str, str]) -> TokenSet:
        data = {
            **data,
            "client_id": self._client_id,
            "client_secret": self._client_secret,
            "scope": SCOPES,
        }
        try:
            response = await self._http.post(self._endpoint("token"), data=data)
        except httpx.HTTPError as exc:
            raise MailError("connect_failed", "login.microsoftonline.com", status=502) from exc
        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.status_code != 200 or not isinstance(body, dict):
            error = body.get("error", "") if isinstance(body, dict) else ""
            if error in ("invalid_grant", "interaction_required", "consent_required"):
                raise MailError("reauth_required", str(error), status=409)
            raise MailError("oauth_failed", str(error or response.status_code), status=502)
        access = str(body.get("access_token") or "")
        refresh = str(body.get("refresh_token") or data.get("refresh_token") or "")
        if not access or not refresh:
            raise MailError("oauth_failed", "token response incomplete", status=502)
        expires_in = int(body.get("expires_in") or 3600)
        return TokenSet(
            access_token=access, refresh_token=refresh, expires_at=time.time() + expires_in
        )

    async def exchange(self, code: str, code_verifier: str) -> TokenSet:
        return await self._token(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self._redirect_uri,
                "code_verifier": code_verifier,
            }
        )

    async def refresh(self, refresh_token: str) -> TokenSet:
        return await self._token({"grant_type": "refresh_token", "refresh_token": refresh_token})

    async def profile(self, access_token: str) -> Profile:
        try:
            response = await self._http.get(
                f"{GRAPH_BASE}/me",
                params={"$select": "displayName,mail,userPrincipalName"},
                headers={"Authorization": f"Bearer {access_token}"},
            )
        except httpx.HTTPError as exc:
            raise MailError("connect_failed", "graph.microsoft.com", status=502) from exc
        if response.status_code != 200:
            raise MailError("oauth_failed", f"profile {response.status_code}", status=502)
        body = response.json()
        address = str(body.get("mail") or body.get("userPrincipalName") or "").strip()
        if "@" not in address:
            raise MailError("oauth_failed", "no mail address in the profile", status=502)
        return Profile(address=address, name=str(body.get("displayName") or ""))
