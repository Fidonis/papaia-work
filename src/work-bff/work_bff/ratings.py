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
its own, so nobody waits for the receiver. It is tried again while the receiver is away, and lost
with a restart.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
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

MAX_WAITING = 1000
# Seconds until a rating that was not taken is sent again; the pause doubles up to the longest.
FIRST_PAUSE = 1.0
LONGEST_PAUSE = 300.0
# Answers after which sending the same rating again does not help.
_REFUSED = frozenset({400, 404, 405, 413, 415, 422})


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
        # By trace id. One stays here until it is taken, so a newer one replaces it.
        self._waiting: dict[str, Rating] = {}
        self._added = asyncio.Event()
        self._sending = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self._down = False
        self.dropped = 0

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    def add(self, trace_id: str, rating: Rating) -> None:
        if trace_id not in self._waiting and len(self._waiting) >= MAX_WAITING:
            self.dropped += 1
            return
        self._waiting[trace_id] = rating
        self._added.set()

    async def _run(self) -> None:
        while True:
            await self._added.wait()
            self._added.clear()
            pause = FIRST_PAUSE
            while not await self.flush():
                await asyncio.sleep(pause)
                pause = min(pause * 2, LONGEST_PAUSE)

    async def flush(self) -> bool:
        """Sends what waits; False once the receiver does not take one for now."""
        async with self._sending:
            while self._waiting:
                trace_id, rating = next(iter(self._waiting.items()))
                problem, again = await self._send(trace_id, rating)
                if bool(problem) != self._down:
                    # Once per outage, not once per rating.
                    self._down = bool(problem)
                    if problem:
                        logger.warning("ratings are not taken: %s", problem)
                    else:
                        logger.info("ratings are taken again; %d dropped", self.dropped)
                if problem and again:
                    return False
                if problem:
                    self.dropped += 1
                if self._waiting.get(trace_id) == rating:
                    del self._waiting[trace_id]
        return True

    async def _send(self, trace_id: str, rating: Rating) -> tuple[str, bool]:
        """Why the rating was not taken, empty when it was, and whether to send it again."""
        try:
            auth = httpx.BasicAuth(USER, read_secret(self._secret_file))
            async with asyncio.timeout(SEND_SECONDS):
                body = {"trace_id": trace_id, "rating": rating}
                async with self._http.stream("POST", self._url, json=body, auth=auth) as response:
                    problem = "" if response.is_success else f"status {response.status_code}"
                    return problem, response.status_code not in _REFUSED
        except SecretError:
            return "WORK_RATINGS_SECRET_FILE cannot be used", True
        except Exception as exc:
            # Whatever it is, it concerns the add-on alone.
            return type(exc).__name__, True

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
