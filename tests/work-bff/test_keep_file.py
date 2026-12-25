"""Keeping a sent file among the person's own documents (`work_bff.files.keep`)."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import test_mcp
from conftest import FakeLiteLLM, assert_envelope, audit_rows, delta, read_events
from mcpfakes import FakeMcpServer, exchanged_for, tool
from test_files import upload
from test_mcp import _new_conversation, approve, catalogue, entry, operation, sign_in
from work_bff.files import keep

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
