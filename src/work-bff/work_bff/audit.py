"""Audit rows of the workplace (papaia-kit, `papaia.audit/1`).

work-bff writes one row per write, send and delete into the outbox table `audit_outbox` of
work-db, through the kit's `AsyncAuditWriter`: in the transaction of the effect for changes of
its own data, right after the remote call for effects elsewhere (a sent mail, a tool of an MCP
server). Its own effects are `role: server` rows; a writing tool of an MCP server is a
`role: caller` row, and the server writes its own. A delivery loop sends the outbox to
papaia-audit over mutual TLS when a client certificate is configured; without one the rows stay
in the outbox until it is.

The kit's writer speaks to psycopg and aiosqlite connections. work-db runs on asyncpg, so a
small adapter hands the writer's statements to the SQLAlchemy connection of the session that
carries the effect.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from collections.abc import AsyncIterator, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Literal

import jwt
from papaia_kit.audit.outbox import Dialect
from papaia_kit.audit.transport import HttpsIngestTransport, ThreadedIngestTransport
from papaia_kit.audit.writer import AsyncAuditWriter
from papaia_kit.authz import Effect, IdentityKind, Principal, Request
from sqlalchemy import text
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from work_bff.auth.sessions import Principal as SessionPrincipal
from work_bff.config import Settings

logger = logging.getLogger(__name__)

AUDIT_FORMAT = "papaia.audit/1"
WRITER = "papaia-work"
CATALOG_ID = "work"
USER_ROLES = frozenset({"work-user"})
_PLACEHOLDER = re.compile(r"%s|\?")
# What `object_ref.id` of `papaia.audit/1` may hold.
_OBJECT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,255}")


class _Rows:
    """The part of a DB-API result the kit's writer reads."""

    def __init__(self, result: CursorResult[Any]) -> None:
        self._rows = list(result.fetchall()) if result.returns_rows else []

    async def fetchone(self) -> tuple[Any, ...] | None:
        return tuple(self._rows.pop(0)) if self._rows else None

    async def fetchall(self) -> list[tuple[Any, ...]]:
        rows, self._rows = self._rows, []
        return [tuple(row) for row in rows]


class SqlAlchemyAuditConnection:
    """`execute` and `commit` of the kit's `AsyncConnection` on a SQLAlchemy connection.

    The writer's statements are fixed text with positional placeholders (`%s` for
    PostgreSQL, `?` for SQLite); they become named parameters, so values always travel
    as parameters, whatever the driver's own style is.
    """

    def __init__(self, conn: AsyncConnection) -> None:
        self._conn = conn

    async def execute(self, sql: str, params: Sequence[Any] = (), /) -> _Rows:
        counter = iter(range(len(params) + 1))
        statement = _PLACEHOLDER.sub(lambda _m: f":p{next(counter)}", sql)
        values = {f"p{i}": value for i, value in enumerate(params)}
        result = await self._conn.execute(text(statement), values)
        return _Rows(result)

    async def commit(self) -> None:
        await self._conn.commit()


class _NoDelivery:
    """Stands in for the ingest while no client certificate is configured; never called."""

    async def send(self, body: bytes) -> bytes:  # pragma: no cover - the loop is not started
        raise RuntimeError("audit delivery is not configured")


class WorkAudit:
    """The outbox of work-db and, with a client certificate, its delivery to papaia-audit."""

    def __init__(self, settings: Settings, engine: AsyncEngine) -> None:
        self._engine = engine
        dialect: Dialect = "sqlite" if engine.dialect.name == "sqlite" else "postgres"
        cert, key, ca = settings.audit_cert_file, settings.audit_key_file, settings.audit_ca_file
        self.delivering = bool(cert)
        transport: Any = _NoDelivery()
        if cert:
            if not key or not ca:
                raise ValueError(
                    "WORK_AUDIT_CERT_FILE needs WORK_AUDIT_KEY_FILE and WORK_AUDIT_CA_FILE"
                )
            transport = ThreadedIngestTransport(
                HttpsIngestTransport(
                    cert_file=cert, key_file=key, ca_file=ca, url=settings.audit_url
                )
            )
        self._writer = AsyncAuditWriter(self._connect, transport, dialect=dialect)
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    @contextlib.asynccontextmanager
    async def _connect(self) -> AsyncIterator[SqlAlchemyAuditConnection]:
        async with self._engine.connect() as conn:
            yield SqlAlchemyAuditConnection(conn)

    async def start(self, *, deliver: bool = True) -> None:
        """Create the outbox and, with a client certificate, start the delivery (`deliver`
        False: commands of the core, which leave the rows to the running service)."""
        await self._writer.ensure_schema()
        if not deliver:
            return
        if self.delivering:
            self._task = asyncio.create_task(self._writer.run(self._stop))
        else:
            logger.warning(
                "audit rows stay in work-db: WORK_AUDIT_CERT_FILE is not set, so nothing is "
                "delivered to papaia-audit"
            )

    async def aclose(self) -> None:
        self._stop.set()
        if self._task is not None:
            await self._task

    async def record(self, db: AsyncSession, event: Mapping[str, Any]) -> int:
        """Add `event` to the outbox in the open transaction of `db`; return its number."""
        conn = await db.connection()
        return await self._writer.write(SqlAlchemyAuditConnection(conn), event)

    async def record_alone(self, event: Mapping[str, Any], sessionmaker: Any) -> int:
        """Add `event` in a transaction of its own (effects outside work-db, refusals)."""
        async with sessionmaker() as db, db.begin():
            return await self.record(db, event)


