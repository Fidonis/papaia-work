"""The identity mode `exchange` on the kit's token exchange (`papaia_kit.exchange`): one audience
per token, the cache, forgetting a person's tokens when a session ends, and revocation."""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient
from papaia_kit.correlation import CORRELATION_HEADER
from papaia_kit.exchange import CACHE_MARGIN, GRANT_TYPE

from conftest import assert_envelope
from mcpfakes import (
    ACCESS_TOKEN_TYPE,
    ISSUER,
    FakeIssuer,
    FakeMcpServer,
    Router,
    exchanged_for,
    public_resolver,
    tool,
)
from test_mcp import (
    KEY,
    SECRET,
    admin_servers,
    approve,
    catalogue,
    entry,
    exchange_settings,
    operation,
    sign_in,
)
from work_bff.auth.exchange import TokenExchange
from work_bff.auth.oidc import OIDCClient

# An add-on's entry in the platform catalogue: reached by exchange with its audience.
EXCHANGE_CATALOGUE: dict[str, Any] = catalogue(
    entry(
        "paperless",
        "http://paperless-mcp:8000/mcp",
        provider="paperless",
        version="0.2.0",
        operations=[operation("search_documents"), operation("add_note", "write")],
    )
)


@pytest.fixture
def issuer() -> FakeIssuer:
    return FakeIssuer()


@pytest.fixture
def paperless() -> FakeMcpServer:
    return FakeMcpServer(
        [tool("search_documents"), tool("add_note", read_only=False)],
        check=exchanged_for("mcp-paperless"),
    )


@pytest.fixture
def exchange_client(
    make_client: Callable[..., TestClient],
    issuer: FakeIssuer,
    paperless: FakeMcpServer,
    tmp_path: Path,
) -> TestClient:
    config = tmp_path / "services.json"
    config.write_text(json.dumps(EXCHANGE_CATALOGUE), encoding="utf-8")
    router = Router()
    router.add("paperless-mcp", paperless.handler)
    client = make_client(
        mcp_transport=router.transport(),
        mcp_resolver=public_resolver,
        mcp_directory_file=str(config),
        mcp_credentials_key=KEY,
        **exchange_settings(issuer),
    )
    sign_in(client, token=issuer.person_token())
    return client


def test_exchange_asks_for_one_audience(
    exchange_client: TestClient, issuer: FakeIssuer, paperless: FakeMcpServer
) -> None:
    assert admin_servers(exchange_client)["paperless"]["mode"] == "exchange"
    server_id = admin_servers(exchange_client)["paperless"]["id"]
    response = exchange_client.post(
        f"/api/v1/admin/mcp/servers/{server_id}/discover",
        headers={CORRELATION_HEADER: "work-exchange-0001"},
    )
    assert response.status_code == 200, response.text

    (form,) = issuer.exchanges
    assert form == {
        "grant_type": [GRANT_TYPE],
        "subject_token": [issuer.subjects[0]],
        "subject_token_type": [ACCESS_TOKEN_TYPE],
        "requested_token_type": [ACCESS_TOKEN_TYPE],
        "audience": ["mcp-paperless"],
        "scope": ["aud-mcp-paperless"],
    }
    headers = issuer.exchange_headers[0]
    # The kit's fallback client authentication: the client secret as HTTP Basic.
    basic = base64.b64encode(f"papaia-work:{SECRET}".encode()).decode()
    assert headers["authorization"] == f"Basic {basic}"
    assert headers[CORRELATION_HEADER] == "work-exchange-0001"
    # The server received the exchanged token: one audience, issued to papaia-work.
    token = next(a for a in reversed(paperless.authorizations) if a)
    claims = jwt.decode(token.removeprefix("Bearer "), options={"verify_signature": False})
    assert (claims["aud"], claims["azp"], claims["sub"]) == (
        "mcp-paperless",
        "papaia-work",
        "dev-user",
    )


def test_exchanged_tokens_are_reused(
    exchange_client: TestClient, issuer: FakeIssuer, paperless: FakeMcpServer
) -> None:
    approve(exchange_client, "paperless", ["search_documents"])
    assert len(issuer.exchanges) == 1
    for _ in range(2):
        [server] = exchange_client.get("/api/v1/mcp/servers?refresh=true").json()["items"]
        assert server["state"] == "connected"
    # Listed again as the person with the same session token: no new exchange.
    assert len(issuer.exchanges) == 1


