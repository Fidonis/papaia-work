"""The binding of the tool servers to the knowledge map (`WORK_KNOWLEDGE_MAP_BINDING`).

With the binding on, the map says which tool servers may be offered for this person and the class
of the conversation; each server still checks the person's token itself. The map is asked once
for a turn, and again at a call when that answer is older than the cache lifetime:

    POST {WORK_KNOWLEDGE_MAP_URL}/api/v1/candidates
    {"data_class": "<class of the conversation>"}

with the person's token exchanged for `WORK_KNOWLEDGE_MAP_AUDIENCE`. No question text goes to the
map. The answer lists `candidates` (`server_id`, `text`, `tools`, `class_checked`, `unverified`,
...) and `excluded` servers with a reason (`class_too_high`, `no_access`). `server_id` is the
catalogue id the directory uses.

What is offered is the intersection of the workplace's own permitted servers (approval, access,
the server's own refusals, the class a server takes) and the map's candidates: the workplace never
adds a server the map did not return. Of such a server only the tools the map lists are offered,
beside the workplace's own class check, and each only up to the class the map lists for it, also
once a result has raised the class of the step (`ToolRef.limit`). A candidate without tools is
offered with the workplace's own tool filter and counts as not class-checked. Servers marked
`unverified`, and servers added by hand (no catalogue entry, so the map cannot know them), count
only with `WORK_KNOWLEDGE_MAP_ALLOW_UNVERIFIED`. The calculation tools and the file search are
the workplace's own and not the map's business.

Fail closed: while the binding is on, a map that is unreachable, too slow or answers with
malformed data leaves the turn without any server from outside, with the reason
`map_unreachable`. The unbound list is never a fallback. A failure is remembered for a short time,
so a map that is down is not asked again for every question.

The reasons come back as notes (`note`), entries of the answer's `tool_picks` with a `reason`,
which the interface shows.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

import httpx

from work_bff.auth.sessions import Principal
from work_bff.db import McpServer
from work_bff.mcp import builtin
from work_bff.mcp.directory import catalogue_of
from work_bff.mcp.model import DATA_CLASSES, McpError, class_rank

if TYPE_CHECKING:
    from work_bff.mcp.service import McpService, Offered

logger = logging.getLogger(__name__)

PATH = "/api/v1/candidates"
# Reasons shown to the person. The first two are the map's own.
CLASS_TOO_HIGH = "class_too_high"
NO_ACCESS = "no_access"
# The map returned the server but marks it as not verified.
UNVERIFIED = "unverified"
# The server is not among the map's candidates (only said of a server the person switched on).
NOT_IN_MAP = "not_in_map"
MAP_UNREACHABLE = "map_unreachable"
# The map answered 401 or 403, or refused the token exchange for its audience: the workplace is
# not approved for it. Not an outage, but it fails closed the same way.
MAP_REFUSED = "map_refused"
# The candidate's class limits are not known to the map, and `..._REQUIRE_CLASS_CHECK` is on.
CLASS_UNCHECKED = "class_unchecked"
# A reason of the map this version does not know.
NOT_OFFERED = "not_offered"
_EXCLUSIONS = frozenset({CLASS_TOO_HIGH, NO_ACCESS})
_unknown_reasons: set[str] = set()
# Persons and classes whose answer or failure is kept at most (the oldest go first).
MAX_ENTRIES = 512
# The largest answer read from the map; a larger one counts as malformed.
MAX_ANSWER_BYTES = 4 * 1024 * 1024
# Notes shown for one answer at most; further ones are counted in a last note (`MORE`).
MAX_NOTES = 3
MORE = "more"
# The order of notes: what stops everything first, then what the person can do most about.
_ORDER = (
    MAP_REFUSED,
    MAP_UNREACHABLE,
    NO_ACCESS,
    CLASS_TOO_HIGH,
    CLASS_UNCHECKED,
    UNVERIFIED,
    NOT_IN_MAP,
    NOT_OFFERED,
)
_FAILURES = (MAP_REFUSED, MAP_UNREACHABLE)


class MapUnavailable(Exception):
    """The map could not be used. `args[0]` says why, without any text of a question. `refused`:
    it said no to the workplace (401, 403, or no token exchange for its audience)."""

    def __init__(self, why: str, *, refused: bool = False) -> None:
        super().__init__(why)
        self.refused = refused


class Remembered(MapUnavailable):
    """A failure that happened a moment ago and was logged then."""


@dataclass(frozen=True, slots=True)
class MapTool:
    name: str
    effect: str = ""
    max_class: str | None = None


@dataclass(frozen=True, slots=True)
class MapCandidate:
    server_id: str
    text: str
    source_ids: tuple[str, ...] = ()
    system: str = ""
    key_tools: tuple[str, ...] = ()
    max_class: str | None = None
    unverified: bool = False
    # The tools usable at the conversation's class, as the map lists them; empty: not listed.
    tools: tuple[MapTool, ...] = ()
    tools_withheld: int = 0
    class_checked: bool = False

    @property
    def checked(self) -> bool:
        """The map checked the class of this candidate's tools and listed some."""
        return self.class_checked and bool(self.tools)


