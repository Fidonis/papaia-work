"""The start gate in front of every request: while work-db is behind the erasure journal, work-bff
answers 503 (`PK-UPSTREAM-001`, retry after 60 s) to everything but `/healthz`, which reports
`down`, and `/metrics`, which reads nothing of work-db. A plain ASGI middleware, so streamed
answers pass unbuffered."""

from __future__ import annotations

import json

from starlette.types import ASGIApp, Receive, Scope, Send

from work_bff.correlation import current_correlation_id

OPEN_PATHS = frozenset({"/healthz", "/metrics"})


class ErasureGateMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path") in OPEN_PATHS:
            await self.app(scope, receive, send)
            return
        state = getattr(scope["app"].state, "work", None) if "app" in scope else None
        erasure = getattr(state, "erasure", None)
        if erasure is None or erasure.gate.ready:
            await self.app(scope, receive, send)
            return
        from papaia_kit.erasure import ModuleNotReadyError

        envelope = ModuleNotReadyError(erasure.gate.last).envelope(current_correlation_id())
        body = json.dumps(envelope.to_dict()).encode()
        # The envelope's headers carry the content type and Retry-After.
        named = {k.lower(): v for k, v in envelope.http_headers().items()}
        named.setdefault("content-type", "application/problem+json")
        named["content-length"] = str(len(body))
        headers = [(k.encode("latin-1"), v.encode("latin-1")) for k, v in named.items()]
        await send({"type": "http.response.start", "status": 503, "headers": headers})
        await send({"type": "http.response.body", "body": body})
