"""The start page widgets that entries of the platform catalogue declare (papaia-kit
`contract/exposes.md`, Widgets; `contract/platform-services.md` 2.8).

A widget is a view of one reading operation of its own entry: `count` or `list`, fixed input, the
roles that see it, and a link through the catalogue's targets. work-bff calls the operation as the
person who looks at the start page, with a token exchanged for the entry's audience (§9.3).

**A widget never bypasses the tool approval.** It exists for a person only while

- the person holds one of its `visible_for_roles`;
- the server of its entry is approved in the workplace, usable (not stopped, paired with the
  workplace's client, takes persons) and allowed to the person;
- the entry as the catalogue names it now is the one the approval binds to
  (`directory.approval_hash`), so a changed widget runs only after a new approval;
- the operation is a tool the entry declares with effect `read`, and an administrator approved
  that tool as reading, with the definition the server still sends.

All of this is checked on every request, before a kept answer is looked at. Only MCP entries have
an approval in the workplace; widgets of `rest` entries are left out.

**The data class.** The answer goes to the person on the start page and to no model, so the call
names what its operation declares (`data_class_max`) as the route class, never above the maximum
class of the server. A server that keeps data of several classes refuses what is above it. A
result the server names above that class is not shown.

The list of a person's widgets needs the catalogue and work-db only, so the start page never waits
for a module. Each widget then reads its data on its own, within one deadline, and an answer is
kept for that person alone and at most `refresh` seconds. It is foreign content: only the two
shapes of the contract are taken, as bounded plain text, and nothing of it is stored or logged.

All servers of the installation share one HTTP client with conversations and probes, so only a
few widget reads go to one server at a time: a slow one cannot take the connections of the rest.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import weakref
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

import anyio
from papaia_kit.catalog import Catalog, Entry, LinkState, ServicesReader, link_state, resolve_from
from sqlalchemy import select

from work_bff.auth.sessions import Principal
from work_bff.correlation import current_correlation_id
from work_bff.db import McpServer, McpTool
from work_bff.engine.classes import above
from work_bff.frame.shell import plain
from work_bff.mcp import directory
from work_bff.mcp.model import DATA_CLASSES, McpError, ToolResult, class_rank
from work_bff.mcp.service import McpService

logger = logging.getLogger(__name__)

ContentType = Literal["count", "list"]

# The contract's bounds (`platform-services.v1`, Widget; `contract/exposes.md`, Widgets).
MIN_REFRESH = 60
MAX_REFRESH = 86_400
MAX_ITEMS = 10
MAX_TITLE = 200
# The largest number a browser shows exactly.
MAX_COUNT = 2**53 - 1
# Seconds a failed answer is kept: long enough not to ask a broken module at every look.
FAILURE_KEPT = 30
# Answers kept at most, of all persons together.
MAX_KEPT = 1000
# Widget reads running against one server at a time, of all persons together.
SERVER_READS = 16

_KEY = re.compile(r"[A-Za-z0-9-]{1,64}")
_TIME = re.compile(r"\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(\.\d{1,9})?([Zz]|[+-]\d{2}:\d{2})")
# Control characters, line separators, lone surrogates, the marks that reorder text and the
# invisible ones; the joiners U+200C and U+200D belong to words and emoji and stay.
_HIDDEN = re.compile(
    r"[\x00-\x1f\x7f-\x9f\u061c\u200b\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069\ufeff"
    r"\ud800-\udfff]"
)


@dataclass(frozen=True, slots=True)
class Link:
    href: str
    new_tab: bool


@dataclass(frozen=True, slots=True)
class Item:
    title: str
    time: datetime | None = None
    link: Link | None = None


@dataclass(frozen=True, slots=True)
class Answer:
    """What a widget shows: `ok` with its number or entries, or `error` with nothing."""

    state: Literal["ok", "error"]
    count: int | None = None
    items: tuple[Item, ...] = ()


@dataclass(frozen=True, slots=True)
class Widget:
    """A widget as its catalogue entry declares it."""

    entry_id: str
    widget_id: str
    title: Mapping[str, str]
    operation: str
    # The operation's `data_class_max`: the highest class its answer may carry.
    data_class: str
    arguments: Mapping[str, Any]
    content_type: ContentType
    refresh: int
    roles: frozenset[str]
    module: str | None = None
    target: str | None = None
    item_target: str | None = None


@dataclass(frozen=True, slots=True)
class Offered:
    """A widget the person may see, with the approved server that answers it."""

    widget: Widget
    server: McpServer
    # The hash the server's approval binds to.
    approval: str
    title_link: Link | None = None
    catalog: Catalog = field(repr=False, kw_only=True)


class WidgetGone(Exception):
    """The person may not see this widget (any more)."""


def declared(entry: Entry) -> list[Widget]:
    """The widgets of an entry whose operation is a tool that reads.

    The schema leaves the operation open and the manifest check runs at the core, so it is
    looked up again here: nothing but effect `read` is ever called for a widget."""
    if entry.kind != "mcp":
        return []
    reading = {
        str(op["name"]): str(op.get("data_class_max") or "")
        for op in entry.data.get("operations", ())
        if op.get("via") == "tools" and op.get("effect") == "read"
    }
    widgets: list[Widget] = []
    for raw in entry.data.get("widgets", ()):
        operation = str(raw["operation"])
        if operation not in reading:
            logger.warning(
                "widget %s/%s left out: its operation is no tool that reads", entry.id, raw["id"]
            )
            continue
        link = raw.get("link_target") or {}
        widgets.append(
            Widget(
                entry_id=entry.id,
                widget_id=str(raw["id"]),
                title={"de": str(raw["title"]["de"]), "en": str(raw["title"]["en"])},
                operation=operation,
                data_class=reading[operation],
                arguments=plain(raw["input"]),
                content_type=raw["content_type"],
                refresh=min(max(int(raw["refresh"]), MIN_REFRESH), MAX_REFRESH),
                roles=frozenset(str(r) for r in raw["visible_for_roles"]),
                module=link.get("module"),
                target=link.get("target"),
                item_target=link.get("item_target"),
            )
        )
    return widgets


def resolve_link(
    catalog: Catalog,
    roles: tuple[str, ...],
    module: str | None,
    target: str | None,
    key: str | None = None,
) -> Link | None:
    """The address of a target of the catalogue, or None: no such running surface for the
    person, no such target, or a key that does not fit it. Never an address from anywhere else.
    """
    if module is None or target is None:
        return None
    surface = catalog.surface(module)
    if surface is None or link_state(catalog, module, roles) is not LinkState.OPEN:
        return None
    # `resolve_from` also takes `admin` for the module's `admin_url`, which is no target.
    if target not in (surface.data.get("targets") or {}):
        return None
    found = resolve_from(catalog, f"{module}:{target}:{key or '-'}")
    if found is None or not found.running:
        return None
    return Link(href=found.url, new_tab=surface.opens_in == "new_tab")


# --- the answer of the operation ----------------------------------------------------------------


def _document(result: ToolResult) -> Mapping[str, Any] | None:
    """The object a tool answered with: its structured content, else one JSON text."""
    if result.is_error:
        return None
    if result.structured is not None:
        return result.structured
    if len(result.content) != 1 or result.content[0].get("type") != "text":
        return None
    try:
        value = json.loads(str(result.content[0].get("text") or ""))
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _text(value: Any) -> str | None:
    """An item's title as one line of plain text, or None when it is none."""
    if not isinstance(value, str) or len(value) > MAX_TITLE:
        return None
    return " ".join(_HIDDEN.sub(" ", value).split()) or None


