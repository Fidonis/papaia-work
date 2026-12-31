"""Projects: chats of one topic with instructions and files of their own. What a step of such a
chat gets of them, under which data class, whose they are, and that they go with the person's
deletions, export and erasure."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from sqlalchemy import func, select

import test_files
from conftest import FakeLiteLLM, assert_envelope, audit_rows, delta, read_events
from mcpfakes import tool_call
from test_files import (
    PNG,
    FakeExtract,
    conversation,
    extracted,
    say,
    system_of,
    untagged,
    upload,
)
from work_bff import projects
from work_bff.config import Settings
from work_bff.db import (
    Conversation,
    ConversationProject,
    Database,
    Message,
    MessageTool,
    PendingAction,
    Project,
    ProjectFile,
)
from work_bff.engine import prompts
from work_bff.erasure import person
from work_bff.files import search, store
from work_bff.me import data as me_data
from work_bff.me.declaration import EXPORT_SCHEMA_FILE

# The fixtures of the file tests.
files_client, service = test_files.files_client, test_files.service

FilesClient = Callable[..., TestClient]
RULES = "Prüfe Betrag und Datum jeder Rechnung."


def create(client: TestClient, name: str = "Rechnungen", instructions: str = RULES) -> str:
    response = client.post("/api/v1/projects", json={"name": name, "instructions": instructions})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def add_file(client: TestClient, project: str, name: str = "regeln.txt") -> str:
    response = client.post(
        f"/api/v1/projects/{project}/files",
        content=b"Skonto nur bei Zahlung in 14 Tagen.",
        headers={"Content-Type": "application/octet-stream", "X-File-Name": name},
    )
    events = read_events(response)
    assert [e for e, _ in events] == ["file.stored"], events
    return str(events[0][1]["id"])


def chat_in(client: TestClient, project: str) -> str:
    response = client.post("/api/v1/conversations", json={"project": project})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def run(settings: Settings, work: Callable[[Database], Any]) -> Any:
    async def call() -> Any:
        db = Database(settings.database_url)
        try:
            return await work(db)
        finally:
            await db.dispose()

    return asyncio.run(call())


def rows(settings: Settings, model: Any) -> int:
    async def count(db: Database) -> int:
        async with db.sessionmaker() as session:
            return int(await session.scalar(select(func.count()).select_from(model)) or 0)

    return int(run(settings, count))


def someone_else(client: TestClient, settings: Settings, project: str, chat: str) -> None:
    """Hands the project and a chat to another person."""

    async def move(db: Database) -> None:
        async with db.sessionmaker() as session, session.begin():
            (await session.get_one(Project, project)).owner = "someone-else"
            (await session.get_one(Conversation, chat)).owner = "someone-else"

    run(settings, move)


# --- the project itself --------------------------------------------------------------------------


def test_a_project_is_created_changed_and_listed(
    files_client: FilesClient, settings: Settings
) -> None:
    client = files_client(extract_url="")
    project = create(client, "  Rechnungen\n2026 ", "  Kurz antworten.  ")

    shown = client.get(f"/api/v1/projects/{project}").json()
    assert shown["name"] == "Rechnungen 2026"
    assert shown["instructions"] == "Kurz antworten."
    assert (shown["files"], shown["chats"], shown["files_limit"]) == ([], [], 20)

    changed = client.put(f"/api/v1/projects/{project}", json={"name": "Angebote"}).json()
    assert (changed["name"], changed["instructions"]) == ("Angebote", "")
    listed = client.get("/api/v1/projects").json()
    assert [(p["id"], p["name"]) for p in listed["items"]] == [(project, "Angebote")]
    assert listed["limit"] == 100
    operations = [row["operation"] for row in audit_rows(client)]
    assert {"create_project", "change_project"} <= set(operations)


def test_a_project_needs_a_name(files_client: FilesClient) -> None:
    client = files_client(extract_url="")

    assert_envelope(client.post("/api/v1/projects", json={"name": "  "}), "PK-INPUT-001", 422)


def test_a_person_has_so_many_projects(
    files_client: FilesClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(projects, "PROJECTS_MAX", 1)
    client = files_client(extract_url="")
    create(client)

    refused = client.post("/api/v1/projects", json={"name": "Zweites"})

    assert_envelope(refused, "PK-CONFLICT-001", 409)


def test_another_person_reaches_nothing_of_a_project(
    files_client: FilesClient, settings: Settings
) -> None:
    client = files_client(extract_url="")
    project = create(client)
    file_id = add_file(client, project)
    chat = chat_in(client, project)
    own = conversation(client)
    someone_else(client, settings, project, chat)

    assert client.get("/api/v1/projects").json()["items"] == []
    base = f"/api/v1/projects/{project}"
    for answer in (
        client.get(base),
        client.put(base, json={"name": "Meins"}),
        client.delete(base),
        client.get(f"{base}/files/{file_id}"),
        client.delete(f"{base}/files/{file_id}"),
        client.put(f"{base}/chats/{own}"),
        client.delete(f"{base}/chats/{own}"),
        client.post("/api/v1/conversations", json={"project": project}),
    ):
        assert_envelope(answer, "PK-ACCESS-001", 404)
    refused = client.post(f"{base}/files", content=b"x", headers={"X-File-Name": "x.txt"})
    assert_envelope(refused, "PK-ACCESS-001", 404)
    assert (rows(settings, Project), rows(settings, ProjectFile)) == (1, 1)
    # Nor does a conversation of the person's own move into it, or another's chat into a project.
    mine = create(client, "Meines")
    assert_envelope(client.put(f"/api/v1/projects/{mine}/chats/{chat}"), "PK-ACCESS-001", 404)


# --- what a chat of the project gets -------------------------------------------------------------


def test_every_chat_of_the_project_gets_instructions_and_files(
    files_client: FilesClient, fake_llm: FakeLiteLLM
) -> None:
    client = files_client(extract_url="")
    project = create(client)
    add_file(client, project)
    first, second = chat_in(client, project), chat_in(client, project)

    for chat in (first, second):
        say(client, chat, "Gilt Skonto?")
        system = untagged(system_of(fake_llm.requests[-1]))
        assert "## Projekt „Rechnungen“" in system
        assert RULES in system
        assert "<<<FILE-*>>> regeln.txt · text/plain · professional_secret" in system
        assert "Skonto nur bei Zahlung in 14 Tagen." in system
        assert fake_llm.classes[-1] == "professional_secret"
        detail = client.get(f"/api/v1/conversations/{chat}").json()
        assert detail["project"] == {"id": project, "name": "Rechnungen"}
        assert detail["data_class"] == "professional_secret"
    assert [c["id"] for c in client.get(f"/api/v1/projects/{project}").json()["chats"]] == [
        second,
        first,
    ]


def test_a_chat_outside_gets_nothing_of_the_project(
    files_client: FilesClient, fake_llm: FakeLiteLLM
) -> None:
    client = files_client(extract_url="")
    project = create(client)
    add_file(client, project)
    chat = conversation(client)

    say(client, chat, "Hallo")

    assert "Skonto" not in json.dumps(fake_llm.requests[-1], ensure_ascii=False)
    assert fake_llm.classes[-1] == "internal"


def test_a_chat_moved_in_and_out(files_client: FilesClient, fake_llm: FakeLiteLLM) -> None:
    client = files_client(extract_url="")
    project = create(client)
    add_file(client, project)
    chat = conversation(client)
    say(client, chat, "Hallo")

    assert client.put(f"/api/v1/projects/{project}/chats/{chat}").status_code == 204
    say(client, chat, "Gilt Skonto?")
    assert RULES in system_of(fake_llm.requests[-1])

    assert client.delete(f"/api/v1/projects/{project}/chats/{chat}").status_code == 204
    say(client, chat, "Und jetzt?")

    assert RULES not in system_of(fake_llm.requests[-1])
    # The class never drops.
    assert fake_llm.classes[-1] == "professional_secret"
    assert client.get(f"/api/v1/conversations/{chat}").json()["project"] is None


def test_a_long_file_of_the_project_is_searched(
    files_client: FilesClient,
    service: FakeExtract,
    fake_llm: FakeLiteLLM,
    settings: Settings,
) -> None:
    client = files_client(file_context_chars=1_000)
    project = create(client, instructions="")
    text = "Einleitung. " * 200 + "\n\nDie Lieferfrist beträgt sechs Wochen."
    service.answer = extracted(text, "image/png", None)
    response = client.post(
        f"/api/v1/projects/{project}/files",
        content=PNG,
        headers={"X-File-Name": "plan.png"},
    )
    assert [e for e, _ in read_events(response)] == ["file.stored"]
    chat = chat_in(client, project)

    say(client, chat, "Wie lang ist die Lieferfrist?")

    request = fake_llm.requests[-1]
    system = system_of(request)
    assert "Only the first 1000 of" in system
    # A picture of a project goes as its text alone.
    assert "You do not get the picture itself" in system
    assert "image_url" not in json.dumps(request)
    notes = client.get(f"/api/v1/conversations/{chat}").json()["messages"][-1]["file_notes"]
    assert [(n["name"], n["state"]) for n in notes] == [("plan.png", "part")]

    async def find(db: Database) -> dict[str, Any]:
        async with db.sessionmaker() as session:
            owner = await session.scalar(select(Project.owner))
        return await search.find(
            db.sessionmaker,
            conversation_id=chat,
            owner=str(owner),
            asked=search.question({"query": "Lieferfrist"}),
        )

    found = run(settings, find)
    assert "sechs Wochen" in found["results"][0]["text"]
    assert found["results"][0]["payload"]["file_name"] == "plan.png"


def test_the_model_finds_passages_of_a_long_file_of_the_project(
    files_client: FilesClient, service: FakeExtract, fake_llm: FakeLiteLLM
) -> None:
    client = files_client(file_search="on", file_context_chars=1_000)
    project = create(client, instructions="")
    service.answer = extracted("Einleitung. " * 200 + "\n\nDie Lieferfrist beträgt sechs Wochen.")
    add_file(client, project, "plan.pdf")
    chat = chat_in(client, project)
    fake_llm.queue = [
        [tool_call("files__search_files", {"query": "Lieferfrist"}), "[DONE]"],
        [delta("Sechs Wochen."), "[DONE]"],
    ]

    say(client, chat, "Wie lang ist die Lieferfrist?")

    offered = [t["function"]["name"] for t in fake_llm.requests[0]["tools"]]
    assert "files__search_files" in offered
    [result] = [m for m in fake_llm.requests[-1]["messages"] if m["role"] == "tool"]
    assert "sechs Wochen" in result["content"]
    assert "plan.pdf" in result["content"]
    notes = client.get(f"/api/v1/conversations/{chat}").json()["messages"][-1]["file_notes"]
    assert [(n["name"], n["state"]) for n in notes] == [("plan.pdf", "search")]


def test_the_files_of_a_project_count_against_the_room(
    files_client: FilesClient, settings: Settings
) -> None:
    client = files_client(extract_url="", files_person_max_bytes=100)
    project = create(client)
    add_file(client, project)

    async def used(db: Database) -> int:
        async with db.sessionmaker() as session:
            owner = await session.scalar(select(Project.owner))
            return await store.used(session, str(owner))

    assert run(settings, used) == 70
    refused = upload(client, conversation(client), "noch.txt", b"x" * 40)
    assert_envelope(refused, "PK-INPUT-001", 422)


def test_a_project_holds_so_many_files(
    files_client: FilesClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store, "FILES_MAX", 1)
    client = files_client(extract_url="")
    project = create(client)
    add_file(client, project)
    address = f"/api/v1/projects/{project}/files"

    # Refused where the file is stored, and before it is read.
    late = client.post(address, content=b"x", headers={"X-File-Name": "x.txt"})
    assert [(e, d["contract_code"]) for e, d in read_events(late)] == [
        ("file.refused", "project_full")
    ]
    monkeypatch.setattr(projects, "FILES_MAX", 1)
    refused = client.post(address, content=b"x", headers={"X-File-Name": "x.txt"})

    assert_envelope(refused, "PK-CONFLICT-001", 409)
    assert rows(settings, ProjectFile) == 1


def test_a_file_is_downloaded_never_shown(files_client: FilesClient) -> None:
    client = files_client(extract_url="")
    project = create(client)
    file_id = add_file(client, project, "seite.html")

    answer = client.get(f"/api/v1/projects/{project}/files/{file_id}")

    assert answer.headers["content-type"] == "application/octet-stream"
    assert answer.headers["content-disposition"].startswith("attachment;")
    assert answer.headers["content-security-policy"] == "default-src 'none'; sandbox"


# --- deletion, export, erasure -------------------------------------------------------------------


def test_deleting_a_project_keeps_its_chats(
    files_client: FilesClient, settings: Settings, fake_llm: FakeLiteLLM
) -> None:
    client = files_client(extract_url="")
    project = create(client)
    add_file(client, project)
    chat = chat_in(client, project)
    say(client, chat, "Hallo")

    assert client.delete(f"/api/v1/projects/{project}").status_code == 204

    assert client.get(f"/api/v1/conversations/{chat}").json()["project"] is None
    assert (rows(settings, Project), rows(settings, ProjectFile)) == (0, 0)
    assert (rows(settings, ConversationProject), rows(settings, Conversation)) == (0, 1)
    say(client, chat, "Weiter")
    assert RULES not in system_of(fake_llm.requests[-1])
    assert "delete_project" in [row["operation"] for row in audit_rows(client)]


def test_deleting_a_file_takes_it_out_of_the_context(
    files_client: FilesClient, settings: Settings, fake_llm: FakeLiteLLM
) -> None:
    client = files_client(extract_url="")
    project = create(client)
    file_id = add_file(client, project)
    chat = chat_in(client, project)

    assert client.delete(f"/api/v1/projects/{project}/files/{file_id}").status_code == 204
    say(client, chat, "Hallo")

    assert "Skonto" not in system_of(fake_llm.requests[-1])
    assert RULES in system_of(fake_llm.requests[-1])
    assert rows(settings, ProjectFile) == 0
    assert_envelope(
        client.delete(f"/api/v1/projects/{project}/files/{file_id}"), "PK-ACCESS-001", 404
    )


def test_a_waiting_write_loses_what_it_held_of_a_deleted_project(
    files_client: FilesClient, settings: Settings
) -> None:
    client = files_client(extract_url="")
    project = create(client)
    chat = chat_in(client, project)
    section = prompts.project_section("Rechnungen", RULES, "", "de")
    messages = [{"role": "system", "content": f"Regeln.\n\n{section}\n\nNotizen."}]
    held = prompts.hold_project(messages, section, "stamp")

    async def keep(db: Database) -> None:
        async with db.sessionmaker() as session, session.begin():
            owner = str(await session.scalar(select(Project.owner)))
            answer = Message(conversation_id=chat, position=1, role="assistant")
            session.add(answer)
            await session.flush()
            line = MessageTool(message_id=answer.id, position=0, tool="t", status="pending")
            session.add(line)
            await session.flush()
            session.add(
                PendingAction(
                    conversation_id=chat,
                    owner=owner,
                    message_tool_id=line.id,
                    server_id="s",
                    tool="t",
                    call_id="c",
                    arguments={},
                    model="chat-large",
                    context=held,
                )
            )

    async def context(db: Database) -> list[dict[str, Any]]:
        async with db.sessionmaker() as session:
            return list((await session.scalars(select(PendingAction.context))).one() or [])

    run(settings, keep)
    assert RULES in run(settings, context)[0]["content"]
    assert client.delete(f"/api/v1/projects/{project}").status_code == 204

    assert run(settings, context) == [{"role": "system", "content": "Regeln.\n\nNotizen."}]


def test_a_held_project_goes_on_only_in_its_state() -> None:
    section = prompts.project_section("P", "Kurz.", "", "en")
    held = prompts.hold_project(
        [{"role": "system", "content": f"Rules.\n\n{section}"}], section, "p@1"
    )

    same, kept = prompts.held_project(held, "p@1")
    assert (same, kept) == ([{"role": "system", "content": f"Rules.\n\n{section}"}], section)
    changed, kept = prompts.held_project(held, "p@2")
    assert (changed, kept) == ([{"role": "system", "content": "Rules."}], "")
    assert prompts.held_project(changed, None) == (changed, "")


def test_projects_are_exported_and_erased_with_the_person(
    files_client: FilesClient, settings: Settings
) -> None:
    client = files_client(extract_url="")
    project = create(client)
    add_file(client, project)
    chat = chat_in(client, project)

    async def export(db: Database) -> tuple[dict[str, Any], str]:
        async with db.sessionmaker() as session:
            owner = str(await session.scalar(select(Project.owner)))
        who = {"sub": owner, "name": None, "email": None}
        document = await me_data.export_document(db.sessionmaker, owner, person=who)
        streamed = await me_data.export_stream(db.sessionmaker, owner, person=who)
        parsed = json.loads(b"".join([part async for part in streamed]))
        assert parsed["projects"] == document["projects"]
        assert parsed["project_files"] == document["project_files"]
        return document, owner

    document, owner = run(settings, export)
    schema = json.loads(EXPORT_SCHEMA_FILE.read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(document)
    [exported] = document["projects"]
    assert (exported["id"], exported["conversations"]) == (project, [chat])
    [file] = document["project_files"]
    assert (file["project_id"], file["text"]) == (project, "Skonto nur bei Zahlung in 14 Tagen.")

    async def erase(db: Database) -> person.Erased:
        async with db.sessionmaker() as session, session.begin():
            return await person.erase_person(session, owner)

    assert run(settings, erase).counts["projects"] == 1
    assert (rows(settings, Project), rows(settings, ProjectFile)) == (0, 0)


def test_the_journal_names_a_project_and_a_file_of_one(
    files_client: FilesClient, settings: Settings
) -> None:
    client = files_client(extract_url="")
    project = create(client)
    file_id = add_file(client, project)

    async def owner(db: Database) -> str:
        async with db.sessionmaker() as session:
            return str(await session.scalar(select(Project.owner)))

    sub = run(settings, owner)

    async def apply(db: Database, ref: str) -> person.Erased:
        async with db.sessionmaker() as session, session.begin():
            return await person.apply_ref(session, "erase", ref, sub)

    file_ref = person.object_ref("project_file", file_id)
    assert run(settings, lambda db: apply(db, file_ref)).counts["projects"] == 1
    assert rows(settings, ProjectFile) == 0
    project_ref = person.object_ref("project", project)
    assert run(settings, lambda db: apply(db, project_ref)).counts["projects"] == 1
    # A second replay of the same line finds nothing.
    assert run(settings, lambda db: apply(db, project_ref)).counts.get("projects", 0) == 0
    assert rows(settings, Project) == 0


def test_a_halted_platform_refuses_a_change(
    files_client: FilesClient, settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "state"
    folder.mkdir()
    halt = {"active": False, "by": "host:ops", "reason": "test", "since": 1790000000}
    (folder / "halt.json").write_text(json.dumps(halt), encoding="utf-8")
    monkeypatch.setenv("PAPAIA_HALT_DIR", str(folder))
    client = files_client(extract_url="")
    project = create(client)
    chat = conversation(client)
    (folder / "halt.json").write_text(json.dumps({**halt, "active": True}), encoding="utf-8")

    for answer in (
        client.post("/api/v1/projects", json={"name": "Neu"}),
        client.put(f"/api/v1/projects/{project}", json={"name": "Neu"}),
        client.delete(f"/api/v1/projects/{project}"),
        client.put(f"/api/v1/projects/{project}/chats/{chat}"),
    ):
        assert answer.status_code == 503, answer.text
        assert answer.json()["code"] == "PK-HALT-001"
    assert rows(settings, Project) == 1
