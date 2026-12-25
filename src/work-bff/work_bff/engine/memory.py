"""The memory of the platform in a conversation (core docs/memory.md, Fidonis/papaia#913).

The workplace keeps no memory of its own. With each model request of a conversation it hands the
model gateway what the gateway needs to add the entries of the person, their teams and the
company: a token of the person made for `papaia-memory` alone (token exchange), the proof that
the workplace asks, and the id of the conversation. The gateway takes all three out of the
request before a model or a log sees it. They go to the model gateway alone, never into work-db,
a log line or a request of a tool server.

`WORK_MEMORY_KEY_FILE` names the proof. The core writes the file only while its profile `memory`
is on, so it is read for every request, and without it a request is as it was before.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from papaia_kit.errors import ErrorClass
from papaia_kit.exchange import ExchangeError

from work_bff.auth.exchange import TokenExchange
from work_bff.auth.keeper import NoAccessToken, SessionKeeper, session_access_token
from work_bff.auth.sessions import Principal, SessionStore
from work_bff.engine.attachments import FILE_OPENS

logger = logging.getLogger(__name__)

TOKEN_HEADER = "x-papaia-person-token"  # noqa: S105 - the name of a header
KEY_HEADER = "x-papaia-module-key"
CONVERSATION_HEADER = "x-papaia-conversation"
AUDIENCE = "papaia-memory"
_KEY = re.compile(r"[0-9a-f]{64}")
# papaia-memory learns nothing from a message that holds these words (its FILE_MARK): the text
# of a file stands in the message of the person and is not hers.
FILES_FOLLOW = "Attached document(s):\n"
# How long nobody asks for a token after the identity provider could not be reached: each model
# request of every step would wait out the exchange again.
PAUSE_SECONDS = 30.0


class PlatformMemory:
    def __init__(
        self,
        key_file: str,
        sessions: SessionStore,
        keeper: SessionKeeper | None,
        exchange: TokenExchange | None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._path = Path(key_file) if key_file else None
        self._sessions = sessions
        self._keeper = keeper
        self._exchange = exchange
        self._clock = clock
        self._quiet_until = 0.0

    def _key(self) -> str | None:
        if self._path is None:
            return None
        try:
            key = self._path.read_text(encoding="ascii").strip()
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            logger.warning("WORK_MEMORY_KEY_FILE cannot be read (%s)", type(exc).__name__)
            return None
        return key if _KEY.fullmatch(key) else None

    @property
    def on(self) -> bool:
        """The installation has a memory."""
        return self._key() is not None

    async def headers(self, principal: Principal, conversation_id: str) -> dict[str, str]:
        """What one model request of the conversation carries; empty without a memory or a
        usable token. The token is asked for with each request (the kit keeps it while it is
        valid): a long step outlives one."""
        key = self._key()
        if key is None or self._exchange is None or self._clock() < self._quiet_until:
            return {}
        try:
            subject = await session_access_token(self._sessions, self._keeper, principal)
            token = await self._exchange.token(subject, AUDIENCE)
        except NoAccessToken as exc:
            logger.info("model request without the memory: %s", exc.reason)
            return {}
        except ExchangeError as exc:
            # The realm does not know the right (yet), or cannot be reached.
            if exc.error_class is ErrorClass.UPSTREAM_UNAVAILABLE:
                self._quiet_until = self._clock() + PAUSE_SECONDS
            logger.warning("model request without the memory: %s", exc.reason)
            return {}
        return {
            TOKEN_HEADER: token.access_token,
            KEY_HEADER: key,
            CONVERSATION_HEADER: conversation_id,
        }


def marked(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The messages for a request with the memory: where the last one, which the memory may
    learn from, carries files, it says so first."""
    last = messages[-1] if messages else {}
    if last.get("role") != "user":
        return messages
    content = last.get("content")
    if isinstance(content, str):
        if FILE_OPENS not in content:
            return messages
        content = FILES_FOLLOW + content
    elif isinstance(content, list):
        content = [{"type": "text", "text": FILES_FOLLOW}, *content]
    return [*messages[:-1], {**last, "content": content}]