def _time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not _TIME.fullmatch(value):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def answer(result: ToolResult, widget: Widget, catalog: Catalog, roles: tuple[str, ...]) -> Answer:
    """The tool's result in the widget's shape; any other answer is the error state."""
    document = _document(result)
    if document is None:
        return Answer("error")
    if widget.content_type == "count":
        count = document.get("count")
        if type(count) is not int or not 0 <= count <= MAX_COUNT:
            return Answer("error")
        return Answer("ok", count=count)
    raw = document.get("items")
    if not isinstance(raw, list):
        return Answer("error")
    items: list[Item] = []
    for found in raw[:MAX_ITEMS]:
        title = _text(found.get("title")) if isinstance(found, dict) else None
        if title is None:
            return Answer("error")
        key = found.get("key")
        link = (
            resolve_link(catalog, roles, widget.module, widget.item_target, key)
            if isinstance(key, str) and _KEY.fullmatch(key)
            else None
        )
        items.append(Item(title=title, time=_time(found.get("time")), link=link))
    return Answer("ok", items=tuple(items))


def _route_class(widget: Widget, *servers: McpServer) -> str | None:
    """The route class a widget's call names: what its operation declares, never above the
    maximum class of the server, neither as it was when the widget was offered nor as it is now.
    None, for a declaration off the scale: the server then applies its own default."""
    if widget.data_class not in DATA_CLASSES:
        return None
    return min(widget.data_class, *(s.max_class for s in servers), key=class_rank)


