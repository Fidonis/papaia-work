"""The sign-in against a simulated identity provider: code flow, refresh, the profile from the
userinfo endpoint and back-channel logout."""

from __future__ import annotations

import asyncio
import base64
import json
import time
import uuid
from collections.abc import Callable
from datetime import timedelta
from functools import partial
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from conftest import SECRET
from work_bff.auth.oidc import profile_claims
from work_bff.config import Settings
from work_bff.db import utcnow
from work_bff.security import hash_token
from work_bff.state import AppState

ISSUER = "https://idp.test/realms/papaia"
EVENT = "http://schemas.openid.net/event/backchannel-logout"


class FakeIdP:
    def __init__(self) -> None:
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
        jwk.update({"kid": "k1", "use": "sig", "alg": "RS256"})
        self.jwks = {"keys": [jwk]}
        self.nonce = ""
        self.sid = "idp-session-1"
        self.roles = ["work-user", "offline_access", "default-roles-papaia", "finance"]
        self.expires_in = 300
        self.auth_time = int(time.time()) - 60
        self.profile: dict[str, Any] = {
            "name": "Erika Muster",
            "preferred_username": "erika",
            "given_name": "Erika",
            "family_name": "Muster",
            "email": "erika@example.org",
            "email_verified": True,
        }
        self.userinfo: dict[str, Any] = {"sub": "user-1", **self.profile, "locale": "de"}
        self.userinfo_status = 200
        self.refresh_status = 200
        self.refresh_error = ""
        self.token_calls: list[dict[str, Any]] = []
        self.userinfo_calls: list[str] = []

    def sign(self, claims: dict[str, Any], key: rsa.RSAPrivateKey | None = None) -> str:
        return jwt.encode(claims, key or self.key, algorithm="RS256", headers={"kid": "k1"})

    def logout_token(self, **overrides: Any) -> str:
        now = int(time.time())
        claims: dict[str, Any] = {
            "iss": ISSUER,
            "aud": "papaia-work",
            "iat": now,
            "exp": now + 120,
            "jti": str(uuid.uuid4()),
            "sub": "user-1",
            "sid": self.sid,
            "events": {EVENT: {}},
        }
        claims.update(overrides)
        return self.sign({k: v for k, v in claims.items() if v is not None})

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/.well-known/openid-configuration"):
            return httpx.Response(
                200,
                json={
                    "issuer": ISSUER,
                    "authorization_endpoint": f"{ISSUER}/protocol/openid-connect/auth",
                    "token_endpoint": f"{ISSUER}/protocol/openid-connect/token",
                    "userinfo_endpoint": f"{ISSUER}/protocol/openid-connect/userinfo",
                    "jwks_uri": f"{ISSUER}/protocol/openid-connect/certs",
                    "end_session_endpoint": f"{ISSUER}/protocol/openid-connect/logout",
                },
            )
        if path.endswith("/certs"):
            return httpx.Response(200, json=self.jwks)
        if path.endswith("/userinfo"):
            self.userinfo_calls.append(request.headers.get("authorization", ""))
            if self.userinfo_status != 200:
                return httpx.Response(self.userinfo_status, json={"error": "invalid_token"})
            return httpx.Response(200, json=self.userinfo)
        if path.endswith("/token"):
            form = parse_qs(request.content.decode())
            auth = request.headers["authorization"].split()[1]
            self.token_calls.append({"form": form, "auth": base64.b64decode(auth).decode()})
            if form["grant_type"] == ["refresh_token"]:
                if self.refresh_error:
                    return httpx.Response(400, json={"error": self.refresh_error})
                if self.refresh_status != 200:
                    return httpx.Response(self.refresh_status, text="unavailable")
            return httpx.Response(
                200, json=self.tokens(refreshed=form["grant_type"] != ["authorization_code"])
            )
        return httpx.Response(404)

    def tokens(self, *, refreshed: bool) -> dict[str, Any]:
        now = int(time.time())
        base = {"iss": ISSUER, "sub": "user-1", "iat": now, "exp": now + self.expires_in}
        id_claims = {
            **base,
            "aud": "papaia-work",
            "nonce": self.nonce,
            "sid": self.sid,
            "auth_time": self.auth_time,
            **self.profile,
        }
        access = self.sign(
            {
                **base,
                "aud": "account",
                "azp": "papaia-work",
                "sid": self.sid,
                "realm_access": {"roles": self.roles},
            }
        )
        return {
            "id_token": self.sign(id_claims),
            "access_token": access,
            "refresh_token": f"r{len(self.token_calls)}" if refreshed else "r1",
            "expires_in": self.expires_in,
        }

    def refresh_calls(self) -> int:
        return sum(1 for c in self.token_calls if c["form"]["grant_type"] == ["refresh_token"])


@pytest.fixture
def idp() -> FakeIdP:
    return FakeIdP()