def _claims(access_token: object) -> dict[str, Any]:
    """Times of the session's access token (`iat`, `exp`, `auth_time`) for the audit row.

    The values only fill the token times of the row and never decide anything, so the
    signature is not checked here; an opaque or unreadable token gives no times.
    """
    if not isinstance(access_token, str) or access_token.count(".") != 2:
        return {}
    try:
        claims = jwt.decode(access_token, options={"verify_signature": False})
    except jwt.PyJWTError:
        return {}
    return claims if isinstance(claims, dict) else {}


def _epoch(moment: datetime) -> int:
    return int((moment if moment.tzinfo else moment.replace(tzinfo=UTC)).timestamp())


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def kit_principal(
    principal: SessionPrincipal,
    tokens: Mapping[str, Any],
    *,
    client_id: str,
    correlation_id: str,
) -> Principal:
    """The signed-in person as the kit's principal: a person acting through papaia-work."""
    claims = _claims(tokens.get("access_token"))
    created = _epoch(principal.created_at)
    expires = _epoch(principal.expires_at)
    return Principal(
        sub=principal.sub,
        person_id=principal.sub,
        identity_kind=IdentityKind.PERSON,
        azp=client_id,
        audience=client_id,
        roles=frozenset(principal.roles),
        issued_at=_int(claims.get("iat")) or created,
        expires_at=_int(claims.get("exp")) or expires,
        origin_azp=client_id,
        origin_source="azp",
        origin_asserted_by=None,
        correlation_id=correlation_id,
        auth_time=_int(claims.get("auth_time")),
        checked_at=int(time.time()),
    )


def kit_request(
    operation: str, effect: Effect, *, correlation_id: str, catalog_id: str = CATALOG_ID
) -> Request:
    """What work-bff is about to do, in the kit's terms (by default catalog entry `work`)."""
    return Request(
        catalog_id=catalog_id,
        operation=operation,
        effect=effect,
        correlation_id=correlation_id,
        roles=USER_ROLES,
    )


def _now() -> str:
    moment = datetime.now(UTC)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def caller_fields(principal: Principal) -> dict[str, Any]:
    """The identity part of a caller row (`role: caller`): who acts, without token times.

    Built from the principal's fields rather than `Principal.audit_fields()`, which is the
    server's part: `papaia.audit/1` allows token times in server rows only.
    """
    service = principal.identity_kind is IdentityKind.SERVICE
    return {
        "correlation_id": principal.correlation_id,
        "role": "caller",
        "sub": principal.sub,
        "identity_kind": principal.identity_kind.value,
        "service_account": principal.azp if service else None,
        "azp": principal.azp,
    }


def operation_event(
    principal: Principal,
    request: Request,
    *,
    result: str = "allowed",
    object_ref: Mapping[str, str] | None = None,
    error_code: str | None = None,
    detail: Mapping[str, Any] | None = None,
    role: Literal["server", "caller"] = "server",
) -> dict[str, Any]:
    """One `papaia.audit/1` operation row; names objects and counts, never contents.

    `role="server"` for an effect work-bff carries out itself, `role="caller"` for an operation
    it asks another server to carry out (a writing tool of an MCP server).
    """
    identity = caller_fields(principal) if role == "caller" else principal.audit_fields()
    event: dict[str, Any] = {
        "format": AUDIT_FORMAT,
        "time": _now(),
        "writer": WRITER,
        "result": result,
        "event": "operation",
        **identity,
        "catalog_id": request.catalog_id,
        "operation": request.operation,
        "effect": str(request.effect),
    }
    if object_ref is not None:
        event["object_ref"] = dict(object_ref)
    if error_code is not None:
        event["error_code"] = error_code
    if detail is not None:
        event["detail"] = dict(detail)
    return event


def service_event(
    account: str,
    *,
    operation: str,
    effect: str,
    correlation_id: str,
    object_ref: Mapping[str, str],
) -> dict[str, Any]:
    """The row of something the service `account` did without a person asking."""
    return {
        "format": AUDIT_FORMAT,
        "time": _now(),
        "writer": WRITER,
        "result": "allowed",
        "event": "operation",
        "correlation_id": correlation_id,
        "role": "server",
        "sub": account,
        "identity_kind": "service",
        "service_account": account,
        "azp": account,
        "catalog_id": CATALOG_ID,
        "operation": operation,
        "effect": effect,
        "object_ref": dict(object_ref),
    }


def service_deletion_event(
    account: str, *, operation: str, correlation_id: str, person: str, count: int
) -> dict[str, Any]:
    """The row of conversations deleted without the person asking: by the retention period or a
    command of the core. The service `account` acted; `person` is whose data went. Names no
    conversation and no content."""
    event: dict[str, Any] = {
        "format": AUDIT_FORMAT,
        "time": _now(),
        "writer": WRITER,
        "result": "allowed",
        "event": "operation",
        "correlation_id": correlation_id,
        "role": "server",
        "sub": account,
        "identity_kind": "service",
        "service_account": account,
        "azp": account,
        "catalog_id": CATALOG_ID,
        "operation": operation,
        "effect": "delete",
        "detail": {"count": count},
    }
    if _OBJECT_ID.fullmatch(person):
        event["object_ref"] = {"type": "person", "id": person}
    return event
