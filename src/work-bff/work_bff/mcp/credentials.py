"""A person's provider tokens and personal keys (W2 §11.4, D23).

Stored in work-db, encrypted with WORK_MCP_CREDENTIALS_KEY, until the core's connection
registry can hold them. `CredentialStore` is the seam for that move, as `MailService` is for
the mail accounts.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff.db import McpCredential, as_utc, utcnow
from work_bff.erasure.applied import store_applied
from work_bff.security import SecretBox


@dataclass(frozen=True, slots=True)
class Credential:
    sub: str
    server_id: str
    kind: str  # oauth | key
    secrets: dict[str, Any]
    account: str
    scopes: str
    connected_at: datetime
    last_used_at: datetime | None


class CredentialStore(Protocol):
    async def get(self, sub: str, server_id: str) -> Credential | None: ...

    async def put(
        self,
        sub: str,
        server_id: str,
        *,
        kind: str,
        secrets: dict[str, Any],
        account: str = "",
        scopes: str = "",
    ) -> None: ...

    async def touch(self, sub: str, server_id: str) -> None: ...

    async def delete(self, sub: str, server_id: str, *, journal_seq: int | None = None) -> bool: ...

    async def delete_server(self, server_id: str) -> int: ...

    async def list_for(self, sub: str) -> list[Credential]: ...

    async def count(self, server_id: str) -> int: ...


class DbCredentialStore:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], box: SecretBox) -> None:
        self._sessionmaker = sessionmaker
        self._box = box

    def _out(self, row: McpCredential) -> Credential:
        return Credential(
            sub=row.sub,
            server_id=row.server_id,
            kind=row.kind,
            secrets=self._box.decrypt_json(row.secrets) or {},
            account=row.account,
            scopes=row.scopes,
            connected_at=as_utc(row.connected_at),
            last_used_at=as_utc(row.last_used_at) if row.last_used_at else None,
        )

    async def get(self, sub: str, server_id: str) -> Credential | None:
        async with self._sessionmaker() as db:
            row = await db.get(McpCredential, (sub, server_id))
        return self._out(row) if row else None

    async def put(
        self,
        sub: str,
        server_id: str,
        *,
        kind: str,
        secrets: dict[str, Any],
        account: str = "",
        scopes: str = "",
    ) -> None:
        sealed = self._box.encrypt_json(secrets)
        async with self._sessionmaker() as db, db.begin():
            row = await db.get(McpCredential, (sub, server_id))
            if row is None:
                db.add(
                    McpCredential(
                        sub=sub,
                        server_id=server_id,
                        kind=kind,
                        secrets=sealed,
                        account=account,
                        scopes=scopes,
                    )
                )
                return
            # A refresh keeps the account and the time of the first connection.
            row.kind = kind
            row.secrets = sealed
            row.account = account or row.account
            row.scopes = scopes or row.scopes

    async def touch(self, sub: str, server_id: str) -> None:
        async with self._sessionmaker() as db, db.begin():
            row = await db.get(McpCredential, (sub, server_id))
            if row is not None:
                row.last_used_at = utcnow()

    async def delete(self, sub: str, server_id: str, *, journal_seq: int | None = None) -> bool:
        async with self._sessionmaker() as db, db.begin():
            result = await db.execute(
                delete(McpCredential).where(
                    McpCredential.sub == sub, McpCredential.server_id == server_id
                )
            )
            # The line of the erasure journal written for this deletion, if there is one.
            await store_applied(db, journal_seq)
        return bool(getattr(result, "rowcount", 0))

    async def delete_server(self, server_id: str) -> int:
        async with self._sessionmaker() as db, db.begin():
            result = await db.execute(
                delete(McpCredential).where(McpCredential.server_id == server_id)
            )
        return int(getattr(result, "rowcount", 0) or 0)

    async def list_for(self, sub: str) -> list[Credential]:
        async with self._sessionmaker() as db:
            rows = await db.scalars(select(McpCredential).where(McpCredential.sub == sub))
            return [self._out(r) for r in rows]

    async def count(self, server_id: str) -> int:
        async with self._sessionmaker() as db:
            value = await db.scalar(
                select(func.count())
                .select_from(McpCredential)
                .where(McpCredential.server_id == server_id)
            )
        return int(value or 0)
