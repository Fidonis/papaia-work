"""Undo of a replaced settings group (contract: an undo token valid 15 s, single use)."""

from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

UNDO_SECONDS = 15.0


@dataclass(frozen=True, slots=True)
class UndoEntry:
    sub: str
    group_id: str
    etag_after: str
    previous: dict[str, Any]
    expires: float


class UndoRegistry:
    """Undo tokens of replaced settings groups: 15 s, single use, bound to the person and the
    state the write left. Kept in memory: the previous values never reach a table, and a
    restart ends every undo."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._entries: dict[str, UndoEntry] = {}
        self._lock = threading.Lock()

    def add(self, sub: str, group_id: str, etag_after: str, previous: Mapping[str, Any]) -> str:
        token = secrets.token_urlsafe(24)
        now = self._clock()
        with self._lock:
            for old in [t for t, e in self._entries.items() if e.expires <= now]:
                del self._entries[old]
            self._entries[token] = UndoEntry(
                sub, group_id, etag_after, dict(previous), now + UNDO_SECONDS
            )
        return token

    def take(self, token: str, sub: str) -> UndoEntry | None:
        """The entry of `token`, used up; None after 15 s, a second use or for another person."""
        with self._lock:
            entry = self._entries.pop(token, None)
        if entry is None or entry.expires <= self._clock() or entry.sub != sub:
            return None
        return entry