@pytest.fixture
def oidc_client(make_client: Callable[..., TestClient], idp: FakeIdP) -> TestClient:
    return make_client(
        oidc_transport=httpx.MockTransport(idp.handler),
        auth_mode="oidc",
        oidc_issuer=ISSUER,
        oidc_client_secret="client-secret",
    )


def _start(client: TestClient, idp: FakeIdP, next_path: str = "/c/1") -> dict[str, str]:
    response = client.get(f"/auth/login?next={next_path}", follow_redirects=False)
    assert response.status_code == 303
    location = urlparse(response.headers["location"])
    assert location.netloc == "idp.test"
    query = {k: v[0] for k, v in parse_qs(location.query).items()}
    assert query["code_challenge_method"] == "S256"
    assert query["redirect_uri"] == "http://testserver/auth/callback"
    idp.nonce = query["nonce"]
    return query


def _sign_in(client: TestClient, idp: FakeIdP) -> dict[str, Any]:
    query = _start(client, idp)
    response = client.get(f"/auth/callback?code=c1&state={query['state']}", follow_redirects=False)
    assert response.status_code == 303
    me: dict[str, Any] = client.get("/api/v1/me").json()
    client.headers["X-CSRF-Token"] = me["csrf_token"]
    return me


def _state(client: TestClient) -> AppState:
    state: AppState = client.app.state.work  # type: ignore[attr-defined]
    return state


def _session_hash(client: TestClient) -> str:
    return hash_token(client.cookies["work_session"])


def _run_out(client: TestClient) -> None:
    """Lets the session's access token run out, as if its lifetime had passed."""
    past = utcnow() - timedelta(seconds=1)
    postpone = partial(_state(client).sessions.postpone_refresh, _session_hash(client), past)
    client.portal.call(postpone)  # type: ignore[union-attr]


# --- sign-in ---------------------------------------------------------------------------------