@dataclass(frozen=True, slots=True)
class MapAnswer:
    candidates: Mapping[str, MapCandidate]
    excluded: Mapping[str, str]
    class_checked: bool
    map_hash: str | None
    abstention: str | None


@dataclass(frozen=True, slots=True)
class Binding:
    """What the map allows for one turn."""

    # None: the map could not be used, and nothing is allowed.
    answer: MapAnswer | None
    allow_unverified: bool = False
    require_class_check: bool = False
    # Why the answer is None: `map_unreachable` or `map_refused`.
    failure_reason: str = MAP_UNREACHABLE

    def reason(self, server: McpServer) -> str | None:
        """None when the map lets the server through, else why not. The map knows a server by
        its catalogue id; one without (added by hand) is treated as unverified."""
        if self.answer is None:
            return self.failure_reason
        key = catalogue_id(server)
        if not key:
            if not self.allow_unverified:
                return NOT_IN_MAP
            # Offered like an unverified server, which the map knows nothing of: not checked.
            return CLASS_UNCHECKED if self.require_class_check else None
        if key in self.answer.excluded:
            return self.answer.excluded[key]
        found = self.answer.candidates.get(key)
        if found is None:
            return NOT_IN_MAP
        if found.unverified and not self.allow_unverified:
            return UNVERIFIED
        if self.require_class_check and not found.checked:
            return CLASS_UNCHECKED
        return None

    def tools(self, server: McpServer) -> frozenset[str] | None:
        """The tool names the map lists for the server; None: no limit from the map."""
        found = self.answer.candidates.get(catalogue_id(server)) if self.answer else None
        if found is None or not found.tools:
            return None
        return frozenset(t.name for t in found.tools)

    def lacks(self, server: McpServer, names: Iterable[str]) -> str | None:
        """Why nothing of `names`, the tools the workplace would offer of the server, is left
        under the map's list; None when something is, or the map lists no tools."""
        listed = self.tools(server)
        wanted = set(names)
        if listed is None or not wanted or listed & wanted:
            return None
        found = self.answer.candidates[catalogue_id(server)] if self.answer else None
        return CLASS_TOO_HIGH if found is not None and found.tools_withheld else NOT_OFFERED

    def limit(self, server: McpServer, tool: str) -> str:
        """The class the map lists for the tool, up to which a call may carry content; empty:
        none listed. A class that is none of the scale counts as the lowest."""
        found = self.answer.candidates.get(catalogue_id(server)) if self.answer else None
        for listed in found.tools if found is not None else ():
            if listed.name == tool and listed.max_class is not None:
                return listed.max_class if listed.max_class in DATA_CLASSES else DATA_CLASSES[0]
        return ""

    def text(self, server: McpServer) -> str | None:
        found = self.answer.candidates.get(catalogue_id(server)) if self.answer else None
        return found.text if found is not None else None

    def failure(self) -> dict[str, Any]:
        """The note for a map that cannot be used."""
        return note("", "", self.failure_reason)


def catalogue_id(server: McpServer) -> str:
    """The id the map knows the server by: its catalogue entry. Empty for a server added by
    hand."""
    return str((catalogue_of(server) or {}).get("entry") or "")


def note(server_id: str, title: str, reason: str, *, hand: bool = False) -> dict[str, Any]:
    """An entry of `tool_picks` that says why a server is not offered, where a pick has
    `sign_in` and `ask`. `hand`: the person switched it on (it comes before the others of its
    reason in `finish_notes`, which removes the mark)."""
    found: dict[str, Any] = {
        "server_id": server_id,
        "title": title,
        "sign_in": False,
        "ask": False,
        "reason": reason,
    }
    if hand:
        found["_hand"] = True
    return found


