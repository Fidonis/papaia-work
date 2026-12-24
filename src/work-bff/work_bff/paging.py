"""Keyset pagination of conversations.

A page token names the last row of a page by its id and the time of its last change. The next
page starts after it, however the rows before it change; under an order by name, whose key is read
again, the time tells whether that row is still where it was. A token never carries text of
the person: a page token of a list stands in the address, which proxies log. It is opaque to the
browser and checked on the way back; `kind` names the order it belongs to.
"""

from __future__ import annotations

import base64
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy import ColumnElement, literal, tuple_
from sqlalchemy.orm import InstrumentedAttribute

TOKEN_MAX = 200


@dataclass(frozen=True, slots=True)
class Position:
    id: str
    at: datetime | None = None  # the time of the row's last change


def encode(kind: str, position: Position) -> str:
    at = None if position.at is None else position.at.isoformat()
    raw = json.dumps([kind, at, position.id]).encode()
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def bad_page_token() -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="bad_page_token")


def decode(kind: str, token: str, *, timed: bool) -> Position:
    """The position `token` names; `timed`: with a time. 422 for a token of another order or one
    that was not made here."""
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        named, at, ident = json.loads(raw)
        if named != kind or isinstance(at, str) != timed:
            raise ValueError("kind")
        # Only an id as `db.new_id` writes it reaches the database.
        if str(uuid.UUID(ident)) != ident:
            raise ValueError("id")
        return Position(ident, datetime.fromisoformat(at).astimezone(UTC) if timed else None)
    except (ValueError, TypeError, AttributeError, OverflowError, RecursionError):
        raise bad_page_token() from None


def after[T](
    key: ColumnElement[T] | InstrumentedAttribute[T],
    id_column: InstrumentedAttribute[str],
    value: T,
    ident: str,
    *,
    descending: bool,
) -> ColumnElement[bool]:
    """The rows that follow the row (`value`, `ident`) in the order by (`key`, `id_column`)."""
    here = tuple_(key, id_column)
    there = tuple_(literal(value, key.type), literal(ident, id_column.type))
    return here < there if descending else here > there