def test_sign_in_round_trip(oidc_client: TestClient, idp: FakeIdP) -> None:
    query = _start(oidc_client, idp)
    response = oidc_client.get(
        f"/auth/callback?code=c1&state={query['state']}", follow_redirects=False
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/c/1"
    assert idp.token_calls[0]["auth"] == "papaia-work:client-secret"
    assert idp.token_calls[0]["form"]["code_verifier"]

    me = oidc_client.get("/api/v1/me").json()
    assert me["name"] == "Erika Muster"
    assert me["email"] == "erika@example.org"
    assert "work-user" in me["roles"]
    # The browser never sees a token of the identity provider.
    assert "token" not in json.dumps({k: v for k, v in me.items() if k != "csrf_token"})
    assert all("eyJ" not in str(v) for v in oidc_client.cookies.values())

    oidc_client.headers["X-CSRF-Token"] = me["csrf_token"]
    redirect = oidc_client.post("/auth/logout").json()["redirect"]
    assert redirect.startswith(f"{ISSUER}/protocol/openid-connect/logout?")
    assert "id_token_hint=" in redirect


def test_state_must_match(oidc_client: TestClient, idp: FakeIdP) -> None:
    _start(oidc_client, idp)
    response = oidc_client.get("/auth/callback?code=c1&state=forged", follow_redirects=False)
    assert response.status_code == 400
    assert oidc_client.get("/api/v1/me").status_code == 401


def test_nonce_must_match(oidc_client: TestClient, idp: FakeIdP) -> None:
    query = _start(oidc_client, idp)
    idp.nonce = "other"
    response = oidc_client.get(
        f"/auth/callback?code=c1&state={query['state']}", follow_redirects=False
    )
    assert response.status_code == 502


def test_without_role_no_session(oidc_client: TestClient, idp: FakeIdP) -> None:
    idp.roles = ["offline_access"]
    query = _start(oidc_client, idp)
    response = oidc_client.get(
        f"/auth/callback?code=c1&state={query['state']}", follow_redirects=False
    )
    assert response.status_code == 403
    assert "keinen Zugang" in response.text
    assert "openid-connect/logout" in response.text
    assert oidc_client.get("/api/v1/me").status_code == 401


def test_callback_without_login_cookie(oidc_client: TestClient) -> None:
    response = oidc_client.get("/auth/callback?code=c1&state=s", follow_redirects=False)
    assert response.status_code == 400


# --- profile ---------------------------------------------------------------------------------


def test_profile_comes_from_the_userinfo_endpoint(oidc_client: TestClient, idp: FakeIdP) -> None:
    _sign_in(oidc_client, idp)
    profile = oidc_client.get("/api/v1/me/profile").json()

    assert profile["source"] == "oidc"
    assert profile["fresh"] is True
    assert profile["username"] == "erika"
    assert profile["given_name"] == "Erika"
    assert profile["family_name"] == "Muster"
    assert profile["email_verified"] is True
    assert profile["locale"] == "de"
    # The identity provider's technical roles are left out.
    assert profile["roles"] == ["finance", "work-user"]
    assert profile["work_role"] == "work-user"
    assert profile["issuer"] == ISSUER
    assert profile["account_url"] == f"{ISSUER}/account"
    assert profile["signed_in_at"].startswith(time.strftime("%Y-%m-%d", time.gmtime()))
    assert profile["session_started_at"] < profile["session_expires_at"]
    # The access token went to the identity provider, never to the browser.
    assert idp.userinfo_calls[-1].startswith("Bearer eyJ")
    assert "eyJ" not in json.dumps(profile)


def test_profile_change_at_the_identity_provider_reaches_the_menu(
    oidc_client: TestClient, idp: FakeIdP
) -> None:
    _sign_in(oidc_client, idp)
    idp.userinfo = {**idp.userinfo, "name": "Erika Beispiel", "family_name": "Beispiel"}

    profile = oidc_client.get("/api/v1/me/profile").json()
    assert profile["name"] == "Erika Beispiel"
    assert oidc_client.get("/api/v1/me").json()["name"] == "Erika Beispiel"


def test_profile_falls_back_to_the_stored_copy(oidc_client: TestClient, idp: FakeIdP) -> None:
    _sign_in(oidc_client, idp)
    idp.userinfo_status = 503

    profile = oidc_client.get("/api/v1/me/profile").json()
    assert profile["fresh"] is False
    assert profile["username"] == "erika"
    assert profile["email"] == "erika@example.org"
    # The locale was only in the userinfo response, which did not come.
    assert profile["locale"] is None


def test_userinfo_for_another_subject_is_ignored(oidc_client: TestClient, idp: FakeIdP) -> None:
    _sign_in(oidc_client, idp)
    idp.userinfo = {**idp.userinfo, "sub": "user-2", "name": "Someone Else"}

    profile = oidc_client.get("/api/v1/me/profile").json()
    assert profile["fresh"] is False
    assert profile["name"] == "Erika Muster"


def test_profile_with_the_dev_sign_in(signed_in: TestClient) -> None:
    profile = signed_in.get("/api/v1/me/profile").json()
    assert profile["source"] == "dev"
    assert profile["name"] == "Dev User"
    assert profile["issuer"] is None
    assert profile["account_url"] is None
    assert profile["roles"] == ["work-user"]


def test_profile_claims_keep_only_known_claims_of_the_right_type() -> None:
    claims = profile_claims(
        {
            "sub": "user-1",
            "name": "  Erika  ",
            "email_verified": "true",
            "phone_number_verified": False,
            "updated_at": True,
            "auth_time": 1_700_000_000,
            "groups": ["b", "a", "a", 3, " "],
            "picture": "https://example.org/x.png",
            "realm_access": {"roles": ["admin"]},
        }
    )
    assert claims == {
        "name": "Erika",
        "phone_number_verified": False,
        "auth_time": 1_700_000_000,
        "groups": ["a", "b"],
    }


def test_account_url() -> None:
    def make(**values: Any) -> Settings:
        return Settings(secret_key=SECRET, oidc_client_secret="s", **values)

    assert make(oidc_issuer=ISSUER).account_url == f"{ISSUER}/account"
    assert make(oidc_issuer="https://login.example.org").account_url is None
    assert (
        make(oidc_issuer=ISSUER, oidc_account_url="https://me.example.org/").account_url
        == "https://me.example.org"
    )
    assert make(oidc_issuer=ISSUER, auth_mode="dev").account_url is None


# --- refresh ---------------------------------------------------------------------------------


def test_expired_access_token_is_refreshed_with_the_new_roles(
    oidc_client: TestClient, idp: FakeIdP
) -> None:
    _sign_in(oidc_client, idp)
    _run_out(oidc_client)
    idp.roles = ["work-user", "sales"]
    idp.profile = {**idp.profile, "name": "Erika Beispiel"}

    me = oidc_client.get("/api/v1/me").json()
    assert idp.refresh_calls() == 1
    refresh = idp.token_calls[-1]
    assert refresh["auth"] == "papaia-work:client-secret"
    assert refresh["form"]["refresh_token"] == ["r1"]
    assert me["roles"] == ["sales", "work-user"]
    assert me["name"] == "Erika Beispiel"

    # Fresh again until the new access token runs out; then the rotated refresh token is used.
    oidc_client.get("/api/v1/me")
    assert idp.refresh_calls() == 1
    _run_out(oidc_client)
    oidc_client.get("/api/v1/me")
    assert idp.token_calls[-1]["form"]["refresh_token"] == ["r2"]


def test_session_ended_at_the_identity_provider_ends_here(
    oidc_client: TestClient, idp: FakeIdP
) -> None:
    _sign_in(oidc_client, idp)
    _run_out(oidc_client)
    idp.refresh_error = "invalid_grant"

    response = oidc_client.get("/api/v1/me")
    assert response.status_code == 401
    assert response.json()["detail"] == "session_ended"
    idp.refresh_error = ""
    assert oidc_client.get("/api/v1/me").json()["detail"] == "not_signed_in"


def test_role_taken_away_at_the_identity_provider(oidc_client: TestClient, idp: FakeIdP) -> None:
    _sign_in(oidc_client, idp)
    _run_out(oidc_client)
    idp.roles = ["offline_access"]

    response = oidc_client.get("/api/v1/me")
    assert response.status_code == 403
    assert response.json()["detail"] == "missing_role"


def test_unreachable_identity_provider_keeps_the_session(
    oidc_client: TestClient, idp: FakeIdP
) -> None:
    _sign_in(oidc_client, idp)
    _run_out(oidc_client)
    idp.refresh_status = 503

    assert oidc_client.get("/api/v1/me").status_code == 200
    assert idp.refresh_calls() == 1
    # Not asked again on every request while it is down.
    assert oidc_client.get("/api/v1/me").status_code == 200
    assert idp.refresh_calls() == 1


def test_parallel_requests_refresh_once(oidc_client: TestClient, idp: FakeIdP) -> None:
    _sign_in(oidc_client, idp)
    _run_out(oidc_client)
    state = _state(oidc_client)
    cookie = oidc_client.cookies["work_session"]
    assert state.keeper is not None
    keeper = state.keeper

    async def both() -> None:
        principal = await state.sessions.resolve(cookie)
        assert principal is not None
        results = await asyncio.gather(keeper.keep_fresh(principal), keeper.keep_fresh(principal))
        assert all(r is not None for r in results)

    oidc_client.portal.call(both)  # type: ignore[union-attr]
    assert idp.refresh_calls() == 1


def test_tokens_stay_fresh_without_refresh(oidc_client: TestClient, idp: FakeIdP) -> None:
    _sign_in(oidc_client, idp)
    oidc_client.get("/api/v1/me")
    oidc_client.get("/api/v1/me/profile")
    assert idp.refresh_calls() == 0


# --- back-channel logout ---------------------------------------------------------------------


def _logout(client: TestClient, token: str) -> httpx.Response:
    return client.post(
        "/auth/backchannel-logout",
        content=f"logout_token={token}",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )


def test_back_channel_logout_ends_the_session(oidc_client: TestClient, idp: FakeIdP) -> None:
    _sign_in(oidc_client, idp)
    response = _logout(oidc_client, idp.logout_token())
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert oidc_client.get("/api/v1/me").status_code == 401


def test_back_channel_logout_of_another_session(oidc_client: TestClient, idp: FakeIdP) -> None:
    _sign_in(oidc_client, idp)
    assert _logout(oidc_client, idp.logout_token(sid="idp-session-2")).status_code == 200
    assert oidc_client.get("/api/v1/me").status_code == 200


def test_back_channel_logout_by_subject_ends_every_session(
    oidc_client: TestClient, idp: FakeIdP
) -> None:
    _sign_in(oidc_client, idp)
    assert _logout(oidc_client, idp.logout_token(sid=None)).status_code == 200
    assert oidc_client.get("/api/v1/me").status_code == 401


@pytest.mark.parametrize(
    "overrides",
    [
        {"aud": "another-client"},
        {"iss": "https://evil.test/realms/papaia"},
        {"events": {"something-else": {}}},
        {"nonce": "n"},
        {"jti": None},
        {"sub": None, "sid": None},
        {"exp": int(time.time()) - 600},
    ],
    ids=["audience", "issuer", "event", "nonce", "jti", "nobody", "expired"],
)
def test_back_channel_logout_refuses_bad_tokens(
    oidc_client: TestClient, idp: FakeIdP, overrides: dict[str, Any]
) -> None:
    _sign_in(oidc_client, idp)
    response = _logout(oidc_client, idp.logout_token(**overrides))
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_request"
    assert oidc_client.get("/api/v1/me").status_code == 200


def test_back_channel_logout_refuses_a_foreign_signature(
    oidc_client: TestClient, idp: FakeIdP
) -> None:
    _sign_in(oidc_client, idp)
    good = idp.logout_token()
    claims = jwt.decode(good, options={"verify_signature": False})
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert _logout(oidc_client, idp.sign(claims, other)).status_code == 400
    assert _logout(oidc_client, "").status_code == 400
    assert oidc_client.get("/api/v1/me").status_code == 200


def test_back_channel_logout_refuses_large_bodies(oidc_client: TestClient) -> None:
    assert _logout(oidc_client, "x" * 20_000).status_code == 400


def test_back_channel_logout_needs_oidc(client: TestClient) -> None:
    assert _logout(client, "anything").status_code == 400
