from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest

from work_bff.db import Conversation, ConversationClass, Database, Message, MessageTool
from work_bff.engine import history
from work_bff.engine.llm import Chunk, LLMClient
from work_bff.engine.tools import ToolOutcome, ToolRef
from work_bff.engine.turns import (
    TurnLocks,
    derive_title,
    prepare_turn,
    recover_interrupted,
    stream_turn,
)
from work_bff.mcp.model import McpAuthRequired, McpError
from work_bff.mcp.service import SignInRequired
from work_bff.mcp.toolbox import McpToolBox


class SlowLLM:
    """Yields one chunk, then waits until it is cancelled."""

    async def stream_chat(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        user: str,
        data_class: str,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = None,
    ) -> AsyncIterator[Chunk]:
        yield Chunk(content="Teil")
        await asyncio.sleep(3600)
        yield Chunk(content="nie")  # pragma: no cover


@pytest.fixture
async def db(tmp_path: Path) -> AsyncIterator[Database]:
    database = Database(f"sqlite+aiosqlite:///{tmp_path / 'turns.db'}")
    await database.migrate()
    yield database
    await database.dispose()


def _system(*, results: bool, unsent: bool, files: bool) -> str:
    return "Sie sind papaia."


async def _conversation(db: Database) -> str:
    async with db.sessionmaker() as session, session.begin():
        conversation = Conversation(owner="me")
        session.add(conversation)
    return conversation.id


async def test_stopped_answer_keeps_the_partial_text(db: Database) -> None:
    cid = await _conversation(db)
    locks = TurnLocks(max_age=60)
    assert locks.try_acquire(cid)
    turn = await prepare_turn(
        db.sessionmaker,
        conversation_id=cid,
        owner="me",
        model="m",
        content="Frage",
        system=_system,
        char_budget=1000,
        result_budget=1000,
        send_results=True,
        data_class="internal",
    )
    events = stream_turn(
        turn,
        sessionmaker=db.sessionmaker,
        llm=SlowLLM(),  # type: ignore[arg-type]
        pseudonym="work-x",
        locks=locks,
    )
    seen = [await anext(events) for _ in range(3)]  # started, title, first delta
    assert b"text.delta" in seen[2]
    await events.aclose()  # the person pressed "stop": the connection closes

    async with db.sessionmaker() as session:
        answer = await session.get(Message, turn.assistant_id)
    assert answer is not None
    assert (answer.status, answer.content) == ("stopped", "Teil")
    assert locks.try_acquire(cid)


async def test_interrupted_answers_are_marked_on_start(db: Database) -> None:
    cid = await _conversation(db)
    async with db.sessionmaker() as session, session.begin():
        session.add(Message(conversation_id=cid, position=0, role="assistant", status="streaming"))
    assert await recover_interrupted(db.sessionmaker) == 1
    assert await recover_interrupted(db.sessionmaker) == 0


async def test_prepare_turn_refuses_foreign_conversation(db: Database) -> None:
    cid = await _conversation(db)
    with pytest.raises(Exception, match="not_found"):
        await prepare_turn(
            db.sessionmaker,
            conversation_id=cid,
            owner="someone-else",
            model="m",
            content="x",
            system=_system,
            char_budget=1000,
            result_budget=1000,
            send_results=True,
            data_class="internal",
        )


def _context(messages: list[Message], char_budget: int) -> list[dict[str, Any]]:
    built = history.build(messages, {}, char_budget=char_budget, result_budget=0, send_results=True)
    return built.messages


def test_context_keeps_the_newest_messages_within_budget() -> None:
    messages = [
        Message(role="user", content="a" * 50, status="complete"),
        Message(role="assistant", content="b" * 50, status="complete"),
        Message(role="user", content="c" * 50, status="complete"),
        Message(role="assistant", content="", status="failed"),
        Message(role="user", content="d" * 10, status="complete"),
    ]
    context = _context(messages, char_budget=70)
    assert [m["content"][0] for m in context] == ["c", "d"]


def test_context_always_has_the_last_message() -> None:
    messages = [Message(role="user", content="x" * 500, status="complete")]
    assert len(_context(messages, char_budget=10)) == 1


def test_context_starts_with_the_person() -> None:
    messages = [
        Message(role="user", content="a" * 40, status="complete"),
        Message(role="assistant", content="b" * 10, status="complete"),
        Message(role="user", content="c" * 10, status="complete"),
    ]
    assert [m["role"] for m in _context(messages, char_budget=30)] == ["user"]


def test_derive_title() -> None:
    assert derive_title("  Kurze   Frage\n") == "Kurze Frage"
    long = "Wie hat sich der Umsatz je Region im dritten Quartal gegenüber dem zweiten entwickelt?"
    title = derive_title(long)
    assert title.endswith("…") and len(title) <= 61