def finish_notes(notes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The notes of one answer in the order of importance (`_ORDER`; within a reason the servers
    the person switched on first), at most `MAX_NOTES`, and a last note with `count` for the
    rest. A map that cannot be used is said once, and alone."""
    failed = [n for n in notes if n["reason"] in _FAILURES]
    if failed:
        # About the map as a whole, also where a note was made for one server.
        return [note("", "", min(failed, key=_rank)["reason"])]
    unique = list({(n["server_id"], n["reason"]): n for n in notes}.values())
    ordered = sorted(unique, key=_rank)
    shown = [{k: v for k, v in n.items() if k != "_hand"} for n in ordered[:MAX_NOTES]]
    if len(ordered) > MAX_NOTES:
        more = note("", "", MORE)
        more["count"] = len(ordered) - MAX_NOTES
        shown.append(more)
    return shown


def _rank(n: dict[str, Any]) -> tuple[int, bool]:
    reason = n["reason"]
    return (_ORDER.index(reason) if reason in _ORDER else len(_ORDER), not n.get("_hand"))


def with_notes(picks: list[dict[str, Any]], more: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """`picks` (which may hold notes of the choice) with the notes `more` added: the picks, then
    all notes in order and cut by `finish_notes`."""
    real = [p for p in picks if not is_note(p)]
    notes = [p for p in picks if is_note(p)] + more
    return real + finish_notes(notes)


def is_note(pick: Mapping[str, Any]) -> bool:
    return bool(pick.get("reason"))


# A person as the map's answer depends on them: subject, roles, and the class asked for.
_Who = tuple[str, tuple[str, ...], str]


@dataclass(slots=True)
class _Cached:
    expires: float
    answer: MapAnswer


@dataclass(slots=True)
class MapGate:
    """The map's answer for one turn, for the person and the class of the conversation. What is
    offered is built from one answer, asked for once and only when something needs it; a call
    is checked against the answer that holds at the call."""

    _map: KnowledgeMap
    principal: Principal
    data_class: str
    _binding: Binding | None = field(default=None, init=False)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False)

    async def binding(self) -> Binding:
        async with self._lock:
            if self._binding is None:
                self._binding = await self._map.binding(self.principal, self.data_class)
            return self._binding

    async def refusal(self, server: McpServer | None, tool: str) -> str | None:
        """Why the map does not allow this call now (the reason shown to the person); None when
        it does. The workplace's own tools are not the map's business. Asked at the call itself,
        with an answer no older than the cache lifetime, however long the step has run: the map
        unreachable refuses."""
        if server is None or builtin.is_builtin(server.id):
            return None
        binding = await self._map.binding(self.principal, self.data_class)
        if (reason := binding.reason(server)) is not None:
            return reason
        listed = binding.tools(server)
        if listed is not None and tool not in listed:
            return NOT_OFFERED
        limit = binding.limit(server, tool)
        if limit and class_rank(limit) < class_rank(self.data_class):
            return CLASS_TOO_HIGH
        return None

    async def held(self, offered: list[Offered], servers: Mapping[str, McpServer]) -> list[Offered]:
        """`offered`, each tool held at the class the map lists for it where that is lower than
        its own limit. The map was asked for the class at the start of the step, and a result
        may raise it: the engine then applies this limit like any other."""
        if all(builtin.is_builtin(tool.server_id) for tool in offered):
            return offered
        binding = await self.binding()
        found: list[Offered] = []
        for tool in offered:
            server = servers.get(tool.server_id)
            limit = binding.limit(server, tool.name) if server is not None else ""
            if limit and class_rank(limit) < class_rank(tool.input_class or tool.max_class):
                tool = replace(tool, input_class=limit)
            found.append(tool)
        return found

    async def restrict(
        self, selection: Mapping[str, list[str] | None], *, say_absent: bool = True
    ) -> tuple[dict[str, list[str] | None], list[dict[str, Any]]]:
        """The servers switched on that the map lets through, and a note for each that it
        does not (or one for the map, if it cannot be used). The calculation tools and the file
        search stay: they are the workplace's own. The map is asked only if something needs it.

        Of a server that passes, only the tools the map lists stay (those of `selection` among
        them). A server the map merely did not return gets a note only with `say_absent`: where
        the person made the selection. A selection that is the administrator's default is no news
        when it does not fit the question."""
        outside = [server_id for server_id in selection if not builtin.is_builtin(server_id)]
        if not outside:
            return dict(selection), []
        binding = await self.binding()
        rows = {s.id: (s, n) for s, n in await self._map.mcp.choosable(self.principal)}
        kept: dict[str, list[str] | None] = {}
        notes: list[dict[str, Any]] = []
        for server_id, tools in selection.items():
            server, names = rows.get(server_id, (None, []))
            if server_id not in outside:
                kept[server_id] = tools
                continue
            if server is None:
                continue
            reason = binding.reason(server)
            # A server the map merely leaves out is news only where the person chose it.
            quiet = reason == NOT_IN_MAP
            if reason is None:
                listed = binding.tools(server)
                if listed is None:
                    kept[server_id] = tools
                else:
                    kept[server_id] = sorted(listed if tools is None else listed & set(tools))
                # Also a server of which the map lists none of the tools switched on.
                wanted = names if tools is None else set(names) & set(tools)
                reason = binding.lacks(server, wanted)
                quiet = reason == NOT_OFFERED
            if reason is not None and binding.answer is not None and (say_absent or not quiet):
                notes.append(note(server_id, server.title, reason, hand=say_absent))
        if binding.answer is None:
            notes = [binding.failure()]
        return kept, notes


class KnowledgeMap:
    """The client of the map. It takes the HTTP client and the token exchange of the MCP service
    (the map is a service of the installation), and builds nothing of its own."""

    def __init__(self, mcp: McpService, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.mcp = mcp
        self._clock = clock
        # By person, roles and class: the map trims its answer by the roles of the token.
        self._answers: dict[_Who, _Cached] = {}
        # A failure of the map, remembered likewise: until when, and whether the map said no
        # (rather than being out of reach).
        self._failures: dict[_Who, tuple[float, bool]] = {}

    def gate(self, principal: Principal, data_class: str) -> MapGate:
        return MapGate(self, principal, data_class)

    def forget(self, sub: str) -> None:
        """A session of the person ended: their answers and failures go with it."""
        for key in [k for k in self._answers if k[0] == sub]:
            del self._answers[key]
        for key in [k for k in self._failures if k[0] == sub]:
            del self._failures[key]

    async def binding(self, principal: Principal, data_class: str) -> Binding:
        """The map's answer as a `Binding`; never raises: a map that cannot be used gives a
        binding that allows nothing."""
        settings = self.mcp.settings
        allow = settings.knowledge_map_allow_unverified
        strict = settings.knowledge_map_require_class_check
        try:
            return Binding(await self._answer(principal, data_class), allow, strict)
        except Remembered as exc:
            return Binding(None, allow, strict, _why(exc))
        except MapUnavailable as exc:
            logger.warning("knowledge map not used (%s): no tool servers are offered", exc)
            return Binding(None, allow, strict, _why(exc))
        except Exception as exc:
            logger.warning(
                "knowledge map not used (unexpected error %s): no tool servers are offered",
                type(exc).__name__,
            )
            return Binding(None, allow, strict)

    async def _answer(self, principal: Principal, data_class: str) -> MapAnswer:
        settings = self.mcp.settings
        now = self._clock()
        who = (principal.sub, tuple(sorted(principal.roles)), data_class)
        failed = self._failures.get(who)
        if failed is not None and failed[0] > now:
            raise Remembered("remembered failure", refused=failed[1])
        cached = self._answers.get(who)
        if cached is not None and cached.expires > now:
            return cached.answer
        try:
            answer = await self._ask(principal, data_class)
        except MapUnavailable as exc:
            self._failed(who, now, exc.refused)
            raise
        except Exception as exc:
            self._failed(who, now, False)
            raise MapUnavailable(f"unexpected error ({type(exc).__name__})") from None
        self._failures.pop(who, None)
        # A fresh answer replaces the cached one, whatever its `map_hash`.
        self._answers.pop(who, None)
        self._answers[who] = _Cached(now + settings.knowledge_map_cache_seconds, answer)
        self._trim(now)
        return answer

    def _failed(self, who: _Who, now: float, refused: bool) -> None:
        until = now + self.mcp.settings.knowledge_map_failure_seconds
        self._failures[who] = (until, refused)
        self._trim(now)

    def _trim(self, now: float) -> None:
        """Bounded: expired entries go first, then the oldest, down to `MAX_ENTRIES`."""
        tables: tuple[dict[Any, Any], ...] = (self._answers, self._failures)
        for table in tables:
            if len(table) > MAX_ENTRIES:
                for k in [k for k, v in table.items() if _expiry(v) <= now]:
                    del table[k]
            while len(table) > MAX_ENTRIES:
                del table[next(iter(table))]

    async def _ask(self, principal: Principal, data_class: str) -> MapAnswer:
        settings = self.mcp.settings
        url = settings.knowledge_map_url.rstrip("/") + PATH
        try:
            async with asyncio.timeout(settings.knowledge_map_timeout):
                token = await self.mcp.audience_token(principal, settings.knowledge_map_audience)
                body = await self._post(url, token, data_class)
        except TimeoutError:
            raise MapUnavailable("timeout") from None
        except McpError as exc:
            # A refused exchange says the workplace is not approved for the map's audience.
            raise MapUnavailable(
                f"no token ({exc.code})", refused=exc.code == "exchange_refused"
            ) from None
        except httpx.HTTPError as exc:
            raise MapUnavailable(f"request failed ({type(exc).__name__})") from None
        try:
            return parse(json.loads(body))
        except (ValueError, TypeError, KeyError) as exc:
            raise MapUnavailable(f"malformed answer ({type(exc).__name__})") from None

    async def _post(self, url: str, token: str, data_class: str) -> bytes:
        """The body of the map's answer, at most `MAX_ANSWER_BYTES` of it."""
        async with self.mcp.internal_http.stream(
            "POST",
            url,
            json={"data_class": data_class},
            headers={"Authorization": f"Bearer {token}"},
            timeout=self.mcp.settings.knowledge_map_timeout,
        ) as response:
            status = response.status_code
            if status == 404:
                raise MapUnavailable("status 404: this release of the map has no candidates")
            if status != 200:
                raise MapUnavailable(f"status {status}", refused=status in (401, 403))
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > MAX_ANSWER_BYTES:
                    raise MapUnavailable("answer too large")
        return bytes(body)


def _expiry(value: _Cached | tuple[float, bool]) -> float:
    return value.expires if isinstance(value, _Cached) else value[0]


def _why(exc: MapUnavailable) -> str:
    return MAP_REFUSED if exc.refused else MAP_UNREACHABLE


def _strings(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError("a list of strings is expected")
    return tuple(value)


def _tools(value: Any) -> tuple[MapTool, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ValueError("tools is a list")
    found = []
    for item in value:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            raise ValueError("a tool has a name")
        effect, max_class = item.get("effect", ""), item.get("max_class")
        if not isinstance(effect, str) or not (max_class is None or isinstance(max_class, str)):
            raise ValueError("effect and max_class are strings")
        found.append(MapTool(item["name"], effect, max_class))
    return tuple(found)


def parse(body: Any) -> MapAnswer:
    """The map's answer, checked. ValueError on anything that does not match the contract."""
    if not isinstance(body, dict):
        raise ValueError("not an object")
    raw = body.get("candidates")
    excluded_raw = body.get("excluded")
    checked = body.get("class_checked")
    if not isinstance(raw, list) or not isinstance(excluded_raw, list):
        raise ValueError("candidates and excluded are lists")
    if not isinstance(checked, bool):
        raise ValueError("class_checked is a boolean")
    candidates: dict[str, MapCandidate] = {}
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("a candidate is an object")
        server_id, text = item.get("server_id"), item.get("text")
        if not isinstance(server_id, str) or not server_id or not isinstance(text, str):
            raise ValueError("a candidate has server_id and text")
        max_class = item.get("max_class")
        system = item.get("system", "")
        unverified = item.get("unverified", False)
        if not isinstance(unverified, bool) or not isinstance(system, str):
            raise ValueError("unverified is a boolean, system a string")
        if max_class is not None and not isinstance(max_class, str):
            raise ValueError("max_class is a string")
        withheld = item.get("tools_withheld", 0)
        item_checked = item.get("class_checked", False)
        if not isinstance(item_checked, bool) or not isinstance(withheld, int):
            raise ValueError("class_checked is a boolean, tools_withheld a number")
        candidates[server_id] = MapCandidate(
            server_id,
            text,
            _strings(item.get("source_ids")),
            system,
            _strings(item.get("key_tools")),
            max_class,
            unverified,
            _tools(item.get("tools")),
            withheld,
            item_checked,
        )
    excluded: dict[str, str] = {}
    for item in excluded_raw:
        if not isinstance(item, dict):
            raise ValueError("an exclusion is an object")
        server_id, reason = item.get("server_id"), item.get("reason")
        if not isinstance(server_id, str) or not isinstance(reason, str):
            raise ValueError("an exclusion has server_id and a reason")
        if reason not in _EXCLUSIONS and reason not in _unknown_reasons:
            # A reason this version does not know still excludes; said once in the log.
            _unknown_reasons.add(reason)
            logger.warning("knowledge map: unknown reason of an exclusion: %.40r", reason)
        excluded[server_id] = reason if reason in _EXCLUSIONS else NOT_OFFERED
    map_hash = body.get("map_hash")
    abstention = body.get("abstention_code")
    if map_hash is not None and not isinstance(map_hash, str):
        raise ValueError("map_hash is a string")
    if abstention is not None and not isinstance(abstention, str):
        raise ValueError("abstention_code is a string")
    return MapAnswer(candidates, excluded, checked, map_hash, abstention)
