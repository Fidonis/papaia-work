"""`Idempotency-Key` of the module API: every write of papaia Me carries one.

The key is kept per person, method and path for 24 hours (table `me_requests`). A repeat with
the same key and the same body answers the first answer again and does nothing a second time;
the same key with another body, or while the first request still runs, answers `409 conflict`.
The first answer is stored in the transaction of the write itself, so a write and its answer are
kept together or not at all. A request that fails gives its key back. Values of content fields
(`content: true`, the notes) are never stored here: a repeat takes them from the current state.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from fastapi import Request as HttpRequest
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff.db import MeRequest, as_utc, utcnow
from work_bff.me.access import MeError, malformed

KEEP = timedelta(hours=24)
# A first request that has not finished after this time counts as lost (a restart).
RUNNING_LIMIT = timedelta(seconds=120)
# A UUID as a structured-field string; the unquoted form is accepted as well.
_KEY = re.compile(
    r'"?([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"?'
)
MAX_BODY_BYTES = 64 * 1024


def idempotency_key(request: HttpRequest) -> str:
    raw = request.headers.get("idempotency-key")
    match = _KEY.fullmatch(raw.strip()) if raw is not None else None
    if match is None:
        raise malformed("Idempotency-Key missing or not a UUID")
    return match.group(1).lower()


async def json_body(request: HttpRequest, *, required: bool) -> Any:
    """The parsed body; None for an empty body that is not `required`."""
    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        raise malformed("body too large")
    if not raw.strip():
        if required:
            raise malformed("no body")
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise malformed("body is not JSON") from None


def body_hash(body: Any) -> str:
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class Claim:
    sub: str
    method: str
    path: str
    key: str
    body_hash: str

    @property
    def primary_key(self) -> tuple[str, str, str, str]:
        return (self.sub, self.method, self.path, self.key)


@dataclass(frozen=True, slots=True)
class Stored:
    """The first answer to a key."""

    status: int
    body: dict[str, Any]


def _conflict(cause: str) -> MeError:
    return MeError(409, "conflict", cause=cause)


async def claim(sessionmaker: async_sessionmaker[AsyncSession], claimed: Claim) -> Stored | None:
    """Take the key for this request; the stored first answer when it is a repeat."""
    now = utcnow()
    try:
        async with sessionmaker() as db, db.begin():
            await db.execute(delete(MeRequest).where(MeRequest.created_at < now - KEEP))
            row = await db.get(MeRequest, claimed.primary_key)
            if row is not None:
                if row.body_hash != claimed.body_hash:
                    raise _conflict("key used for another request")
                if row.done and row.status is not None and row.response is not None:
                    return Stored(row.status, dict(row.response))
                if as_utc(row.created_at) > now - RUNNING_LIMIT:
                    raise _conflict("first request still runs")
                # The first request was lost: this one takes over.
                row.created_at = now
                return None
            db.add(
                MeRequest(
                    sub=claimed.sub,
                    method=claimed.method,
                    path=claimed.path,
                    key=claimed.key,
                    body_hash=claimed.body_hash,
                    done=False,
                    created_at=now,
                )
            )
    except IntegrityError:
        # Another request took the same key in the meantime.
        raise _conflict("first request still runs") from None
    return None


async def complete(db: AsyncSession, claimed: Claim, status: int, body: dict[str, Any]) -> None:
    """Store the first answer in the open transaction of the write."""
    row = await db.get(MeRequest, claimed.primary_key)
    if row is None:  # pragma: no cover - only after 24 hours in the middle of a request
        row = MeRequest(
            sub=claimed.sub,
            method=claimed.method,
            path=claimed.path,
            key=claimed.key,
            body_hash=claimed.body_hash,
        )
        db.add(row)
    row.done = True
    row.status = status
    row.response = body


async def release(sessionmaker: async_sessionmaker[AsyncSession], claimed: Claim) -> None:
    """Give the key back after a request that changed nothing."""
    async with sessionmaker() as db, db.begin():
        row = await db.get(MeRequest, claimed.primary_key)
        if row is not None and not row.done:
            await db.delete(row)
