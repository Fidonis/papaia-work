"""The correlation id of a request (papaia-kit, `papaia_kit.correlation`).

work-bff accepts the id of an incoming request or replaces a missing or invalid one with a new
UUIDv7, returns it in the response header `X-Papaia-Correlation-Id`, and sends it on every call
to a service of the installation made while the request runs (LiteLLM, MCP servers on the
internal network). Error envelopes and audit rows take it from here as well.
"""

from __future__ import annotations

from contextvars import ContextVar

import httpx
from papaia_kit.correlation import (
    CORRELATION_HEADER,
    correlation_headers,
    correlation_id_from_headers,
    new_correlation_id,
)
from starlette.requests import HTTPConnection
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_HEADER = CORRELATION_HEADER.lower().encode("latin-1")
_STATE_KEY = "work_correlation_id"
_current: ContextVar[str | None] = ContextVar("work_correlation_id", default=None)


def current_correlation_id() -> str | None:
    """The accepted correlation id of the request being handled, if any."""
    return _current.get()


def request_correlation_id(request: HTTPConnection) -> str:
    """The correlation id of `request`, also where the context has already ended: the handler of
    unexpected failures runs outside the middleware."""
    found = _current.get() or request.scope.get("state", {}).get(_STATE_KEY)
    return str(found) if found else new_correlation_id()


class CorrelationMiddleware:
    """Accepts or replaces the correlation id and returns it with the response.

    A plain ASGI middleware, so that streamed answers (server-sent events) are passed on
    unbuffered, and the id stays set until the stream has ended.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = [
            (name.decode("latin-1"), value.decode("latin-1"))
            for name, value in scope.get("headers", [])
        ]
        correlation_id = correlation_id_from_headers(headers)
        token = _current.set(correlation_id)
        scope.setdefault("state", {})[_STATE_KEY] = correlation_id

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                raw = [(k, v) for k, v in message.get("headers", []) if k.lower() != _HEADER]
                raw.append((CORRELATION_HEADER.encode("latin-1"), correlation_id.encode("ascii")))
                message = {**message, "headers": raw}
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            _current.reset(token)


async def add_correlation_header(request: httpx.Request) -> None:
    """httpx request hook for clients that call services of the installation."""
    correlation_id = _current.get()
    if correlation_id is not None:
        request.headers.update(correlation_headers(correlation_id))
