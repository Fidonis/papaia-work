"""Thumbs up and down on answers, passed on to the telemetry add-on (trace contract, version 1).

Off unless the receiver of the traces (`work_bff.tracing`) has a secret for ratings too
(`WORK_RATINGS_SECRET_FILE`). A rating that leaves holds the trace id of the answer and `up`, `down`
or `withdrawn`: no person, no conversation, no content. Whether the person may rate the answer is
decided here; the receiver cannot tell.

**Which answers.** A finished one whose trace still counts: not in the mode `off`, and not from
before it was switched off. One trace has one rating. Where a write had to be confirmed, two stored
messages share a trace; the later one is the answer that gets the rating.

**Two places.** work-db keeps the rating with the answer, for the person's own view and export; it
goes with the conversation. What leaves waits in the memory of this process and is sent by a task of
its own, so nobody waits for the receiver. It is tried again for an hour, and lost with a restart.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable, Collection
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import httpx
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from work_bff.db import Message, MessageTool, PendingAction
from work_bff.tracing import (
    CLOSE_SECONDS,
    SEND_SECONDS,
    USER,
    SecretError,
    Tracer,
    open_client,
    read_secret,
)

if TYPE_CHECKING:
    from work_bff.state import AppState

logger = logging.getLogger(__name__)

Rating = Literal["up", "down", "withdrawn"]
# Whether a rating is sent again: not at all, behind the others, or after a pause of them all.
_Again = Literal["no", "after_others", "later"]

MAX_WAITING = 1000
# Seconds until a rating that was not taken is sent again; the pause doubles up to the longest.
FIRST_PAUSE = 1.0
LONGEST_PAUSE = 300.0
# Seconds after which a rating nobody took is dropped; the receiver waits no longer for a trace.
MAX_AGE = 3600.0
# Ratings that may fail in a row before the receiver gets a pause.
MAX_FAILED = 3
# Answers after which sending the same rating again does not help.
_REFUSED = frozenset({400, 404, 405, 413, 415, 422})
# An answer that may be due to this one rating: the others are still tried.
_FAILED = 500


async def _all_wanted(trace_ids: Collection[str]) -> Collection[str]:
    return trace_ids


def _now() -> float:
    return time.monotonic()


class RatingSender:
    """Sends ratings one after the other to the receiver, the newest of each trace alone."""

    def __init__(
        self,
        url: str,
        secret_file: str,
        *,
        ca_file: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._url = f"{url.rstrip('/')}/v1/ratings"
        self._secret_file = Path(secret_file)
        self._http = open_client(ca_file, transport)
        # By trace id, each with the time it was given. One stays here until it is taken, so a newer
        # one replaces it.
        self._waiting: dict[str, tuple[Rating, float]] = {}
        self._added = asyncio.Event()
        self._sending = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self._down = False
        self.dropped = 0
        # Which of these traces may still be rated: not one that is deleted at the receiver.
        self.wanted: Callable[[Collection[str]], Awaitable[Collection[str]]] = _all_wanted

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    def add(self, trace_id: str, rating: Rating) -> None:
        if trace_id not in self._waiting and len(self._waiting) >= MAX_WAITING:
            self.dropped += 1
            return
        self._waiting[trace_id] = (rating, _now())
        self._added.set()

    def resting(self) -> bool:
        """The secret cannot be used: nothing is sent."""
        try:
            read_secret(self._secret_file)
        except SecretError:
            return True
        return False

    async def _run(self) -> None:
        pause = FIRST_PAUSE
        while True:
            self._added.clear()
            if await self.flush():
                pause = FIRST_PAUSE
                await self._added.wait()
            else:
                # A new rating does not wait for the end of the pause.
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(pause):
                        await self._added.wait()
                pause = min(pause * 2, LONGEST_PAUSE)

    def _expire(self) -> None:
        old = [t for t, (_, given) in self._waiting.items() if _now() - given > MAX_AGE]
        for trace_id in old:
            del self._waiting[trace_id]
        if old:
            self.dropped += len(old)
            logger.warning("%d ratings dropped: not taken for too long", len(old))

    async def flush(self) -> bool:
        """Sends what waits; False while something is left that was not taken."""
        async with self._sending:
            self._expire()
            failed: set[str] = set()
            in_a_row = 0
            while self._waiting:
                trace_id, entry = next(iter(self._waiting.items()))
                if trace_id in failed:
                    return False  # each was tried
                try:
                    wanted = await self.wanted({trace_id})
                except Exception as exc:
                    logger.warning("ratings wait for work-db: %s", type(exc).__name__)
                    return False
                if trace_id not in wanted:
                    self._waiting.pop(trace_id, None)
                    continue
                problem, again = await self._send(trace_id, entry[0])
                if problem and not self._down:
                    # Once per outage, not once per rating.
                    self._down = True
                    logger.warning("ratings are not taken: %s", problem)
                if again != "no":
                    # Behind the others, so that one the receiver cannot take does not block them.
                    self._waiting[trace_id] = self._waiting.pop(trace_id, entry)
                    failed.add(trace_id)
                    in_a_row += 1
                    if again == "later" or in_a_row >= MAX_FAILED:
                        return False
                    continue
                in_a_row = 0
                if problem:
                    self.dropped += 1
                if self._waiting.get(trace_id) is entry:
                    del self._waiting[trace_id]
            if self._down:
                self._down = False
                logger.info("no rating waits any more; %d dropped", self.dropped)
        return True

    async def _send(self, trace_id: str, rating: Rating) -> tuple[str, _Again]:
        """Why the rating was not taken, empty when it was, and whether to send it again."""
        try:
            auth = httpx.BasicAuth(USER, read_secret(self._secret_file))
            async with asyncio.timeout(SEND_SECONDS):
                body = {"trace_id": trace_id, "rating": rating}
                async with self._http.stream("POST", self._url, json=body, auth=auth) as response:
                    if response.is_success:
                        return "", "no"
                    code = response.status_code
                    again: _Again = "later"
                    if code in _REFUSED:
                        again = "no"
                    elif code == _FAILED:
                        again = "after_others"
                    return f"status {code}", again
        except SecretError:
            return "WORK_RATINGS_SECRET_FILE cannot be used", "later"
        except Exception as exc:
            # Whatever it is, it concerns the add-on alone.
            return type(exc).__name__, "later"

    async def _stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def discard(self) -> None:
        """Drops what waits and cuts off the request under way."""
        self._waiting.clear()
        if self._task is not None:
            await self._stop()
            self.start()

    async def aclose(self) -> None:
        await self._stop()
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(CLOSE_SECONDS):
                await self.flush()
        if self._waiting:
            logger.warning("%d ratings were not passed on", len(self._waiting))
        await self._http.aclose()


def open_ratings(
    tracer: Tracer,
    url: str,
    ca_file: str | None,
    secret_file: str | None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> RatingSender | None:
    """The sender of the settings; None without traces or without a secret for ratings."""
    if tracer.sender is None or not secret_file:
        return None
    sender = RatingSender(url, secret_file, ca_file=ca_file, transport=transport)
    sender.start()
    return sender


async def rateable(db: AsyncSession, state: AppState, conversation_id: str) -> dict[str, str]:
    """The answers of the conversation that can be rated now, each with its trace id."""
    if state.ratings is None:
        return {}
    rows = await db.execute(
        select(Message.id, Message.status, Message.trace_id, Message.trace_period)
        .where(Message.conversation_id == conversation_id, Message.trace_id.is_not(None))
        .order_by(Message.position)
    )
    last = {row.trace_id: row for row in rows}
    found = {
        row.id: trace_id
        for trace_id, row in last.items()
        if row.status == "complete" and state.tracer.records(row.trace_period)
    }
    if found:
        # An answer that waits for a decision is not finished.
        waiting = await db.scalars(
            select(MessageTool.message_id)
            .join(PendingAction, PendingAction.message_tool_id == MessageTool.id)
            .where(PendingAction.conversation_id == conversation_id)
        )
        for message_id in waiting:
            found.pop(message_id, None)
    return found


async def rate(state: AppState, conversation_id: str, message_id: str, rating: Rating) -> bool:
    """Keeps the rating with the answer and passes it on; False for an answer that cannot be
    rated."""
    async with state.ratings_lock:
        async with state.db.sessionmaker() as db, db.begin():
            trace_id = (await rateable(db, state, conversation_id)).get(message_id)
            if trace_id is None:
                return False
            # No change of the conversation: neither its place in the list nor its retention.
            kept = await db.execute(
                update(Message)
                .where(Message.id == message_id)
                .values(rating=None if rating == "withdrawn" else rating)
                .returning(Message.trace_period)
            )
            period = kept.scalar_one_or_none()
            if period is None:  # removed meanwhile
                return False
        # The mode may have been switched off meanwhile.
        if state.ratings is not None and state.tracer.records(period):
            state.ratings.add(trace_id, rating)
    return True
