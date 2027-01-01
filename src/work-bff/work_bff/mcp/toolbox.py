"""The tools of the servers switched on in a conversation, for work-engine (W2 §10.3)."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from work_bff.auth.sessions import Principal
from work_bff.calc import tools as calculation
from work_bff.correlation import current_correlation_id
from work_bff.db import McpServer
from work_bff.engine.tools import CALL_KEY, ToolOutcome, ToolRef
from work_bff.errors import Path, Source, translate
from work_bff.files import search as file_search
from work_bff.mcp import builtin, knowledge, sandbox, websearch
from work_bff.mcp.directory import catalogue_of
from work_bff.mcp.model import DATA_CLASSES, McpError, ToolResult, class_rank
from work_bff.mcp.service import McpService, Offered, PersonServer, SignInRequired

if TYPE_CHECKING:
    from work_bff.files.index import FileSearch
    from work_bff.mcp.audit import ToolAudit

logger = logging.getLogger(__name__)

_NAME = re.compile(r"[^A-Za-z0-9_-]")
# How a server of the platform refuses content above the route class: the kit's error class as
# the first word of the tool's error, or the envelope code of a protocol error.
CLASS_REFUSED = re.compile(r"^(?:Error [^:]{1,200}: )?class_exceeded\b")
_CLASS_CODE = "PK-CLASS-001"
# The kit's codes a server of the installation may name when it refuses a call with an HTTP
# status. Not PK-AUTH-001, which the workplace reads as the end of its own session.
_REFUSALS = frozenset(
    {
        "PK-ACCESS-001",
        "PK-CLASS-001",
        "PK-HALT-001",
        "PK-IDENTITY-001",
        "PK-INPUT-001",
        "PK-RATE-001",
        "PK-UPSTREAM-001",
    }
)


# What the model can do where the sandbox refuses a call with one of the kit's codes.
_SANDBOX_ADVICE = {
    "PK-HALT-001": "Do not call it again in this answer.",
    "PK-INPUT-001": "Correct the arguments before you call it again.",
    "PK-RATE-001": (
        "It is busy: another run of this person is still going, or too many were made within "
        "a minute. Try again once, else ask the person to try again shortly."
    ),
    "PK-UPSTREAM-001": "It is not available now: say so.",
}


def model_name(server_slug: str, tool: str) -> str:
    """`<server>__<tool>`, at most 64 characters of [A-Za-z0-9_-]."""
    name = _NAME.sub("_", f"{server_slug}__{tool}")
    if len(name) <= 64:
        return name
    digest = hashlib.sha256(name.encode("utf-8")).hexdigest()[:8]
    return f"{name[:55]}_{digest}"


def takes_call_key(tool: Offered) -> bool:
    """Whether the workplace sets the key of a call of this tool itself."""
    schema = tool.input_schema or {}
    properties = schema.get("properties")
    key = properties.get(CALL_KEY) if isinstance(properties, dict) else None
    return tool.access == "write" and not tool.external and _takes_text(key)


def _takes_text(schema: object) -> bool:
    """Whether an argument of this schema can be a text, also one that may be left out
    (`str | None`: a list of types, or `anyOf`)."""
    if not isinstance(schema, dict):
        return False
    kind = schema.get("type")
    if kind == "string" or (isinstance(kind, list) and "string" in kind):
        return True
    return any(
        _takes_text(option)
        for word in ("anyOf", "oneOf")
        if isinstance(options := schema.get(word), list)
        for option in options
    )


def without_call_key(schema: dict[str, Any]) -> dict[str, Any]:
    """The schema as the model gets it: the key is not its to write."""
    properties = {k: v for k, v in schema["properties"].items() if k != CALL_KEY}
    shown = {**schema, "properties": properties}
    if isinstance(schema.get("required"), list):
        shown["required"] = [name for name in schema["required"] if name != CALL_KEY]
    return shown


def refusal_code(exc: McpError, *, internal: bool) -> str:
    """The code to show for an HTTP refusal, else empty. A foreign server does not say in the
    platform's words why it refuses, and a JSON-RPC error is not a refusal of the call."""
    if not internal or exc.code == "rpc_error" or exc.envelope not in _REFUSALS:
        return ""
    return exc.envelope


def _storable(text: str) -> str:
    """`text` without the characters work-db and the model request cannot take: the null
    character and lone surrogates."""
    return text.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")


def _failed(text: str, data_class: str, code: str, *, sign_in: bool = False) -> ToolOutcome:
    """A failed call: `code` is the internal one, the outcome carries its envelope code. Only an
    error the tool reported itself carries the tool's text."""
    shown = translate(Source.MCP, code, Path.TOOL).code
    return ToolOutcome(text, data_class, shown, sign_in=sign_in, tool_text=code == "tool_error")


