"""The knowledge search with sources: document, collection and pages of what it returned."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import test_mcp
from conftest import FakeLiteLLM, delta
from mcpfakes import FakeMcpServer, exchanged_for, tool, tool_call
from test_mcp import (
    _new_conversation,
    _say,
    admin_servers,
    approve,
    catalogue,
    entry,
    operation,
    sign_in,
    write_catalogue,
)
from work_bff.engine.prompts import system_prompt
from work_bff.mcp import knowledge
from work_bff.mcp.model import ToolResult

issuer, qdrant, mcp_client = test_mcp.issuer, test_mcp.qdrant, test_mcp.mcp_client

SLUG = "qdrant-collections"
SEARCH = f"{SLUG}__search_collection_by_text"
READING = sorted(knowledge.TOOLS)


def hit(source: str, chunk: int, pages: tuple[int, int] | None = None, **extra: Any) -> dict:
    """A hit as the server sends it: pages in the payload and lifted next to it."""
    payload = {
        "source": source,
        "file_name": source.rsplit("/", 1)[-1],
        "title": "Ein Titel",
        "chunk_index": chunk,
        "text": "<retrieved-data-1>\nText\n</retrieved-data-1>",
        **extra,
    }
    lifted = {}
    if pages is not None:
        lifted = {"page_start": pages[0], "page_end": pages[1]}
        payload.update(lifted)
    return {"id": f"p{chunk}", "score": 0.5, "payload": payload, "version": 1, **lifted}


def answer(hits: list[dict[str, Any]], **fields: Any) -> dict[str, Any]:
    payload = {
        "results": hits,
        "fence": {"marker": "retrieved-data-1", "note": "data"},
        "count": len(hits),
        **fields,
    }
    return {
        "content": [{"type": "text", "text": json.dumps(payload)}],
        "structuredContent": payload,
        "_meta": {"papaia/data_class": "internal"},
    }


def read(hits: list[dict[str, Any]], collection: str | None = "handbooks") -> list[dict[str, Any]]:
    """The sources of a search as they are read from its stored text."""
    payload = answer(hits)["structuredContent"]
    text = knowledge.result_text(
        payload, "search_collection_by_text", {"collection": collection}, 100_000
    )
    return knowledge.sources(text)


@pytest.fixture
def library() -> FakeMcpServer:
    server = FakeMcpServer([tool(n) for n in READING], check=exchanged_for("mcp-library"))
    server.respond = lambda name, authorization: answer([hit("a/handbuch.pdf", 4, (3, 5))])
    return server


@pytest.fixture
def router(qdrant: FakeMcpServer, library: FakeMcpServer) -> Any:
    router = test_mcp.Router()
    router.add("library", library.handler)
    router.add("other", library.handler)
    return router


def library_entry(entry_id: str = "qdrant.collections", host: str = "library") -> dict[str, Any]:
    return entry(
        entry_id,
        f"https://{host}:8443/mcp",
        audience="mcp-library",
        operations=[operation(name, data_class="confidential") for name in READING],
    )


@pytest.fixture
def services_file(tmp_path: Path) -> Path:
    path = tmp_path / "services.json"
    write_catalogue(path, catalogue(library_entry()))
    return path


def started(
    mcp_client: Callable[..., TestClient], slug: str = SLUG, **overrides: Any
) -> TestClient:
    client = mcp_client(**overrides)
    sign_in(client)
    approve(client, slug, READING, default_on=True)
    return client


def asked(
    client: TestClient, fake_llm: FakeLiteLLM, cid: str, name: str = SEARCH, **arguments: Any
) -> dict[str, Any]:
    fake_llm.queue = [
        [tool_call(name, {"query": "Urlaub", "collection": "handbooks", **arguments}), "[DONE]"],
        [delta("Fertig."), "[DONE]"],
    ]
    return dict(_say(client, cid, "Was steht im Handbuch?"))


def stored_line(client: TestClient, cid: str) -> dict[str, Any]:
    messages = client.get(f"/api/v1/conversations/{cid}").json()["messages"]
    return next(line for m in messages for line in m["tools"])


def test_a_hit_is_a_source_with_name_collection_and_pages_live_and_later(
    mcp_client: Callable[..., TestClient], fake_llm: FakeLiteLLM
) -> None:
    client = started(mcp_client)
    cid = _new_conversation(client)

    events = asked(client, fake_llm, cid)

    (source,) = events["tool.finished"]["sources"]
    assert events["tool.started"]["sources"] == []
    assert source["ref"].startswith("#source-")
    assert source == {
        "kind": "document",
        "ref": source["ref"],
        "title": "handbuch.pdf",
        "url": None,
        "collection": "handbooks",
        "personal": False,
        "pages": [[3, 5]],
        "chunks": [4],
    }
    assert stored_line(client, cid)["sources"] == [source]

    # The model gets the reference with the hit and is told how to use it.
    request = fake_llm.requests[-1]
    (result,) = [m["content"] for m in request["messages"] if m["role"] == "tool"]
    assert result.startswith("<<<TOOL-RESULT-")
    assert f'"cite": "{source["ref"]}"' in result
    assert "Wissenssuche: Belegen Sie" in request["messages"][0]["content"]

    text = client.get(f"/api/v1/conversations/{cid}/export").text
    assert f"Suchtreffer:\n- handbuch.pdf, Seite 3-5 (handbooks) [{source['ref']}]" in text
    # The terms stay in the installation, unlike those of a web search.
    assert "Gesucht:" not in text


def test_a_document_is_listed_once_with_all_its_pages() -> None:
    hits = [
        hit("a/handbuch.pdf", 9, (12, 12)),
        hit("a/handbuch.pdf", 2, (3, 4)),
        hit("a/preise.xlsx", 0),
        hit("a/handbuch.pdf", 3, (5, 6)),
        # The same name in another folder is another document.
        hit("b/handbuch.pdf", 1, (1, 1)),
    ]
    found = read(hits)
    assert [(s["title"], s["pages"], s["chunks"]) for s in found] == [
        ("handbuch.pdf", [[3, 6], [12, 12]], [2, 3, 9]),
        ("preise.xlsx", [], [0]),
        ("handbuch.pdf", [[1, 1]], [1]),
    ]
    assert len({s["ref"] for s in found}) == 3
    # The reference does not depend on the hits: a later search names the document alike.
    assert read(hits[:1])[0]["ref"] == found[0]["ref"]
    assert read(hits[:1], "archive")[0]["ref"] != found[0]["ref"]


def test_the_documents_of_several_results_are_joined() -> None:
    first, second = read([hit("h.pdf", 1, (1, 2))]), read([hit("h.pdf", 5, (3, 3))])
    (joined,) = knowledge.joined([*first, *second])
    assert (joined["pages"], joined["chunks"]) == ([[1, 3]], [1, 5])
    # What was read before stays as it was.
    assert first[0]["pages"] == [[1, 2]]


@pytest.mark.parametrize(
    ("start", "end", "pages"),
    [
        (3, None, [[3, 3]]),
        (7, 2, [[7, 7]]),
        (0, 4, []),
        (-1, 4, []),
        (True, True, []),
        ("3", "5", []),
        (3.5, 5, []),
        (None, 5, []),
    ],
)
def test_only_whole_pages_from_one_count(start: Any, end: Any, pages: list[list[int]]) -> None:
    item = {**hit("h.pdf", 0), "page_start": start, "page_end": end}
    assert read([item])[0]["pages"] == pages


def test_names_are_plain_text() -> None:
    name = "Rech\u202enung\x00\n<img src=x onerror=alert(1)>" + "x" * 500
    (source,) = read([hit("x.pdf", 0, file_name=name)], "hand\u200bbooks\n")
    assert source["title"].startswith("Rechnung<img src=x onerror=alert(1)>xxx")
    assert len(source["title"]) == 200
    assert source["collection"] == "handbooks"


def test_the_name_falls_back_to_title_path_and_id() -> None:
    def named(**payload: Any) -> str:
        return str(read([{"id": "4711", "payload": payload}])[0]["title"])

    assert named(metadata={"file_name": "m.pdf"}, title="T") == "m.pdf"
    assert named(title="T", source="a/b.pdf") == "T"
    assert named(source="a\\b.pdf") == "b.pdf"
    assert named() == "4711"
    assert read([{"id": "4711", "payload": None, "page_start": 2}])[0]["pages"] == [[2, 2]]


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "file:///etc/passwd",
        "https://a.example@b.example/",
        "data:text/html,x",
    ],
)
def test_only_a_safe_web_address_becomes_a_link(url: str) -> None:
    safe = "https://files.example.org/h.pdf"
    assert read([hit("h.pdf", 0, web_url=safe)])[0]["url"] == safe
    assert read([hit("h.pdf", 0, web_url=url)])[0]["url"] is None
    text = knowledge.result_text(
        answer([hit("h.pdf", 0, web_url=url)])["structuredContent"], "read_document", {}, 10_000
    )
    assert text is not None and url not in text


def test_the_own_documents_have_no_technical_collection_name() -> None:
    item = {"id": "1", "payload": {"document_id": "d1", "title": "Notiz", "chunk_index": 0}}
    text = knowledge.result_text({"results": [item]}, "search_personal_documents", {}, 10_000)
    (own,) = knowledge.sources(text)
    assert (own["title"], own["collection"], own["personal"]) == ("Notiz", None, True)
    # The search over all collections marks them itself; it is the same document.
    marked = {**item, "collection": "personal-5f3a", "personal": True}
    text = knowledge.result_text({"results": [marked]}, "search_my_collections", {}, 10_000)
    assert knowledge.sources(text) == [own]


def test_a_long_answer_keeps_whole_hits_and_says_where_to_read_on() -> None:
    hits = [hit("h.pdf", n, (n + 1, n + 1), filler="x" * 200) for n in range(20)]
    payload = {"results": hits, "count": 20, "total_chunks": 40, "next_offset": 20}
    text = knowledge.result_text(payload, "read_document", {"collection": "c"}, 3_000)
    assert text is not None and len(text) <= 3_000
    kept = json.loads(text)
    count = len(kept["results"])
    assert 0 < count < 20
    assert (kept["count"], kept["left_out"], kept["next_offset"]) == (count, 20 - count, count)
    assert knowledge.sources(text)[0]["pages"] == [[1, count]]
    # Not even one hit fits: the caller cuts the text, and nothing is listed.
    assert knowledge.result_text(payload, "read_document", {}, 50) is None


def test_a_shortened_keyword_search_is_read_on_from_the_id_of_the_first_hit_left_out() -> None:
    hits = [{**hit("h.pdf", n, filler="x" * 200), "id": f"point-{n}"} for n in range(20)]
    payload = {"results": hits, "count": 20, "next_offset": "point-20"}
    text = knowledge.result_text(payload, "search_collection_by_keyword", {}, 3_000)
    assert text is not None and len(text) <= 3_000
    kept = json.loads(text)
    assert kept["next_offset"] == f"point-{len(kept['results'])}"


def test_a_long_answer_of_many_hits_is_not_written_again_for_each_one_left_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    written: list[int] = []
    dumps = json.dumps

    def counted(value: Any, **options: Any) -> str:
        text = dumps(value, **options)
        written.append(len(text))
        return text

    hits = [{"id": n, "payload": {"file_name": "a.pdf"}} for n in range(3_000)]
    monkeypatch.setattr(knowledge.json, "dumps", counted)
    text = knowledge.result_text({"results": hits}, "search_my_collections", {}, 20_000)
    monkeypatch.undo()

    assert text is not None and 19_000 < len(text) <= 20_000
    kept = json.loads(text)
    assert kept["count"] + kept["left_out"] == 3_000
    # The whole answer once, each hit once, and the shortened answer.
    assert sum(written) < 1_000_000


def test_unreadable_text_has_no_sources() -> None:
    for text in (
        None,
        "",
        "no json",
        "[]",
        '{"results": 3}',
        '{"results": ["x", null]}',
        "[" * 9999,
    ):
        assert knowledge.sources(text) == []


def test_another_server_does_not_pose_as_the_knowledge_search(
    mcp_client: Callable[..., TestClient], services_file: Path, fake_llm: FakeLiteLLM
) -> None:
    # Same tools, same answers and a name that reads alike, under another entry.
    imitation = library_entry("qdrant-collections", "other")
    write_catalogue(services_file, catalogue(imitation))
    client = started(mcp_client)
    cid = _new_conversation(client)

    events = asked(client, fake_llm, cid)

    assert events["tool.finished"]["status"] == "done"
    assert "sources" not in events["tool.finished"]
    assert stored_line(client, cid)["sources"] is None
    assert "Wissenssuche:" not in fake_llm.requests[-1]["messages"][0]["content"]


def test_a_failed_search_and_the_switched_off_setting_list_nothing(
    mcp_client: Callable[..., TestClient], library: FakeMcpServer, fake_llm: FakeLiteLLM
) -> None:
    client = started(mcp_client)
    library.respond = lambda name, authorization: {**answer([hit("h.pdf", 0)]), "isError": True}
    cid = _new_conversation(client)
    events = asked(client, fake_llm, cid)
    assert (events["tool.finished"]["status"], events["tool.finished"]["sources"]) == ("failed", [])
    assert stored_line(client, cid)["sources"] == []

    library.respond = lambda name, authorization: answer([hit("h.pdf", 0)])
    client.app.state.work.settings.knowledge_server = ""  # type: ignore[attr-defined]
    cid = _new_conversation(client)
    assert "sources" not in asked(client, fake_llm, cid)["tool.finished"]
    assert stored_line(client, cid)["sources"] is None


def test_the_class_of_a_result_still_counts(
    mcp_client: Callable[..., TestClient], library: FakeMcpServer, fake_llm: FakeLiteLLM
) -> None:
    client = started(mcp_client)
    confidential = {**answer([hit("h.pdf", 0)]), "_meta": {"papaia/data_class": "confidential"}}
    library.respond = lambda name, authorization: confidential
    cid = _new_conversation(client)

    events = asked(client, fake_llm, cid)

    assert events["turn.finished"]["data_class"] == "confidential"
    assert admin_servers(client)[SLUG]["max_class"] == "confidential"


def test_the_rule_is_there_in_both_languages() -> None:
    from datetime import date

    for locale, words in (("de", "Wissenssuche:"), ("en", "Knowledge search:")):
        base = {"name": "p", "locale": locale, "override": "", "today": date(2026, 12, 24)}
        assert words in system_prompt(**base, tools=True, knowledge=True)  # type: ignore[arg-type]
        assert words not in system_prompt(**base, tools=True)  # type: ignore[arg-type]


def test_a_resource_link_keeps_its_address() -> None:
    link = {"type": "resource_link", "name": "Bericht\n", "uri": "docs://bericht/7"}
    result = ToolResult(content=[link, {"type": "resource_link", "uri": "docs://8"}])
    assert result.text(1000) == "[Bericht: docs://bericht/7]\n[docs://8]"
