"""Token exchange through papaia-kit (`papaia_kit.exchange`) for the MCP identity mode `exchange`.

The kit's `ExchangeClient` builds every exchange request: RFC 8693 with exactly one audience per
token (`audience=<a>`, `scope=aud-<a>`). It checks the issued token, caches it per person (`sub`)
and audience, bound to the subject token and never beyond the token's own lifetime, and drops a
person's tokens on `forget(sub)`; work-bff calls that whenever one of the person's sessions ends
(sign-out, back-channel logout, the identity provider ending it, expiry). A refusal because the
subject token is no longer active comes back as the error class `identity_revoked`.

- **Token endpoint**: the one of the identity provider's discovery document, read on first use.
- **Client authentication**: `client_secret_basic` with `WORK_OIDC_CLIENT_SECRET`, the kit's
  fallback while `private_key_jwt` is not available; work-bff has no signing key of its own yet.
- **Transport**: httpx with the TLS settings of the sign-in (`WORK_OIDC_CA_FILE`), no redirects,
  at most 64 KiB read. The kit's client is synchronous and runs in a worker thread.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import ssl
import time
from collections.abc import Callable, Mapping

import anyio
import httpx
from papaia_kit.errors import ErrorClass, normalize_correlation_id
from papaia_kit.exchange import ClientSecret, ExchangeClient, ExchangedToken, ExchangeError

from work_bff.auth.oidc import OIDCClient, OIDCError

logger = logging.getLogger(__name__)

MAX_RESPONSE = 64 * 1024


class HttpxTransport:
    """The kit's exchange transport (`post_form`) on httpx."""

    def __init__(
        self, *, ca_file: str | None = None, transport: httpx.BaseTransport | None = None
    ) -> None:
        verify: ssl.SSLContext | bool = (
            ssl.create_default_context(cafile=ca_file) if ca_file else True
        )
        self._http = httpx.Client(verify=verify, transport=transport, follow_redirects=False)

    def post_form(
        self, url: str, form: Mapping[str, str], headers: Mapping[str, str], timeout: float
    ) -> tuple[int, bytes]:
        try:
            with self._http.stream(
                "POST", url, data=dict(form), headers=dict(headers), timeout=timeout
            ) as response:
                body = bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE:
                        raise OSError(f"response larger than {MAX_RESPONSE} bytes")
                return response.status_code, bytes(body)
        except httpx.HTTPError as exc:
            # The kit reports every failure below the status code as `upstream_unavailable`.
            raise OSError(type(exc).__name__) from None

    def close(self) -> None:
        self._http.close()


class TokenExchange:
    """papaia-work's exchange client of the kit, created on first use."""

    def __init__(
        self,
        oidc: OIDCClient,
        *,
        client_id: str,
        client_secret: str,
        ca_file: str | None = None,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._oidc = oidc
        self._client_id = client_id
        self._client_secret = client_secret
        self._transport = HttpxTransport(ca_file=ca_file, transport=transport)
        self._clock = clock
        self._client: ExchangeClient | None = None
        self._lock = asyncio.Lock()

    async def _ready(self, correlation_id: str | None) -> ExchangeClient:
        if self._client is not None:
            return self._client
        async with self._lock:
            if self._client is None:
                cid = normalize_correlation_id(correlation_id)
                try:
                    endpoint = await self._oidc.token_endpoint()
                except OIDCError as exc:
                    logger.warning("token exchange: %s correlation_id=%s", exc, cid)
                    raise ExchangeError(
                        ErrorClass.UPSTREAM_UNAVAILABLE,
                        "issuer_unreachable",
                        audience=None,
                        correlation_id=cid,
                    ) from None
                try:
                    self._client = ExchangeClient(
                        token_endpoint=endpoint,
                        client_id=self._client_id,
                        auth=ClientSecret(self._client_secret),
                        transport=self._transport,
                        clock=self._clock,
                    )
                except (TypeError, ValueError) as exc:
                    # A client id the naming register refuses, or an unusable endpoint.
                    logger.error("token exchange not usable: %s correlation_id=%s", exc, cid)
                    raise ExchangeError(
                        ErrorClass.INTERNAL_ERROR,
                        "client_not_usable",
                        audience=None,
                        correlation_id=cid,
                    ) from None
            return self._client

    async def client(self, correlation_id: str | None = None) -> ExchangeClient:
        """The kit's synchronous client, for callers that exchange inside a worker thread of
        their own (the preferences of the frame); raises `ExchangeError` like `token`."""
        return await self._ready(correlation_id)

    async def token(
        self, subject_token: str, audience: str, *, correlation_id: str | None = None
    ) -> ExchangedToken:
        """A token for `audience` alone in exchange for the person's access token."""
        client = await self._ready(correlation_id)
        call = functools.partial(
            client.exchange, subject_token, audience, correlation_id=correlation_id
        )
        return await anyio.to_thread.run_sync(call)

    def forget(self, sub: str) -> None:
        """Drop every exchanged token of the person."""
        if self._client is not None:
            self._client.forget(sub)

    def close(self) -> None:
        self._transport.close()