def _class_refused(ref: ToolRef) -> ToolOutcome:
    """The server refused content above the route class. The note is the workplace's own: the
    refusal returned no content, so it raises no class."""
    return _failed(
        "The server refused the call: the requested data is above the data class the chosen "
        "model or this server is cleared for. Nothing was returned. Do not repeat the call; tell "
        "the person that this data needs a model and a connection cleared for it.",
        ref.max_class,
        "class_exceeded",
    )


class McpToolBox:
    def __init__(
        self,
        service: McpService,
        principal: Principal,
        offered: list[Offered],
        *,
        result_chars: int,
        writes: ToolAudit | None = None,
        web_search: str = "",
        route_class: Callable[[], str | None] | None = None,
        knowledge_search: str = "",
        files: FileSearch | None = None,
        bound: Callable[[McpServer | None, str], Awaitable[str | None]] | None = None,
        session: sandbox.SandboxSession | None = None,
        sandbox_server: str = "",
        locale: str = "de",
        quiet_errors: bool = False,
    ) -> None:
        self._service = service
        # With a receiver of traces the log does not hold what a server says of an error.
        self._quiet = quiet_errors
        # The knowledge map's refusal of a call (reason), asked at every call; None: not bound.
        self._bound = bound
        # The files of the conversation, for `search_files`.
        self._files = files
        # The sandbox's session of the conversation and its catalogue entry; empty: none.
        self._session = session
        self._sandbox = sandbox_server
        # The person's language, for the words of a report a tool writes; the tools that ask
        # for it, by the name the model calls.
        self._language = "en" if locale.startswith("en") else "de"
        self._worded: set[str] = set()
        self._principal = principal
        self._chars = result_chars
        # The halt check and the caller row of confirmed writing tools (papaia-kit).
        self._writes = writes
        # The class of the step's model route, looked up for each call; None: not known.
        self._route_class = route_class
        self._refs: dict[str, ToolRef] = {}
        self._specs: list[dict[str, Any]] = []
        # The catalogue entry of the web search (`mcp/websearch.py`); empty: none.
        self._search = web_search
        # The tools of the catalogue entry of the knowledge search (`mcp/knowledge.py`).
        self._knowledge: set[str] = set()
        for tool in offered:
            name = model_name(tool.server_slug, tool.name)
            if name in self._refs:
                continue
            if knowledge_search and tool.entry == knowledge_search and tool.name in knowledge.TOOLS:
                self._knowledge.add(name)
            keyed = takes_call_key(tool)
            if tool.name == sandbox.COMPARE_TOOL and "language" in (
                (tool.input_schema or {}).get("properties") or {}
            ):
                self._worded.add(name)
            self._refs[name] = ToolRef(
                model_name=name,
                server_id=tool.server_id,
                server_title=tool.server_title,
                tool=tool.name,
                tool_title=tool.title,
                access=tool.access,
                external=tool.external,
                max_class=tool.max_class,
                input_class=tool.input_class,
                lists_sources=name in self._knowledge
                or tool.server_id == builtin.FILES_ID
                or websearch.is_search_call(name, web_search),
                call_key=keyed,
                declared=bool(tool.entry) or builtin.is_builtin(tool.server_id),
            )
            description = tool.description or tool.title or tool.name
            if tool.access == "write":
                description += (
                    "\n\n(Writes: runs only after the person confirms it in the workplace.)"
                )
            parameters = tool.input_schema or {"type": "object", "properties": {}}
            self._specs.append(
                {
                    "type": "function",
                    "function": {
                        "name": name,
                        "description": f"[{tool.server_title}] {description}"[:4000],
                        "parameters": without_call_key(parameters) if keyed else parameters,
                    },
                }
            )

        # The web search is among the tools: the instructions then say how to use it.
        self.web_search = any(websearch.is_search_call(name, web_search) for name in self._refs)
        self.knowledge = bool(self._knowledge)
        self.calculation = any(r.server_id == builtin.SERVER_ID for r in self._refs.values())
        self.file_search = any(r.server_id == builtin.FILES_ID for r in self._refs.values())
        self.sandbox = any(sandbox.is_sandbox_call(name, sandbox_server) for name in self._refs)

    @property
    def specs(self) -> list[dict[str, Any]]:
        return self._specs

    def __len__(self) -> int:
        return len(self._specs)

    def lookup(self, model_name: str) -> ToolRef | None:
        return self._refs.get(model_name)

    async def run(
        self, ref: ToolRef, arguments: dict[str, Any], *, may_repeat: bool
    ) -> ToolOutcome:
        """Runs a tool as the person; a writing tool (run only after the person confirmed it)
        is checked against the platform halt first and leaves a caller row. The outcome of a
        search carries the sources read from its text."""
        outcome = await self._run(ref, arguments, may_repeat=may_repeat)
        if not ref.lists_sources:
            return outcome
        documents = ref.model_name in self._knowledge or ref.server_id == builtin.FILES_ID
        read = knowledge.sources if documents else websearch.sources
        found = [] if outcome.error else read(outcome.text)
        return replace(outcome, shown={"sources": found})

    async def _run(
        self, ref: ToolRef, arguments: dict[str, Any], *, may_repeat: bool
    ) -> ToolOutcome:
        server = await self._service.server(ref.server_id)
        if self._bound is not None and (reason := await self._bound(server, ref.tool)):
            return _failed(
                f"Not run: the knowledge map does not allow this server or tool here ({reason}).",
                ref.max_class,
                "unavailable",
            )
        if ref.access == "write" and self._writes is not None:
            return await self._writes.confirmed(
                server, ref, lambda: self._call(server, ref, arguments, may_repeat=may_repeat)
            )
        return await self._call(server, ref, arguments, may_repeat=may_repeat)

    def _cleared(self, server: McpServer, ref: ToolRef) -> str | None:
        """The class named to the server: the class of the model's route, but never above the
        server's maximum class, neither as it is now nor as it was when the tool was offered
        (`ref`). An administrator may have changed it since, and a result without a class counts
        as `ref`'s, so nothing above either may come back."""
        route = self._route_class() if self._route_class is not None else None
        if route is None or route not in DATA_CLASSES:
            return None
        return min(route, server.max_class, ref.max_class, key=class_rank)

    async def _call(
        self,
        server: McpServer | None,
        ref: ToolRef,
        arguments: dict[str, Any],
        *,
        may_repeat: bool,
    ) -> ToolOutcome:
        if server is None or not McpService.offered(server):
            return _failed("The server is no longer available.", ref.max_class, "unavailable")
        if server.id == builtin.FILES_ID:
            return await self._searched(ref, arguments)
        if builtin.is_builtin(server.id):
            return self._calculated(ref, arguments)
        boxed = sandbox.is_sandbox(server, self._sandbox)
        if boxed and self._session is None:
            return _failed("The sandbox is not available here.", ref.max_class, "unavailable")
        notes: list[dict[str, Any]] = []
        extra: dict[str, Any] = {}
        try:
            if boxed and self._session is not None:
                # The report of a comparison is in the person's language; the model rarely says.
                if ref.model_name in self._worded and not arguments.get("language"):
                    arguments = {**arguments, "language": self._language}
                notes = await self._session.sync(server)
                extra = {
                    "extra_meta": {sandbox.SESSION_META: self._session.conversation_id},
                    "seconds": sandbox.SECONDS,
                }
            result = await self._service.call(
                self._principal,
                server,
                ref.tool,
                arguments,
                may_repeat=may_repeat,
                route_class=self._cleared(server, ref),
                **extra,
            )
        except SignInRequired:
            return _failed(
                "The person must first sign in to this server; nothing was run.",
                ref.max_class,
                "sign_in_required",
                sign_in=True,
            )
        except McpError as exc:
            search = websearch.is_search(server, self._search)
            logger.info(
                "tool %s/%s failed: %s %s correlation_id=%s",
                server.slug,
                ref.tool,
                exc.code,
                # The words of the server may repeat what it was sent.
                "" if self._quiet and exc.code == "rpc_error" else exc.detail,
                current_correlation_id(),
            )
            if search and exc.envelope in websearch.CODES:
                # Refused arguments searched nothing and can be put right.
                advice = (
                    "Correct the arguments before you search again."
                    if exc.envelope == "PK-INPUT-001"
                    else "Do not search again in this answer; say that the search failed."
                )
                return ToolOutcome(
                    f"The web search failed ({exc.envelope}) and returned nothing. {advice}",
                    ref.max_class,
                    exc.envelope,
                    tool_text=False,
                )
            if exc.envelope == _CLASS_CODE and catalogue_of(server) is not None:
                return _class_refused(ref)
            # The sandbox names its refusals in JSON-RPC errors: among them a second run of
            # a person while the first one holds it.
            if boxed and exc.envelope in _SANDBOX_ADVICE:
                note = (
                    f"The sandbox refused the call ({exc.envelope}) and returned nothing. "
                    f"{_SANDBOX_ADVICE[exc.envelope]}"
                )
                return ToolOutcome(note, ref.max_class, exc.envelope, tool_text=False)
            code = refusal_code(exc, internal=server.internal)
            if code:
                note = f"The tool server refused the call ({code})."
                return ToolOutcome(note, ref.max_class, code, tool_text=False)
            return _failed(f"The tool call failed ({exc.code}).", ref.max_class, exc.code)
        # A result without a class counts as the highest class its server may hold (W1 §9.2).
        known = result.data_class is None or result.data_class in DATA_CLASSES
        data_class = result.data_class if result.data_class in DATA_CLASSES else ref.max_class
        if boxed and self._session is not None:
            data_class = await self._session.held(data_class)
        if boxed and not result.is_error:
            outcome = await self._sandboxed(server, ref, result, data_class, notes)
            return replace(outcome, class_known=known)
        text = None
        if result.is_error:
            pass
        elif ref.model_name in self._knowledge:
            text = knowledge.result_text(result.structured, ref.tool, arguments, self._chars)
        elif websearch.is_search_call(ref.model_name, self._search):
            text = websearch.result_text(result.structured, self._chars)
        text = _storable(text or result.text(self._chars)) or "(no content)"
        if result.is_error:
            if CLASS_REFUSED.match(text) and catalogue_of(server) is not None:
                return _class_refused(ref)
            # A file the sandbox did not take is often why the call failed there.
            if notes:
                text = f"{text}\n{_storable(json.dumps({'workplace_notes': notes}))}"
            outcome = _failed(f"The tool reported an error:\n{text}", data_class, "tool_error")
            return replace(outcome, class_known=known)
        return ToolOutcome(text, data_class, class_known=known)

    async def _sandboxed(
        self,
        server: McpServer,
        ref: ToolRef,
        result: ToolResult,
        data_class: str,
        notes: list[dict[str, Any]],
    ) -> ToolOutcome:
        """The answer of a call in the sandbox: its files are fetched and kept, and the browser
        gets output, files and differences with the line."""
        payload = dict(result.structured or {})
        produced: list[sandbox.Produced] = []
        if self._session is not None:
            produced, more = await self._session.collect(
                server, ref.tool, payload, data_class=data_class
            )
            notes = notes + more
        if notes:
            payload["workplace_notes"] = notes
        if result.structured is not None:
            text = sandbox.fitted(payload, self._chars)
        else:
            text = result.text(self._chars)
        text = _storable(text) or "(no content)"
        shown = sandbox.display(ref.tool, text, [made.listed() for made in produced])
        return ToolOutcome(text, data_class, files=tuple(produced), shown={"sandbox": shown})

    async def _searched(self, ref: ToolRef, arguments: dict[str, Any]) -> ToolOutcome:
        """The search in the conversation's files, run here; its hits are foreign content of
        the class of files."""
        if self._files is None:
            return _failed("There are no files to search.", ref.max_class, "unavailable")
        try:
            payload = await self._files.find(arguments)
        except file_search.BadQuestion as exc:
            return ToolOutcome(str(exc), ref.max_class, "PK-INPUT-001", tool_text=False)
        # Without the arguments of the model: a hit of a file has no collection to name.
        text = knowledge.result_text(payload, ref.tool, {}, self._chars)
        if text is None:
            return _failed("The hits are too long to be passed on.", ref.max_class, "unavailable")
        return ToolOutcome(_storable(text), self._files.data_class)

    def _calculated(self, ref: ToolRef, arguments: dict[str, Any]) -> ToolOutcome:
        """A calculation tool, run here; the browser gets the answer with the line."""
        answer, refused = calculation.run(ref.tool, arguments)
        text = json.dumps(answer, ensure_ascii=False)
        if len(text) > self._chars:
            message = "The answer is too long. Ask for fewer groups or shorter names."
            answer, refused = {"error": {"code": "result_too_long", "message": message}}, True
            text = json.dumps(answer)
        if refused:
            outcome = _failed(text, builtin.RESULT_CLASS, "tool_error")
        else:
            outcome = ToolOutcome(_storable(text), builtin.RESULT_CLASS)
        return replace(outcome, shown={"calculation": answer})


def offered_tools(
    servers: list[PersonServer],
    selection: dict[str, list[str] | None],
    *,
    conversation_class: str | None,
) -> tuple[list[Offered], list[PersonServer]]:
    """The tools of the selected, connected servers the conversation's class allows. A server
    whose class takes the conversation may hold writing tools whose own class does not."""
    tools: list[Offered] = []
    used: list[PersonServer] = []
    rank = class_rank(conversation_class) if conversation_class else -1
    for person_server in servers:
        server = person_server.server
        if server.id not in selection or person_server.state != "connected":
            continue
        if class_rank(server.max_class) < rank:
            continue  # the conversation holds content above the server's class (W1 §11.3)
        allowed = selection[server.id]
        picked = [
            t
            for t in person_server.tools
            if (allowed is None or t.name in allowed)
            and class_rank(t.input_class or t.max_class) >= rank
        ]
        if picked:
            tools.extend(picked)
            used.append(person_server)
    return tools, used
