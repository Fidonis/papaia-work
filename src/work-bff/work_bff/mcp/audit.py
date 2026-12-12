"""Audit rows and the platform halt for the writing tools of MCP servers (papaia-kit).

A writing tool runs only after the person confirmed it (`engine/turns.py`). Before it runs,
`require_effect` asks the platform halt under the server's catalogue entry: while the platform
is halted the kit's guard writes the `denied` row and the tool line fails with `PK-HALT-001`,
without a call to the server. After the call returned, one `role: caller` row records the
operation in a transaction of its own, `allowed` or `error` with the envelope code; the server
writes its own `role: server` row with the same correlation id (the kit's `contract/audit.md`,
"Who writes what"). Reading tools leave no row. Neither arguments nor results reach a row.

- **Catalogue entry** (`catalog_id`): the id of the server's entry in `platform/services.json`.
  A server an administrator added has none and is recorded under the workplace's own entry
  `work`, like an entry id the kit's request rule does not take; `object_ref` names the server.
- **Operation** (`operation_name`): a tool name that already follows the kit's rule for
  operations (`[a-z][a-z0-9_]{0,63}`) stays as it is, so the caller row names the operation as
  the server's own row does. Any other name becomes its lower-case form with each run of other
  characters as `_` (`t_` in front if it does not start with a letter), cut to 55 characters,
  followed by `_` and the first eight hex digits of the SHA-256 of the original name. A name
  that already fits maps to itself and a changed name carries a digest of the original, so
  different tool names stay apart. A result shaped like a credential (the audit schema's token
  rule) is replaced by `t_` and sixteen hex digits of the digest.
- **Object** (`object_ref`): `{"type": "mcp_server", "id": <server id>}`, as the rows of the
  administration name a server.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Awaitable, Callable
from functools import cache

from papaia_kit.audit import audit_schema
from papaia_kit.authz import Effect
from papaia_kit.halt import HALTED_CODE, PlatformHalted

from work_bff.audit import CATALOG_ID, operation_event
from work_bff.auth.sessions import Principal
from work_bff.correlation import current_correlation_id
from work_bff.db import McpServer
from work_bff.engine.tools import ToolOutcome, ToolRef
from work_bff.guard import require_effect
from work_bff.state import AppState

logger = logging.getLogger(__name__)

OBJECT_TYPE = "mcp_server"
# The kit's rules for `Request.catalog_id` and `Request.operation` (papaia_kit.authz), which
# are narrower than the audit schema's; a value they take is a valid audit value too.
_CATALOG_ID = re.compile(r"[a-z][a-z0-9_-]{0,62}(\.[a-z][a-z0-9_-]{0,62}){0,3}")
_CATALOG_ID_MAX = 128
_OPERATION = re.compile(r"[a-z][a-z0-9_]{0,63}")
_OTHER = re.compile(r"[^a-z0-9]+")
_READABLE = 55
_PLATFORM_SOURCE = "platform:"
_HALTED = "The platform is halted; the action was not run."


@cache
def _token_shape() -> re.Pattern[str]:
    """The audit schema's rule against values shaped like a credential."""
    pattern: str = audit_schema()["$defs"]["token_free"]["not"]["pattern"]
    return re.compile(pattern)


def catalog_id(server: McpServer | None) -> str:
    """The server's entry id in `platform/services.json`, else `work`."""
    source = (server.source_key or "") if server is not None else ""
    if source.startswith(_PLATFORM_SOURCE):
        entry = source.rpartition("/")[2]
        if (
            len(entry) <= _CATALOG_ID_MAX
            and _CATALOG_ID.fullmatch(entry)
            and not _token_shape().search(entry)
        ):
            return entry
    return CATALOG_ID


def operation_name(tool: str) -> str:
    """The kit's operation name of a tool; see the module's documentation for the rule."""
    if _OPERATION.fullmatch(tool) and not _token_shape().search(tool):
        return tool
    digest = hashlib.sha256(tool.encode("utf-8")).hexdigest()
    readable = _OTHER.sub("_", tool.lower()).strip("_") or "tool"
    if not readable[0].isalpha():
        readable = f"t_{readable}"
    name = f"{readable[:_READABLE].rstrip('_')}_{digest[:8]}"
    if _token_shape().search(name):
        return f"t_{digest[:16]}"
    return name


class ToolAudit:
    """The halt check before a confirmed writing tool and its caller row after the call."""

    def __init__(self, state: AppState, principal: Principal) -> None:
        self._state = state
        self._principal = principal

    async def confirmed(
        self,
        server: McpServer | None,
        ref: ToolRef,
        call: Callable[[], Awaitable[ToolOutcome]],
    ) -> ToolOutcome:
        """Runs `call` unless the platform is halted, then records the outcome."""
        try:
            acting = await require_effect(
                self._state,
                self._principal,
                operation_name(ref.tool),
                Effect.WRITE,
                catalog_id=catalog_id(server),
            )
        except PlatformHalted:
            # The guard has written the denied row; the server is not called.
            return ToolOutcome(_HALTED, ref.max_class, HALTED_CODE, tool_text=False)
        outcome = await call()
        event = operation_event(
            acting.principal,
            acting.request,
            result="error" if outcome.error else "allowed",
            object_ref={"type": OBJECT_TYPE, "id": ref.server_id},
            error_code=outcome.error,
            role="caller",
        )
        try:
            await self._state.audit.record_alone(event, self._state.db.sessionmaker)
        except Exception:
            # The server has acted by now: a row that cannot be written is logged instead of
            # failing the tool line, the residual risk the kit accepts after a remote call.
            logger.exception(
                "audit row of a confirmed tool not written correlation_id=%s",
                current_correlation_id(),
            )
        return outcome