async def test_model_list_falls_back_to_v1_models() -> None:
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/model/info":
            return httpx.Response(403)
        return httpx.Response(200, json={"data": [{"id": "a"}, {"id": "b"}, {"id": "a"}]})

    llm = LLMClient(
        base_url="http://x",
        api_key="k",
        timeout=5,
        allowlist=[],
        default_model="b",
        cache_seconds=60,
        transport=httpx.MockTransport(handler),
    )
    assert await llm.models() == ["a", "b"]
    assert await llm.default_model() == "b"
    await llm.aclose()


JIRA = ToolRef("jira__search", "s1", "Jira", "search", "Suche", "read", True, "internal")


class ToolLLM:
    """Asks for one tool call, then answers."""

    def __init__(self) -> None:
        self.calls = 0

    async def stream_chat(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        user: str,
        data_class: str,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = None,
    ) -> AsyncIterator[Chunk]:
        self.calls += 1
        if self.calls == 1:
            yield Chunk(tool_calls=({"index": 0, "id": "c1", "name": JIRA.model_name},))
        else:
            yield Chunk(content="Bitte zuerst verbinden.")


class SignInToolBox:
    specs: ClassVar[list[dict[str, Any]]] = [
        {"type": "function", "function": {"name": JIRA.model_name, "parameters": {}}}
    ]

    def lookup(self, model_name: str) -> ToolRef | None:
        return JIRA if model_name == JIRA.model_name else None

    async def run(
        self, ref: ToolRef, arguments: dict[str, Any], *, may_repeat: bool
    ) -> ToolOutcome:
        return ToolOutcome("Sign in first.", ref.max_class, "WORK-MCP-001", sign_in=True)


async def test_tool_events_carry_the_envelope_code(db: Database) -> None:
    cid = await _conversation(db)
    locks = TurnLocks(max_age=60)
    assert locks.try_acquire(cid)
    turn = await prepare_turn(
        db.sessionmaker,
        conversation_id=cid,
        owner="me",
        model="m",
        content="Was steht in Jira?",
        system=_system,
        char_budget=1000,
        result_budget=1000,
        send_results=True,
        data_class="internal",
    )
    turn.toolbox = SignInToolBox()
    events: list[tuple[str, dict[str, Any]]] = []
    async for raw in stream_turn(
        turn,
        sessionmaker=db.sessionmaker,
        llm=ToolLLM(),  # type: ignore[arg-type]
        pseudonym="work-x",
        locks=locks,
    ):
        head, data = raw.decode().strip().split("\n", 1)
        events.append((head.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    finished = next(data for name, data in events if name == "tool.finished")
    assert (finished["error"], finished["error_class"]) == (
        "WORK-MCP-001",
        "forbidden_or_not_found",
    )
    # The event that opens the connection card keeps its name and carries the same code.
    connection = {
        "server_id": "s1",
        "server": "Jira",
        "code": "WORK-MCP-001",
        "class": "forbidden_or_not_found",
    }
    assert ("connection.required", connection) in events
    assert events[-1][0] == "turn.finished"


class FailingService:
    def __init__(self, error: Exception) -> None:
        self.error = error

    async def server(self, server_id: str) -> Any:
        # A server added by hand: no catalogue entry that could block it.
        return SimpleNamespace(
            id=server_id,
            state="approved",
            slug="jira",
            mode="oauth",
            internal=False,
            source_key=None,
            config={},
        )

    async def call(self, *args: Any, **kwargs: Any) -> Any:
        raise self.error


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (SignInRequired("token_rejected"), "WORK-MCP-001"),
        (McpError("rpc_error", "search: unknown field q"), "WORK-MCP-004"),
        (McpError("result_too_large", "more than 1 bytes"), "WORK-MCP-004"),
        (McpError("timeout", "search", 504), "WORK-MCP-101"),
        (McpAuthRequired(), "WORK-MCP-102"),
        (McpError("protocol_unsupported", "2024-01-01"), "WORK-MCP-103"),
    ],
)
async def test_tool_outcomes_carry_envelope_codes(error: Exception, code: str) -> None:
    box = McpToolBox(FailingService(error), None, [], result_chars=1000)  # type: ignore[arg-type]
    outcome = await box.run(JIRA, {}, may_repeat=True)
    assert outcome.error == code
    assert outcome.sign_in is isinstance(error, SignInRequired)
    # The text is the workplace's own note, not what the tool returned: it raises no class.
    assert outcome.tool_text is False


# --- the data class of the model calls (x-papaia-data-class) ---------------------------------


class ClassLLM:
    """Asks for one tool call in the first call of a step, answers otherwise; records the class
    each call names."""

    def __init__(self, answer: str = "Fertig.") -> None:
        self.classes: list[str] = []
        self.answer = answer
        self.ask_tool = True

    async def stream_chat(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        user: str,
        data_class: str,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = None,
    ) -> AsyncIterator[Chunk]:
        self.classes.append(data_class)
        if tools and self.ask_tool:
            self.ask_tool = False
            yield Chunk(tool_calls=({"index": 0, "id": "c1", "name": JIRA.model_name},))
        else:
            yield Chunk(content=self.answer)