def _list_again(client: TestClient, issuer: FakeIssuer) -> None:
    """A new session with the same access token as before, whose cached token would still be
    usable unless it was forgotten."""
    sign_in(client, token=issuer.subjects[0])
    [server] = client.get("/api/v1/mcp/servers?refresh=true").json()["items"]
    assert server["state"] == "connected"


def test_signing_out_forgets_the_exchanged_tokens(
    exchange_client: TestClient, issuer: FakeIssuer
) -> None:
    approve(exchange_client, "paperless", ["search_documents"])
    csrf = exchange_client.headers["X-CSRF-Token"]
    response = exchange_client.post("/auth/logout", data={"pk_csrf": csrf}, follow_redirects=False)
    assert response.status_code == 303
    _list_again(exchange_client, issuer)
    assert len(issuer.exchanges) == 2


def test_back_channel_logout_forgets_the_exchanged_tokens(
    exchange_client: TestClient, issuer: FakeIssuer
) -> None:
    approve(exchange_client, "paperless", ["search_documents"])
    response = exchange_client.post(
        "/auth/backchannel-logout",
        content=f"logout_token={issuer.logout_token()}",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert response.status_code == 200
    assert exchange_client.get("/api/v1/me").status_code == 401
    _list_again(exchange_client, issuer)
    assert len(issuer.exchanges) == 2


def test_a_revoked_identity_answers_identity_revoked(
    exchange_client: TestClient, issuer: FakeIssuer
) -> None:
    issuer.refuse = "invalid_token"
    server_id = admin_servers(exchange_client)["paperless"]["id"]
    response = exchange_client.post(f"/api/v1/admin/mcp/servers/{server_id}/discover")
    body = assert_envelope(response, "PK-IDENTITY-001", 401)
    assert body["class"] == "identity_revoked"
    assert "invalid_token" not in response.text


def test_a_revoked_identity_shows_on_the_server(
    exchange_client: TestClient, issuer: FakeIssuer
) -> None:
    approve(exchange_client, "paperless", ["search_documents"])
    sign_in(exchange_client, token=issuer.person_token())
    issuer.refuse = "invalid_grant"
    [server] = exchange_client.get("/api/v1/mcp/servers?refresh=true").json()["items"]
    assert (server["state"], server["detail"]) == ("error", "identity_revoked")


async def test_exchanged_tokens_live_no_longer_than_their_lifetime() -> None:
    issuer = FakeIssuer()
    # The token runs out after 60 s although the answer says 300 s: the earlier time counts.
    issuer.lifetime = 60
    idp = httpx.MockTransport(issuer.handler)
    oidc = OIDCClient(
        issuer=ISSUER,
        client_id="papaia-work",
        client_secret=SECRET,
        redirect_uri="https://work.example.org/auth/callback",
        scope="openid",
        transport=idp,
    )
    start = time.time()
    now = [start]
    exchange = TokenExchange(
        oidc, client_id="papaia-work", client_secret=SECRET, transport=idp, clock=lambda: now[0]
    )
    subject = issuer.person_token(lifetime=3600)
    try:
        first = await exchange.token(subject, "mcp-paperless")
        now[0] = start + 60 - CACHE_MARGIN - 3
        assert (await exchange.token(subject, "mcp-paperless")).access_token == first.access_token
        assert len(issuer.exchanges) == 1

        now[0] = start + 60 - CACHE_MARGIN + 1
        renewed = await exchange.token(subject, "mcp-paperless")
        assert renewed.access_token != first.access_token
        assert len(issuer.exchanges) == 2

        # Another audience is a token of its own; `forget` drops all of the person's.
        await exchange.token(subject, "mcp-qdrant")
        assert issuer.exchanges[-1]["audience"] == ["mcp-qdrant"]
        assert issuer.exchanges[-1]["scope"] == ["aud-mcp-qdrant"]
        exchange.forget("dev-user")
        await exchange.token(subject, "mcp-paperless")
        assert len(issuer.exchanges) == 4
    finally:
        exchange.close()
        await oidc.aclose()
