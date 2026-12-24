"""Exception handlers: every error answer is the kit's envelope (`application/problem+json`).

The envelope carries a code, its class, the status and the request's correlation id; title,
message and hint come from the kit's catalogue in the person's language. Internal codes and
details are logged with the correlation id, so that support finds the cause from the id a person
reads out ("Kennung").
"""

from __future__ import annotations

import logging
from collections.abc import Mapping

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from papaia_kit.correlation import CORRELATION_HEADER
from papaia_kit.errors import CONTENT_TYPE, ErrorClass, ErrorEnvelope, build_envelope
from papaia_kit.ui.prefs import language_from_accept
from starlette.exceptions import HTTPException as StarletteHTTPException

from work_bff.analysis.dataset import DatasetError
from work_bff.correlation import request_correlation_id
from work_bff.engine.llm import LLMError
from work_bff.engine.turns import TurnError
from work_bff.erasure import JournalWriteError
from work_bff.errors import TABLE, Path, Source, Target, WorkError, by_status, translate
from work_bff.files.extract import FileRefused
from work_bff.mail.model import MailError
from work_bff.mcp.model import McpError

logger = logging.getLogger("work_bff.errors")


def language(request: Request) -> str:
    """`de` or `en`: work-web sends the person's language as `Accept-Language`."""
    return language_from_accept(request.headers.get("accept-language"))


def refusal(
    request: Request,
    target: Target,
    *,
    cause: str = "",
    detail: str = "",
    contract_code: str | None = None,
) -> ErrorEnvelope:
    """The envelope of an error, logged with the request's correlation id; also for an error
    inside a stream, which has answered 200 already."""
    correlation_id = request_correlation_id(request)
    envelope = build_envelope(
        target.code,
        correlation_id=correlation_id,
        lang=language(request),
        status=target.status,
        contract_code=contract_code,
    )
    # A session that ended is routine; everything else is what support may be asked about.
    if envelope.error_class is ErrorClass.UNAUTHENTICATED:
        level = logging.DEBUG
    elif envelope.status >= 500:
        level = logging.WARNING
    else:
        level = logging.INFO
    logger.log(
        level,
        "%s %s answered %d %s (%s) correlation_id=%s%s",
        request.method,
        request.url.path,
        envelope.status,
        envelope.code,
        cause or "-",
        correlation_id,
        f": {detail}" if detail else "",
    )
    return envelope


def file_refusal(request: Request, exc: FileRefused) -> ErrorEnvelope:
    return refusal(
        request,
        translate(Source.FILE, exc.code),
        cause=f"file:{exc.code}",
        detail=exc.detail[:300],
        contract_code=exc.code,
    )


def problem(
    request: Request,
    target: Target,
    *,
    cause: str = "",
    detail: str = "",
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    return _response(request, refusal(request, target, cause=cause, detail=detail), headers)


def _response(
    request: Request, envelope: ErrorEnvelope, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    correlation_id = request_correlation_id(request)
    sent = {**(headers or {}), **envelope.http_headers(), CORRELATION_HEADER: correlation_id}
    return JSONResponse(
        envelope.to_dict(), status_code=envelope.status, headers=sent, media_type=CONTENT_TYPE
    )


def install(app: FastAPI) -> None:
    @app.exception_handler(WorkError)
    async def _work(request: Request, exc: WorkError) -> JSONResponse:
        return problem(request, exc.target, cause=exc.internal, detail=exc.detail)

    @app.exception_handler(FileRefused)
    async def _file(request: Request, exc: FileRefused) -> JSONResponse:
        return _response(request, file_refusal(request, exc))

    @app.exception_handler(JournalWriteError)
    async def _journal(request: Request, exc: JournalWriteError) -> JSONResponse:
        # Nothing was deleted: the line of the erasure journal could not be written.
        return problem(
            request, Target("PK-UPSTREAM-001", 503), cause="erasure journal not writable"
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        # Routes raise with an internal code; the framework's own answers (route not found,
        # method not allowed) carry only their status.
        code = exc.detail if isinstance(exc.detail, str) else ""
        target = TABLE.get((Source.HTTP, code, Path.ANY)) or by_status(exc.status_code)
        # Headers of the framework answer (Allow, WWW-Authenticate) stay.
        return problem(
            request, target, cause=f"{exc.status_code} {code}".strip(), headers=exc.headers
        )

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Where and what kind, never the values: they are the person's input.
        fields = ", ".join(
            f"{'.'.join(str(part) for part in error.get('loc', ()))} {error.get('type', '')}"
            for error in exc.errors()
        )
        return problem(request, Target("PK-INPUT-001"), cause="validation", detail=fields[:500])

    @app.exception_handler(MailError)
    async def _mail(request: Request, exc: MailError) -> JSONResponse:
        target = translate(Source.MAIL, exc.code, status=exc.status)
        return problem(request, target, cause=f"mail:{exc.code}", detail=exc.detail)

    @app.exception_handler(McpError)
    async def _mcp(request: Request, exc: McpError) -> JSONResponse:
        target = translate(Source.MCP, exc.code, status=exc.status)
        return problem(request, target, cause=f"mcp:{exc.code}", detail=exc.detail)

    @app.exception_handler(LLMError)
    async def _llm(request: Request, exc: LLMError) -> JSONResponse:
        # Calls are handled where they are made; what is left reads the list of models.
        target = translate(Source.LLM, exc.code, Path.MODEL_LIST, status=exc.status)
        return problem(request, target, cause=f"llm:{exc.code}", detail=exc.detail[:300])

    @app.exception_handler(TurnError)
    async def _turn(request: Request, exc: TurnError) -> JSONResponse:
        target = translate(Source.TURN, exc.code, status=exc.status)
        return problem(request, target, cause=f"turn:{exc.code}")

    @app.exception_handler(DatasetError)
    async def _dataset(request: Request, exc: DatasetError) -> JSONResponse:
        target = translate(Source.DATASET, exc.code, status=exc.status)
        return problem(request, target, cause=f"dataset:{exc.code}")

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, exc: Exception) -> JSONResponse:
        logger.exception(
            "%s %s failed unexpectedly correlation_id=%s",
            request.method,
            request.url.path,
            request_correlation_id(request),
            exc_info=exc,
        )
        return problem(request, Target("PK-INTERNAL-001"), cause=type(exc).__name__)
