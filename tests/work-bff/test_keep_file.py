"""Keeping a sent file among the person's own documents (`work_bff.files.keep`)."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

import test_mcp
from conftest import FakeLiteLLM, assert_envelope, audit_rows, delta, read_events
from mcpfakes import FakeMcpServer, exchanged_for, tool
from test_files import upload
from test_mcp import _new_conversation, approve, catalogue, entry, operation, sign_in
from work_bff.api import files as api_files
from work_bff.db import Conversation
from work_bff.files import keep
from work_bff.mcp.service import McpService

issuer, qdrant, mcp_client = test_mcp.issuer, test_mcp.qdrant, test_mcp.mcp_client

SLUG = "qdrant-collections"
TEXT = "Der Mietvertrag endet am 31. Mai 2027."


class Library(FakeMcpServer):
    """The person's own documents, as the search server keeps them."""

    def __init__(self) -> None:
        super().__init__(
            [tool(name, read_only=name == keep.LIST) for name in sorted(keep.TOOLS)],
            check=exchanged_for("mcp-library"),
        )
        self.documents: dict[str, dict[str, Any]] = {}
        self.named: str | None = "personal"
        self.named_after: str | None = None
        self.respond = self._respond

    def _respond(self, name: str, _authorization: str | None) -> dict[str, Any]:
        arguments = self.calls[-1][1]
        body: dict[str, Any] = {"data_class": self.named}
        if name == keep.ADD:
            self.documents[arguments["document_id"]] = arguments
            body = {"data_class": self.named_after or self.named, "chunks": 1}
        elif name == keep.DELETE:
            body = {"deleted": self.documents.pop(arguments["document_id"], None) is not None}
        return {
            "content": [{"type": "text", "text": json.dumps(body)}],
            "structuredContent": body,
        }

    @property
    def called(self) -> list[str]:
        return [name for name, _ in self.calls]


@pytest.fixture
def library() -> Library:
    return Library()


@pytest.fixture
def router(library: Library) -> Any:
    router = test_mcp.Router()
    router.add("library", library.handler)
    return router


@pytest.fixture
def services_file(tmp_path: Path) -> Path:
    path = tmp_path / "services.json"
    operations = [
        operation(keep.LIST, data_class="personal"),
        operation(keep.ADD, "write", data_class="personal"),
        operation(keep.DELETE, "delete", data_class="personal"),
    ]
    library = entry(
        "qdrant.collections", "http://library:8000/mcp", audience="mcp-library",
        operations=operations,
    )  # fmt: skip
    test_mcp.write_catalogue(path, catalogue(library))
    return path


@pytest.fixture
def client(
    mcp_client: Callable[..., TestClient], library: Library, fake_llm: FakeLiteLLM
) -> TestClient:
    client = mcp_client(file_data_class="personal")
    sign_in(client)
    approve(client, SLUG, sorted(keep.TOOLS), max_class="personal")
    library.calls.clear()
    return client


def sent(client: TestClient, fake_llm: FakeLiteLLM, text: str = TEXT) -> str:
    """The address of a file the person sent with a message."""
    cid = _new_conversation(client)
    [(_, stored)] = read_events(upload(client, cid, "vertrag.txt", text.encode()))
    fake_llm.queue = [[delta("Gut."), "[DONE]"]]
    answer = client.post(
        f"/api/v1/conversations/{cid}/messages",
        json={"content": "Was steht darin?", "files": [stored["id"]]},
    )
    assert answer.status_code == 200, answer.text
    return f"/api/v1/conversations/{cid}/files/{stored['id']}"


def refusal(client: TestClient, path: str) -> tuple[str, int]:
    """The reason and the status of a refusal inside the stream."""
    [(event, body)] = read_events(client.post(f"{path}/keep"))
    assert event == "file.refused"
    return body["contract_code"], body["status"]


