"""Sources of the knowledge search: the catalogue entry `WORK_KNOWLEDGE_SERVER`
(`qdrant.collections`).

- **Which results**: only those of the server that follows the catalogue entry with that id, and
  only of its tools in `TOOLS`. Neither a title nor a result of the same shape makes another
  server's result a knowledge source. A stored result counts while the directory still holds the
  server as that entry.
- **What a source is**: a document of the result with its file name (else its title, else the last
  part of its path), its collection, the pages of the hits (`page_start`, `page_end`, from 1, both
  inclusive) and their `chunk_index`; an address only where the payload carries a `web_url` that a
  person may open (`websearch.source_url`). Each document is listed once.
- **Where it is read from**: the stored text of the result, live and later alike, never what the
  model wrote. `result_text` writes that text: whole hits within the limit, each with `cite`, the
  reference the model puts into its answer (`#source-…`), which names the document and is computed
  again whenever the text is read.

Names and paths are foreign text: without control and direction characters, cut, and shown as text.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any

from work_bff.db import McpServer
from work_bff.mcp import websearch
from work_bff.mcp.directory import catalogue_of

PERSONAL_SEARCH = "search_personal_documents"
TOOLS = frozenset(
    {
        "search_collection_by_text",
        "search_my_collections",
        "search_collection_by_keyword",
        "read_document",
        PERSONAL_SEARCH,
    }
)
CITE_PREFIX = "#source-"
_SOURCES_MAX = 100
_REFERENCES_MAX = 100
_PAGE_MAX = 1_000_000
_NAME_MAX = 200


def is_knowledge(server: McpServer, entry: str) -> bool:
    """Whether `server` follows the catalogue entry of the knowledge search."""
    catalogue = catalogue_of(server)
    return bool(entry) and catalogue is not None and catalogue.get("entry") == entry


def _plain(value: object) -> str:
    text = value if isinstance(value, str) else ""
    return "".join(c for c in text if c.isprintable()).strip()[:_NAME_MAX].strip()


def _whole(value: object, low: int, high: int) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        return None
    return value


def _payload(hit: Mapping[str, Any]) -> Mapping[str, Any]:
    payload = hit.get("payload")
    return payload if isinstance(payload, Mapping) else {}


def _name(hit: Mapping[str, Any]) -> str:
    """How a person recognises the document."""
    payload = _payload(hit)
    metadata = payload.get("metadata")
    named = metadata.get("file_name") if isinstance(metadata, Mapping) else None
    for value in (payload.get("file_name"), named, payload.get("title")):
        if name := _plain(value):
            return name
    for key in ("source", "rel_path", "item_path"):
        path = payload.get(key)
        if isinstance(path, str) and (name := _plain(re.split(r"[/\\]", path.rstrip("/\\"))[-1])):
            return name
    return _plain(str(hit.get("id") or ""))


def _document(hit: Mapping[str, Any]) -> str:
    """What tells the document apart from others of its collection."""
    payload = _payload(hit)
    for key in ("source", "document_id", "rel_path"):
        value = payload.get(key)
        if isinstance(value, str) and value:
            return f"{key}:{value}"
    return f"name:{_name(hit)}"


def _collection(hit: Mapping[str, Any]) -> str | None:
    """The collection of a hit; None for the person's own documents, whose collection has a
    technical name."""
    return None if hit.get("personal") is True else _plain(hit.get("collection")) or None


def _cite(hit: Mapping[str, Any]) -> str:
    key = json.dumps([_collection(hit), hit.get("personal") is True, _document(hit)])
    return CITE_PREFIX + hashlib.sha256(key.encode("utf-8")).hexdigest()[:10]


def _pages(hit: Mapping[str, Any]) -> tuple[int, int] | None:
    payload = _payload(hit)
    first = _whole(hit.get("page_start", payload.get("page_start")), 1, _PAGE_MAX)
    last = _whole(hit.get("page_end", payload.get("page_end")), 1, _PAGE_MAX)
    if first is None:
        return None
    return first, last if last is not None and last >= first else first


def merged(ranges: list[tuple[int, int]]) -> list[list[int]]:
    """Page ranges in order; overlapping and neighbouring ones are one range."""
    pages: list[list[int]] = []
    for first, last in sorted(ranges):
        if pages and first <= pages[-1][1] + 1:
            pages[-1][1] = max(pages[-1][1], last)
        else:
            pages.append([first, last])
    return pages


def _hits(payload: object) -> list[dict[str, Any]]:
    found = payload.get("results") if isinstance(payload, Mapping) else None
    return [dict(hit) for hit in found if isinstance(hit, Mapping)] if type(found) is list else []


def result_text(payload: object, tool: str, arguments: Mapping[str, Any], limit: int) -> str | None:
    """An answer of the knowledge search (`structuredContent`) as the model gets it and work-db
    keeps it: whole hits within `limit` characters. None for anything that is not one, and where
    not even one hit fits."""
    if not isinstance(payload, Mapping) or not isinstance(payload.get("results"), list):
        return None
    hits = _hits(payload)
    for hit in hits:
        if tool == PERSONAL_SEARCH:
            hit["personal"] = True
        elif not isinstance(hit.get("collection"), str):
            # A search of one collection does not repeat its name in the hits.
            hit["collection"] = arguments.get("collection")
        stored = _payload(hit)
        if "web_url" in stored and websearch.source_url(stored["web_url"]) is None:
            hit["payload"] = {k: v for k, v in stored.items() if k != "web_url"}
        hit["cite"] = _cite(hit)
    text = json.dumps({**payload, "results": hits}, ensure_ascii=False)
    if len(text) <= limit or not hits:
        return text
    # Each hit is written once to see how many have room. Dropping them one by one and writing the
    # whole answer each time would hold up every other request while a long result is shortened.
    room = limit - len(json.dumps({**payload, "results": []}, ensure_ascii=False))
    fitting = 0
    for hit in hits:
        room -= len(json.dumps(hit, ensure_ascii=False)) + (2 if fitting else 0)
        if room < 0:
            break
        fitting += 1
    # What says how much was left out takes some room too.
    for kept in range(fitting, 0, -1):
        answer = {**payload, "results": hits[:kept], "count": kept, "left_out": len(hits) - kept}
        if "next_offset" in payload:
            answer["next_offset"] = _read_on(tool, hits[kept])
        text = json.dumps(answer, ensure_ascii=False)
        if len(text) <= limit:
            return text
    return None


def _read_on(tool: str, hit: Mapping[str, Any]) -> int | str | None:
    """Where a shortened answer is read on from, the first hit left out: a document by the index
    of its piece, the keyword search by the id of its point."""
    if tool == "read_document":
        return _whole(_payload(hit).get("chunk_index"), 0, 10**9)
    point = hit.get("id")
    return point if isinstance(point, str | int) else None


def sources(text: str | None) -> list[dict[str, Any]]:
    """The documents in the stored text of a result; none for a failed or unreadable one."""
    try:
        payload = json.loads(text or "")
    except (ValueError, RecursionError):
        return []
    found: dict[str, dict[str, Any]] = {}
    pages: dict[str, list[tuple[int, int]]] = {}
    for hit in _hits(payload):
        cite, name = _cite(hit), _name(hit)
        if not name or (cite not in found and len(found) >= _SOURCES_MAX):
            continue
        source = found.setdefault(
            cite,
            {
                "kind": "document",
                "ref": cite,
                "title": name,
                "url": None,
                "collection": _collection(hit),
                "personal": hit.get("personal") is True,
                "pages": [],
                "chunks": [],
            },
        )
        source["url"] = source["url"] or websearch.source_url(_payload(hit).get("web_url"))
        if (span := _pages(hit)) is not None:
            pages.setdefault(cite, []).append(span)
        chunk = _whole(_payload(hit).get("chunk_index"), 0, 10**9)
        if chunk is not None and chunk not in source["chunks"]:
            source["chunks"].append(chunk)
    for cite, source in found.items():
        source["pages"] = merged(pages.get(cite, []))[:_REFERENCES_MAX]
        source["chunks"] = sorted(source["chunks"])[:_REFERENCES_MAX]
    return list(found.values())


def joined(documents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The documents of several results, each once with the pages and pieces of all of them."""
    found: dict[str, dict[str, Any]] = {}
    for document in documents:
        known = found.get(document["ref"])
        if known is None:
            found[document["ref"]] = dict(document)
            continue
        known["url"] = known["url"] or document["url"]
        spans = [(first, last) for first, last in [*known["pages"], *document["pages"]]]
        known["pages"] = merged(spans)
        known["chunks"] = sorted({*known["chunks"], *document["chunks"]})
    return list(found.values())
