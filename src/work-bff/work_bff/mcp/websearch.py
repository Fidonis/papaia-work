"""Web search of the core: the catalogue entry `WORK_WEB_SEARCH_SERVER` (`websearch.web`).

- **Which server it is**: the one whose catalogue entry has that id, never its title. Of its
  tools the model gets `web_search` alone; the entry has no tool that fetches a page.
- **Data class**: the terms leave the installation, so the server's maximum class is never
  above what the entry declares for `web_search` (`class_limit`).
- **What a new conversation starts with**: `WORK_WEB_SEARCH_DEFAULT=off` beats the
  administrator's and the person's default (`starts_on`). A person still switches it on in a
  conversation.
- **Sources**: only what the search returned, and only `http(s)` addresses without credentials.
  The list is read from the stored text of the result, live and later alike, never from what
  the model wrote.

Where no core provides the entry, the setting matches no server and nothing here applies.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from work_bff.db import McpServer
from work_bff.mcp.directory import catalogue_of, slugify
from work_bff.mcp.model import DATA_CLASSES

TOOL = "web_search"
# The envelope codes of the search server the workplace shows as its own; anything else is a
# failed tool call.
CODES = frozenset({"PK-HALT-001", "PK-INPUT-001", "PK-RATE-001", "PK-UPSTREAM-001"})
_URL_MAX = 2000
_TITLE_MAX = 300


def is_search(server: McpServer, entry: str) -> bool:
    """Whether `server` is the web search of the core."""
    catalogue = catalogue_of(server)
    return bool(entry) and catalogue is not None and catalogue.get("entry") == entry


def class_limit(server: McpServer, entry: str) -> str | None:
    """The highest data class the web search may be set to: what its catalogue entry declares
    for `web_search`, also where an operator lowered that. None for every other server."""
    catalogue = catalogue_of(server)
    if catalogue is None or not is_search(server, entry):
        return None
    declared = (catalogue.get("tool_classes") or {}).get(TOOL)
    return declared if declared in DATA_CLASSES else "internal"


def off_in_new(server: McpServer, entry: str, default: str) -> bool:
    """The installation keeps this server off in every new conversation."""
    return default != "on" and is_search(server, entry)


def starts_on(server: McpServer, own: Mapping[str, bool], entry: str, default: str) -> bool:
    """Whether a new conversation of a person with the defaults `own` starts with `server`."""
    return not off_in_new(server, entry, default) and own.get(server.id, server.default_on)


def is_search_call(call_name: str | None, entry: str) -> bool:
    """Whether a tool line is a search: by the name the model called, `<slug>__web_search`, so
    the sources of an old answer stay when the server has left the directory. `x_` stands in
    front where the model gateway must not know the server by that name."""
    if not entry or not call_name:
        return False
    return re.fullmatch(rf"(x_)?{re.escape(slugify(entry))}(-\d+)?__{TOOL}", call_name) is not None


def source_url(value: object) -> str | None:
    """`value` as the address of a source a person may open, else None."""
    if not isinstance(value, str) or len(value) > _URL_MAX:
        return None
    if not value.isprintable() or any(c.isspace() for c in value) or "\\" in value:
        return None
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    # `https://www.bund.de@example.net/` reads like the first name and leads to the second.
    return None if "@" in parts.netloc else value


def _title(value: object, url: str) -> str:
    text = value if isinstance(value, str) else ""
    # Without control and direction characters, which could make a title read differently.
    text = "".join(c for c in text if c.isprintable()).strip()
    return text[:_TITLE_MAX] or url


def _results(payload: object) -> list[dict[str, Any]]:
    """The results of a search answer with their addresses checked, each address once."""
    found = payload.get("results") if isinstance(payload, Mapping) else None
    results: dict[str, dict[str, Any]] = {}
    for item in found if isinstance(found, list) else []:
        url = source_url(item.get("url")) if isinstance(item, Mapping) else None
        if url is not None and url not in results:
            results[url] = {**item, "url": url, "title": _title(item.get("title"), url)}
    return list(results.values())


def result_text(payload: object, limit: int) -> str | None:
    """A search answer (`structuredContent`) as the model gets it and work-db keeps it: whole
    results within `limit` characters, so the text stays readable as JSON. None for anything
    that is not a search answer."""
    if not isinstance(payload, Mapping) or not isinstance(payload.get("results"), list):
        return None
    results = _results(payload)
    while True:
        text = json.dumps({**payload, "results": results}, ensure_ascii=False)
        if len(text) <= limit:
            return text
        if not results:
            return None
        results.pop()


def sources(text: str | None) -> list[dict[str, Any]]:
    """Title and address of the results in the stored text of a search; none for a failed or
    unreadable one."""
    try:
        payload = json.loads(text or "")
    except ValueError:
        return []
    return [{"title": r["title"], "url": r["url"]} for r in _results(payload)]