def test_a_sent_file_is_kept_and_taken_out_again(
    client: TestClient, library: Library, fake_llm: FakeLiteLLM
) -> None:
    assert client.get("/api/v1/me").json()["files"]["keep"] is True
    path = sent(client, fake_llm)
    file_id = path.rsplit("/", 1)[-1]
    before = len(audit_rows(client))

    assert read_events(client.post(f"{path}/keep")) == [("file.kept", {"id": file_id})]
    assert library.documents == {
        file_id: {
            "text": TEXT,
            "document_id": file_id,
            "title": "vertrag.txt",
            "metadata": {
                "file_name": "vertrag.txt",
                "media_type": "text/plain",
                "bytes": len(TEXT),
            },
        }
    }
    # Again: the same document, not a second one.
    client.post(f"{path}/keep")
    assert len(library.documents) == 1

    assert client.delete(f"{path}/keep").status_code == 204
    assert library.documents == {}
    rows = audit_rows(client)[before:]
    assert [(r["operation"], r["result"]) for r in rows] == [
        (keep.ADD, "allowed"),
        (keep.ADD, "allowed"),
        (keep.DELETE, "allowed"),
    ]
    assert {r["catalog_id"] for r in rows} == {"qdrant.collections"}
    assert "vertrag" not in json.dumps(rows) and "Mietvertrag" not in json.dumps(rows)


def test_with_the_default_class_of_files_nothing_is_sent(
    mcp_client: Callable[..., TestClient], library: Library, fake_llm: FakeLiteLLM
) -> None:
    client = mcp_client()
    sign_in(client)
    approve(client, SLUG, sorted(keep.TOOLS), max_class="personal")
    path = sent(client, fake_llm)
    library.calls.clear()
    assert refusal(client, path) == ("keep_class", 403)
    assert library.called == []


def test_a_file_above_the_class_of_the_storing_operation_is_not_sent(
    mcp_client: Callable[..., TestClient],
    library: Library,
    fake_llm: FakeLiteLLM,
    services_file: Path,
) -> None:
    operations = [
        operation(keep.LIST, data_class="personal"),
        operation(keep.ADD, "write", data_class="internal"),
        operation(keep.DELETE, "delete", data_class="personal"),
    ]
    held = entry(
        "qdrant.collections", "http://library:8000/mcp", audience="mcp-library",
        operations=operations,
    )  # fmt: skip
    test_mcp.write_catalogue(services_file, catalogue(held))
    client = mcp_client(file_data_class="personal")
    sign_in(client)
    approve(client, SLUG, sorted(keep.TOOLS), max_class="personal")
    path = sent(client, fake_llm)
    library.calls.clear()
    assert refusal(client, path) == ("keep_class", 403)
    assert library.called == []


@pytest.mark.parametrize("named", ["internal", None, "top_secret"])
def test_documents_of_a_lower_or_unknown_class_get_no_file(
    client: TestClient, library: Library, fake_llm: FakeLiteLLM, named: str | None
) -> None:
    path = sent(client, fake_llm)
    library.named = named
    assert refusal(client, path) == ("keep_class", 403)
    assert library.called == [keep.LIST]


def test_a_document_stored_under_a_lower_class_is_taken_back(
    client: TestClient, library: Library, fake_llm: FakeLiteLLM
) -> None:
    path = sent(client, fake_llm)
    library.named_after = "internal"
    assert refusal(client, path) == ("keep_class", 403)
    assert library.called == [keep.LIST, keep.ADD, keep.DELETE]
    assert library.documents == {}


def test_a_file_keeps_the_class_its_conversation_reached(
    client: TestClient, library: Library, fake_llm: FakeLiteLLM
) -> None:
    """Lowering the setting later opens no file of an older conversation."""
    settings = client.app.state.work.settings  # type: ignore[attr-defined]
    settings.file_data_class = "professional_secret"
    path = sent(client, fake_llm)
    settings.file_data_class = "personal"
    assert refusal(client, path) == ("keep_class", 403)
    assert library.called == []


