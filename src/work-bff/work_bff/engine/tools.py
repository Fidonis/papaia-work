"""What the conversation engine needs from tools, independent of where they come from.

A `ToolBox` holds the tools offered in one step: their definitions for the model and a way to
run one as the person. Results are foreign content (W1 §7.3): `frame` wraps them between
markers with a random tag, so a result cannot close its own frame by quoting a marker.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from typing import Any, Protocol

# The argument of a writing tool of the platform that makes a repeated call the same call
# (catalogue: `retry: idempotent`). A model writes the same key for two different actions
# ("<tool>-<date>"), and the second would be taken for a repetition of the first and lost.
CALL_KEY = "idempotency_key"


@dataclass(frozen=True, slots=True)
class ToolRef:
    """A tool as the model names it, and where it runs."""

    model_name: str
    server_id: str
    server_title: str
    tool: str
    tool_title: str
    access: str  # read | write
    external: bool
    max_class: str
    # Its results are listed as sources of the answer.
    lists_sources: bool = False
    # A writing tool that takes `CALL_KEY`: the workplace sets it, the model and the person do
    # not see it.
    call_key: bool = False
    # The highest class of content a call may carry, where it is below `max_class`. `max_class`
    # stays the class a result without one counts as.
    input_class: str = ""
    # A tool of the workplace, or one the platform catalogue declares: its name is a fixed one,
    # which a trace may hold.
    declared: bool = False

    @property
    def limit(self) -> str:
        """The highest class of content a call of this tool may carry."""
        return self.input_class or self.max_class

    @property
    def traced(self) -> str:
        """The name for a trace (`work_bff.tracing`); empty outside the catalogue."""
        return self.tool if self.declared else ""


@dataclass(frozen=True, slots=True)
class ToolOutcome:
    text: str
    data_class: str
    # The envelope code when the call failed (papaia-kit, `error.v1`); the text then explains
    # the failure to the model.
    error: str | None = None
    # The server needs the person to sign in (again) at its provider.
    sign_in: bool = False
    # The text holds what the tool returned (a result, or the tool's own error), so its
    # `data_class` counts for the model requests that carry it. False for the workplace's own
    # notes about a call that did not run or did not answer.
    tool_text: bool = True
    # What the browser gets with the finished line beside its state (`sources`, `calculation`,
    # `sandbox`).
    shown: dict[str, Any] = field(default_factory=dict)
    # Files the call produced, stored with its line (`mcp.sandbox.Produced`).
    files: tuple[Any, ...] = ()
    # False: the tool named a class that is not on the scale. `data_class` is then the class its
    # server may hold at most, and a trace does not show the text.
    class_known: bool = True


class ToolBox(Protocol):
    @property
    def specs(self) -> list[dict[str, Any]]: ...

    def lookup(self, model_name: str) -> ToolRef | None: ...

    async def run(
        self, ref: ToolRef, arguments: dict[str, Any], *, may_repeat: bool
    ) -> ToolOutcome: ...


def frame(ref: ToolRef, text: str, data_class: str) -> str:
    tag = secrets.token_hex(6)
    source = f"{ref.server_title} · {ref.tool_title or ref.tool} · {data_class}"
    if ref.external:
        source += " · extern"
    return f"<<<TOOL-RESULT-{tag}>>> {source}\n{text}\n<<<END-TOOL-RESULT-{tag}>>>"