# --- the service --------------------------------------------------------------------------------

_Key = tuple[str, str, str, str, tuple[str, ...], int, Link | None]


class WidgetService:
    """Which catalogue widgets a person has, and their data."""

    def __init__(self, mcp: McpService, catalog: ServicesReader | None) -> None:
        self._mcp = mcp
        self._catalog = catalog
        self._kept: dict[_Key, tuple[float, Answer]] = {}
        self._locks: weakref.WeakValueDictionary[_Key, asyncio.Lock] = weakref.WeakValueDictionary()
        # One per server of the directory, by its id.
        self._reads: dict[str, asyncio.Semaphore] = {}

    def forget(self, sub: str) -> None:
        """A session of the person ended: their answers go with it."""
        for key in [k for k in self._kept if k[0] == sub]:
            self._kept.pop(key, None)

    async def offered(self, principal: Principal) -> list[Offered]:
        """The person's widgets, by entry and in the order it declares them. Reads the catalogue
        and work-db, never a module."""
        self._drop_expired()
        reader = self._catalog
        catalog = await anyio.to_thread.run_sync(reader.get) if reader is not None else None
        if catalog is None:
            return []
        held = set(principal.roles)
        client_id = self._mcp.settings.oidc_client_id
        wanted: dict[str, tuple[Entry, list[Widget]]] = {}
        for entry_id in sorted(catalog.entries):
            entry = catalog.entries[entry_id]
            widgets = [w for w in declared(entry) if w.roles & held]
            if widgets and directory.entry_blocked(entry, client_id) is None:
                wanted[f"platform:{entry.provider}/{entry.id}"] = (entry, widgets)
        if not wanted:
            return []
        async with self._mcp.sessionmaker() as db:
            servers = list(
                await db.scalars(
                    select(McpServer).where(
                        McpServer.source_key.in_(wanted), McpServer.state == "approved"
                    )
                )
            )
            approved = {
                (tool.server_id, tool.name)
                for tool in await db.scalars(
                    select(McpTool).where(McpTool.server_id.in_([s.id for s in servers]))
                )
                if tool.enabled
                and tool.access == "read"
                and tool.fingerprint is not None
                and tool.fingerprint == tool.seen_fingerprint
            }
        granted, _ = await self._mcp.granted(principal.sub)
        found: dict[str, list[Offered]] = {}
        for server in servers:
            source_key = server.source_key or ""
            entry, widgets = wanted[source_key]
            bound = (directory.catalogue_of(server) or {}).get("approval_hash")
            approval = directory.approval_hash(entry.data)
            if (
                bound != approval
                or not self._mcp.offered(server)
                or not self._mcp.allowed(server, principal.roles, granted)
            ):
                continue
            found[source_key] = [
                Offered(
                    widget=w,
                    server=server,
                    approval=approval,
                    title_link=resolve_link(catalog, principal.roles, w.module, w.target),
                    catalog=catalog,
                )
                for w in widgets
                if (server.id, w.operation) in approved
            ]
        return [item for source_key in wanted for item in found.get(source_key, [])]

    async def read(self, principal: Principal, entry_id: str, widget_id: str) -> Answer:
        """The data of one widget, read as the person. Raises `WidgetGone` when the person has
        no such widget; a module that does not answer in time or in shape gives `error`."""
        item = next(
            (
                o
                for o in await self.offered(principal)
                if (o.widget.entry_id, o.widget.widget_id) == (entry_id, widget_id)
            ),
            None,
        )
        if item is None:
            raise WidgetGone
        # The approval, the directory's version and the link to the module as it resolves now
        # are part of the key: a change of any leaves what was read before unused, so no kept
        # link points at a surface that is gone.
        key = (
            principal.sub,
            entry_id,
            widget_id,
            item.approval,
            principal.roles,
            self._mcp.version,
            item.title_link,
        )
        lock = self._locks.get(key)
        if lock is None:
            lock = self._locks[key] = asyncio.Lock()
        async with lock:
            kept = self._kept.get(key)
            if kept is not None and kept[0] > time.monotonic():
                return kept[1]
            result = await self._fetch(principal, item)
            seconds = item.widget.refresh if result.state == "ok" else FAILURE_KEPT
            self._keep(key, time.monotonic() + seconds, result)
            return result

    def _drop_expired(self) -> None:
        """An answer is not held beyond its time: every request clears the ones past it."""
        now = time.monotonic()
        for key in [k for k, (until, _) in self._kept.items() if until <= now]:
            self._kept.pop(key, None)

    def _keep(self, key: _Key, until: float, result: Answer) -> None:
        while len(self._kept) >= MAX_KEPT:
            self._kept.pop(next(iter(self._kept)))
        self._kept[key] = (until, result)

    async def _fetch(self, principal: Principal, item: Offered) -> Answer:
        widget, server = item.widget, item.server
        reads = self._reads.setdefault(server.id, asyncio.Semaphore(SERVER_READS))
        level = logging.INFO
        try:
            # One deadline for everything, the wait for a free read included: the timeouts of
            # the client bound single requests. It is anyio's on purpose, which cancels again at
            # every await, so closing the session of a hung server cannot run past it either.
            with anyio.fail_after(self._mcp.settings.mcp_list_timeout):
                async with reads:
                    # The tools as listed for the person: the same check a conversation gets.
                    person = await self._mcp.person_server(principal, server)
                    if person.refused:
                        raise WidgetGone
                    if person.state == "connected":
                        if not any(
                            t.name == widget.operation and t.access == "read" for t in person.tools
                        ):
                            raise WidgetGone
                        # The waits above may have outlived the approval: the row is read
                        # again, as before every tool call of a conversation.
                        current = await self._mcp.server(server.id)
                        if current is None or not self._mcp.offered(current):
                            raise WidgetGone
                        named = _route_class(widget, server, current)
                        result = await self._mcp.call(
                            principal,
                            server,
                            widget.operation,
                            dict(widget.arguments),
                            may_repeat=True,
                            route_class=named,
                        )
                        # A class off the scale counts as the highest (`class_rank`).
                        held = result.data_class
                        if named and held is not None and above(held, named):
                            level, code = logging.WARNING, "result_above_class"
                        else:
                            return answer(result, widget, item.catalog, principal.roles)
                    else:
                        code = person.detail or person.state
        except TimeoutError:
            code = "timeout"
        except McpError as exc:
            code = exc.code
        except WidgetGone:
            raise
        except Exception as exc:
            # Whatever else a module's answer trips over, such as a number where a list belongs,
            # is its error too. Only the kind is logged, never what it sent.
            level, code = logging.WARNING, type(exc).__name__
        logger.log(
            level,
            "widget %s/%s not read: %s correlation_id=%s",
            widget.entry_id,
            widget.widget_id,
            code,
            current_correlation_id(),
        )
        return Answer("error")