def test_only_an_own_and_sent_file_can_be_kept(
    client: TestClient, library: Library, fake_llm: FakeLiteLLM
) -> None:
    path = sent(client, fake_llm)
    cid = _new_conversation(client)
    [(_, stored)] = read_events(upload(client, cid, "a.txt", b"Text"))
    unsent = f"/api/v1/conversations/{cid}/files/{stored['id']}/keep"
    elsewhere = f"/api/v1/conversations/{cid}/files/{path.rsplit('/', 1)[-1]}/keep"
    for address in (unsent, elsewhere):
        assert_envelope(client.post(address), "PK-ACCESS-001", 404)
        assert_envelope(client.delete(address), "PK-ACCESS-001", 404)
    assert library.called == []


def test_without_the_approved_tools_it_is_not_offered(
    mcp_client: Callable[..., TestClient], library: Library, fake_llm: FakeLiteLLM
) -> None:
    client = mcp_client(file_data_class="personal")
    sign_in(client)
    approve(client, SLUG, [keep.LIST], max_class="personal")
    assert client.get("/api/v1/me").json()["files"]["keep"] is False
    path = sent(client, fake_llm)
    library.calls.clear()
    body = assert_envelope(client.post(f"{path}/keep"), "PK-CONFLICT-001", 409)
    assert body["contract_code"] == "keep_off"
    assert library.called == []


def test_a_failure_of_the_search_server_is_named_and_recorded(
    client: TestClient, library: Library, fake_llm: FakeLiteLLM
) -> None:
    path = sent(client, fake_llm)
    library.is_error, library.respond = True, None
    assert refusal(client, path) == ("keep_failed", 502)
    row = audit_rows(client)[-1]
    assert (row["operation"], row["result"]) == (keep.ADD, "error")
    # The place is given back: the next attempts are not refused as too many.
    for _ in range(3):
        assert refusal(client, path) == ("keep_failed", 502)


def together(client: TestClient, work: Callable[[httpx.AsyncClient], Any]) -> Any:
    """Runs requests of the signed-in person at the same time."""

    async def run() -> Any:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=client.app),
            base_url=str(client.base_url),
            cookies=client.cookies,
            headers=client.headers,
        ) as http:
            return await work(http)

    assert client.portal is not None
    return client.portal.call(run)


def slow_storing(monkeypatch: pytest.MonkeyPatch) -> None:
    original = McpService.call

    async def call(self: McpService, *args: Any, **kwargs: Any) -> Any:
        if args[2] == keep.ADD:
            await asyncio.sleep(0.5)
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(McpService, "call", call)