class ResultToolBox:
    """Answers every call with `outcome`."""

    specs: ClassVar[list[dict[str, Any]]] = SignInToolBox.specs

    def __init__(self, outcome: ToolOutcome) -> None:
        self.outcome = outcome

    def lookup(self, model_name: str) -> ToolRef | None:
        return JIRA if model_name == JIRA.model_name else None

    async def run(
        self, ref: ToolRef, arguments: dict[str, Any], *, may_repeat: bool
    ) -> ToolOutcome:
        return self.outcome


async def _step(
    db: Database,
    cid: str,
    llm: ClassLLM,
    *,
    data_class: str = "internal",
    content: str | None = "Frage",
    toolbox: Any = None,
) -> list[tuple[str, dict[str, Any]]]:
    locks = TurnLocks(max_age=60)
    assert locks.try_acquire(cid)
    turn = await prepare_turn(
        db.sessionmaker,
        conversation_id=cid,
        owner="me",
        model="m",
        content=content,
        system=_system,
        char_budget=1000,
        result_budget=1000,
        send_results=True,
        data_class=data_class,
    )
    turn.toolbox = toolbox
    events: list[tuple[str, dict[str, Any]]] = []
    async for raw in stream_turn(
        turn,
        sessionmaker=db.sessionmaker,
        llm=llm,  # type: ignore[arg-type]
        pseudonym="work-x",
        locks=locks,
    ):
        head, data = raw.decode().strip().split("\n", 1)
        events.append((head.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return events


async def _kept(db: Database, cid: str) -> str | None:
    async with db.sessionmaker() as session:
        row = await session.get(ConversationClass, cid)
    return row.data_class if row is not None else None


async def test_a_tool_result_raises_the_class_of_the_calls_after_it(db: Database) -> None:
    cid = await _conversation(db)
    llm = ClassLLM()
    box = ResultToolBox(ToolOutcome("Vertrag 4711", "special"))
    events = await _step(db, cid, llm, toolbox=box)
    # The first call carries the person's input, the one after the tool also its result.
    assert llm.classes == ["internal", "special"]
    assert dict(events)["turn.started"]["data_class"] == "internal"
    assert dict(events)["turn.finished"]["data_class"] == "special"
    assert await _kept(db, cid) == "special"


async def test_the_class_of_a_conversation_does_not_drop(db: Database) -> None:
    cid = await _conversation(db)
    llm = ClassLLM(answer="Klasse dieser Antwort: public")
    await _step(db, cid, llm, toolbox=ResultToolBox(ToolOutcome("Vertrag 4711", "special")))
    # A regenerated answer: the answer that used the tool goes, the class stays.
    await _step(db, cid, llm, data_class="public", content=None)
    # The next step with a lower input class; the class never comes from the model's answer.
    await _step(db, cid, llm, data_class="public")
    assert llm.classes == ["internal", "special", "special", "special"]
    assert await _kept(db, cid) == "special"


async def test_a_higher_input_class_raises_the_conversation(db: Database) -> None:
    cid = await _conversation(db)
    llm = ClassLLM()
    await _step(db, cid, llm, data_class="personal")
    await _step(db, cid, llm, data_class="confidential")
    await _step(db, cid, llm, data_class="internal")
    assert llm.classes == ["personal", "confidential", "confidential"]


async def test_a_note_of_the_workplace_raises_no_class(db: Database) -> None:
    cid = await _conversation(db)
    llm = ClassLLM()
    # Sign-in needed: the text for the model is the workplace's own, not the tool's.
    note = ToolOutcome("Sign in first.", "special", "WORK-MCP-001", sign_in=True, tool_text=False)
    await _step(db, cid, llm, toolbox=ResultToolBox(note))
    assert llm.classes == ["internal", "internal"]
    assert await _kept(db, cid) == "internal"


async def test_conversations_from_before_the_kept_class_count_their_tool_results(
    db: Database,
) -> None:
    cid = await _conversation(db)
    async with db.sessionmaker() as session, session.begin():
        answer = Message(conversation_id=cid, position=0, role="assistant", content="Alt")
        session.add(answer)
        await session.flush()
        session.add_all(
            [
                MessageTool(
                    message_id=answer.id, position=0, tool="t", data_class="employee", status="done"
                ),
                MessageTool(
                    message_id=answer.id,
                    position=1,
                    tool="t",
                    data_class="special",
                    status="failed",
                    error="WORK-MCP-001",
                ),
            ]
        )
    llm = ClassLLM()
    await _step(db, cid, llm)
    # The finished call counts; the refused one returned nothing of the tool.
    assert llm.classes == ["employee"]