def test_requests_arriving_together_count_each_other(
    client: TestClient, library: Library, fake_llm: FakeLiteLLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = [sent(client, fake_llm) for _ in range(4)]
    original = api_files.require_effect

    async def later(*args: Any, **kwargs: Any) -> Any:
        await asyncio.sleep(0.1)
        return await original(*args, **kwargs)

    monkeypatch.setattr(api_files, "require_effect", later)
    slow_storing(monkeypatch)

    async def all_at_once(http: httpx.AsyncClient) -> list[httpx.Response]:
        return await asyncio.gather(*(http.post(f"{path}/keep") for path in paths))

    answers = together(client, all_at_once)
    assert sorted(a.status_code for a in answers) == [200, 200, 429, 429]
    assert len(library.documents) == api_files.PER_PERSON
    # Every place is given back.
    assert client.app.state.work.keeping == {}  # type: ignore[attr-defined]


def test_a_file_being_kept_is_neither_removed_nor_kept_again(
    client: TestClient, library: Library, fake_llm: FakeLiteLLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = sent(client, fake_llm)
    slow_storing(monkeypatch)

    async def meanwhile(http: httpx.AsyncClient) -> list[httpx.Response]:
        keeping = asyncio.create_task(http.post(f"{path}/keep"))
        await asyncio.sleep(0.2)
        others = [await http.delete(f"{path}/keep"), await http.post(f"{path}/keep")]
        return [await keeping, *others]

    kept, *refused = together(client, meanwhile)
    assert "file.kept" in kept.text
    for answer in refused:
        assert_envelope(answer, "PK-RATE-001", 429)
    assert len(library.documents) == 1
    assert client.delete(f"{path}/keep").status_code == 204
    assert library.documents == {}


def test_a_document_that_cannot_be_taken_back_is_named(
    client: TestClient, library: Library, fake_llm: FakeLiteLLM
) -> None:
    path = sent(client, fake_llm)
    library.named_after = "internal"
    answer = library.respond
    assert answer is not None

    def no_removal(name: str, authorization: str | None) -> dict[str, Any]:
        if name == keep.DELETE:
            return {"content": [{"type": "text", "text": "not now"}], "isError": True}
        return answer(name, authorization)

    library.respond = no_removal
    assert refusal(client, path) == ("keep_left", 502)
    assert len(library.documents) == 1
    row = audit_rows(client)[-1]
    assert (row["operation"], row["result"]) == (keep.ADD, "error")
    # The person removes it once the server does so again.
    library.respond = answer
    assert client.delete(f"{path}/keep").status_code == 204
    assert library.documents == {}


def test_a_longer_text_than_the_server_takes_is_not_sent(
    client: TestClient, library: Library, fake_llm: FakeLiteLLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = sent(client, fake_llm)
    monkeypatch.setattr(keep, "TEXT_MAX_CHARS", len(TEXT) - 1)
    assert refusal(client, path) == ("keep_too_long", 422)
    assert library.called == []
    monkeypatch.setattr(keep, "TEXT_MAX_CHARS", len(TEXT))
    assert read_events(client.post(f"{path}/keep"))[0][0] == "file.kept"


def test_a_server_that_refuses_to_name_the_class_is_a_refusal_by_class(
    client: TestClient, library: Library, fake_llm: FakeLiteLLM
) -> None:
    path = sent(client, fake_llm)
    text = "class_exceeded: collection 'personal-00' holds data of class 'professional_secret'"
    library.respond = lambda *_: {"content": [{"type": "text", "text": text}], "isError": True}
    assert refusal(client, path) == ("keep_class", 403)
    assert library.called == [keep.LIST]


def test_an_unexpected_failure_leaves_a_row_too(
    client: TestClient, fake_llm: FakeLiteLLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = sent(client, fake_llm)

    async def broken(*_: Any) -> None:
        raise RuntimeError("broken")

    monkeypatch.setattr(keep, "keep", broken)
    [(event, body)] = read_events(client.post(f"{path}/keep"))
    assert (event, body["code"]) == ("file.refused", "PK-INTERNAL-001")
    row = audit_rows(client)[-1]
    assert (row["operation"], row["result"], row["error_code"]) == (
        keep.ADD,
        "error",
        "PK-INTERNAL-001",
    )


def test_an_unexpected_failure_of_a_removal_leaves_a_row(
    mcp_client: Callable[..., TestClient],
    library: Library,
    fake_llm: FakeLiteLLM,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = mcp_client(file_data_class="personal", raise_server_exceptions=False)
    sign_in(client)
    approve(client, SLUG, sorted(keep.TOOLS), max_class="personal")
    path = sent(client, fake_llm)

    async def broken(*_: Any) -> None:
        raise RuntimeError("broken")

    monkeypatch.setattr(keep, "drop", broken)
    assert_envelope(client.delete(f"{path}/keep"), "PK-INTERNAL-001", 500)
    row = audit_rows(client)[-1]
    assert (row["operation"], row["result"], row["error_code"]) == (
        keep.DELETE,
        "error",
        "PK-INTERNAL-001",
    )
    assert client.app.state.work.keeping == {}  # type: ignore[attr-defined]


def test_a_shutdown_while_a_file_is_kept_leaves_a_row(
    mcp_client: Callable[..., TestClient],
    library: Library,
    fake_llm: FakeLiteLLM,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = mcp_client(file_data_class="personal")
    sign_in(client)
    approve(client, SLUG, sorted(keep.TOOLS), max_class="personal")
    path = sent(client, fake_llm)
    state = client.app.state.work  # type: ignore[attr-defined]
    database = state.settings.database_url.split("///", 1)[1]
    original = McpService.call
    storing = asyncio.Event()

    async def never(self: McpService, *args: Any, **kwargs: Any) -> Any:
        if args[2] != keep.ADD:
            return await original(self, *args, **kwargs)
        storing.set()
        await asyncio.sleep(3600)

    monkeypatch.setattr(McpService, "call", never)

    async def leave(http: httpx.AsyncClient) -> None:
        # The person closes the page: the request ends, the task goes on.
        request = asyncio.create_task(http.post(f"{path}/keep"))
        async with asyncio.timeout(5):
            await storing.wait()
        request.cancel()

    together(client, leave)
    assert len(state.background) == 1
    written: list[dict[str, Any]] = []
    dispose = state.db.dispose

    async def closing() -> None:
        with sqlite3.connect(database) as conn:
            bodies = conn.execute("SELECT body FROM audit_outbox ORDER BY source_seq").fetchall()
        written.extend(json.loads(body) for (body,) in bodies)
        await dispose()

    # The row is there before the database is closed, not only when the event loop is torn down.
    monkeypatch.setattr(state.db, "dispose", closing)
    client.__exit__(None, None, None)
    [row] = [r for r in written if r["operation"] == keep.ADD]
    assert (row["result"], row["error_code"]) == ("error", "PK-INTERNAL-001")


def test_the_files_of_another_person_are_not_found(
    client: TestClient, library: Library, fake_llm: FakeLiteLLM
) -> None:
    path = sent(client, fake_llm)

    async def hand_over() -> None:
        async with client.app.state.work.db.sessionmaker() as db, db.begin():  # type: ignore[attr-defined]
            await db.execute(update(Conversation).values(owner="someone-else"))

    assert client.portal is not None
    client.portal.call(hand_over)
    assert_envelope(client.post(f"{path}/keep"), "PK-ACCESS-001", 404)
    assert_envelope(client.delete(f"{path}/keep"), "PK-ACCESS-001", 404)
    assert library.called == []


def test_nothing_is_sent_while_the_platform_is_halted(
    mcp_client: Callable[..., TestClient],
    library: Library,
    fake_llm: FakeLiteLLM,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def halt(active: bool) -> None:
        document = {"active": active, "by": "host:ops", "reason": "test", "since": 1790000000}
        (tmp_path / "state").mkdir(exist_ok=True)
        (tmp_path / "state" / "halt.json").write_text(json.dumps(document), encoding="utf-8")

    halt(False)
    monkeypatch.setenv("PAPAIA_HALT_DIR", str(tmp_path / "state"))
    client = mcp_client(file_data_class="personal")
    sign_in(client)
    approve(client, SLUG, sorted(keep.TOOLS), max_class="personal")
    path = sent(client, fake_llm)
    library.calls.clear()
    halt(True)
    assert_envelope(client.post(f"{path}/keep"), "PK-HALT-001", 503)
    assert_envelope(client.delete(f"{path}/keep"), "PK-HALT-001", 503)
    assert library.called == []
    rows = audit_rows(client)[-2:]
    assert [(r["operation"], r["result"]) for r in rows] == [
        (keep.ADD, "denied"),
        (keep.DELETE, "denied"),
    ]
    # A refused request holds no place.
    assert client.app.state.work.keeping == {}  # type: ignore[attr-defined]
