"""The hard limits of an answer: tool calls, also within one round of parallel calls, and the
optional token budget; and the tokens counted over all model calls."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

import pytest

from work_bff.db import Conversation, Database, Message
from work_bff.engine.llm import Chunk
from work_bff.engine.tools import ToolOutcome, ToolRef
from work_bff.engine.turns import TurnLocks, prepare_turn, stream_turn

READ = ToolRef("files__read", "s1", "Files", "read", "Read", "read", False, "internal")
WRITE = ToolRef("files__write", "s1", "Files", "write", "Write", "write", False, "internal")
REFS = {ref.model_name: ref for ref in (READ, WRITE)}


def asks(count: int, *, first: int = 0, ref: ToolRef = READ, tokens: int = 0) -> list[Chunk]:
    """An answer of the model that asks for `count` tools at once."""
    calls = tuple(
        {"index": n, "id": f"c{first + n}", "name": ref.model_name, "arguments": "{}"}
        for n in range(count)
    )
    return [Chunk(tool_calls=calls), Chunk(prompt_tokens=tokens, completion_tokens=1)]


class ScriptedLLM:
    def __init__(self, answers: Sequence[list[Chunk]]) -> None:
        self.answers = list(answers)
        self.requests: list[dict[str, Any]] = []

    async def stream_chat(self, *, messages: Any, **request: Any) -> AsyncIterator[Chunk]:
        self.requests.append({**request, "messages": list(messages)})
        for chunk in self.answers.pop(0):
            yield chunk


class CountingToolBox:
    def __init__(self) -> None:
        self.runs: list[str] = []

    @property
    def specs(self) -> list[dict[str, Any]]:
        return [{"type": "function", "function": {"name": name}} for name in REFS]

    def lookup(self, model_name: str) -> ToolRef | None:
        return REFS.get(model_name)

    async def run(
        self, ref: ToolRef, arguments: dict[str, Any], *, may_repeat: bool
    ) -> ToolOutcome:
        self.runs.append(ref.tool)
        return ToolOutcome("found", "internal")


@pytest.fixture
async def db(tmp_path: Path) -> AsyncIterator[Database]:
    database = Database(f"sqlite+aiosqlite:///{tmp_path / 'limits.db'}")
    await database.migrate()
    yield database
    await database.dispose()


async def step(
    db: Database, llm: ScriptedLLM, box: CountingToolBox, **limits: int
) -> list[tuple[str, dict[str, Any]]]:
    async with db.sessionmaker() as session, session.begin():
        conversation = Conversation(owner="me")
        session.add(conversation)
        await session.flush()
        cid = conversation.id
    locks = TurnLocks(max_age=60)
    assert locks.try_acquire(cid)
    turn = await prepare_turn(
        db.sessionmaker,
        conversation_id=cid,
        owner="me",
        model="m",
        content="Was steht in den Dateien?",
        system=lambda **_: "Sie sind papaia.",
        char_budget=1000,
        result_budget=1000,
        send_results=True,
        data_class="internal",
    )
    turn.toolbox = box
    for name, value in limits.items():
        setattr(turn, name, value)
    events = []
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


def results(request: dict[str, Any]) -> dict[str, str]:
    """The tool messages of a request by call id; every call has exactly one."""
    asked = [c["id"] for m in request["messages"] for c in m.get("tool_calls") or []]
    answered = [m["tool_call_id"] for m in request["messages"] if m["role"] == "tool"]
    assert sorted(asked) == sorted(answered)
    return {m["tool_call_id"]: m["content"] for m in request["messages"] if m["role"] == "tool"}


async def test_a_round_of_parallel_calls_stops_at_the_limit(db: Database) -> None:
    llm = ScriptedLLM([asks(12), [Chunk(content="Mit dem Vorhandenen.")]])
    box = CountingToolBox()

    events = await step(db, llm, box, max_calls=8)

    assert len(box.runs) == 8
    assert [name for name, _ in events].count("tool.started") == 8
    notes = results(llm.requests[1])
    assert [i for i, text in notes.items() if "Not run: the limit of tool calls" in text] == [
        "c8",
        "c9",
        "c10",
        "c11",
    ]
    # The next call names the tools and may use none.
    assert llm.requests[1]["tool_choice"] == "none"
    assert events[-1][0] == "turn.finished"
    assert events[-1][1]["message"]["content"] == "Mit dem Vorhandenen."


async def test_later_rounds_get_only_what_is_left(db: Database) -> None:
    llm = ScriptedLLM([asks(5), asks(5, first=5), [Chunk(content="Fertig.")]])
    box = CountingToolBox()

    await step(db, llm, box, max_calls=8)

    assert len(box.runs) == 8
    assert [r["tool_choice"] for r in llm.requests] == [None, None, "none"]
    assert sum("Not run" in text for text in results(llm.requests[2]).values()) == 2


async def test_a_write_beyond_the_limit_asks_for_no_confirmation(db: Database) -> None:
    calls = [*asks(1), *asks(1, first=1, ref=WRITE)]
    calls[2] = Chunk(tool_calls=({"index": 1, "id": "c1", "name": WRITE.model_name},))
    llm = ScriptedLLM([calls, [Chunk(content="Fertig.")]])
    box = CountingToolBox()

    events = await step(db, llm, box, max_calls=1)

    assert box.runs == ["read"]
    assert "confirm.requested" not in dict(events)
    assert "Not run" in results(llm.requests[1])["c1"]


async def test_the_tokens_of_all_model_calls_are_summed(db: Database) -> None:
    final = [
        Chunk(content="Fertig."),
        # A service may repeat its running count within one call: the last one counts.
        Chunk(prompt_tokens=300, completion_tokens=2),
        Chunk(prompt_tokens=300, completion_tokens=20),
    ]
    llm = ScriptedLLM([asks(1, tokens=100), asks(1, first=1, tokens=200), final])

    events = await step(db, llm, CountingToolBox())

    assert events[-1][1]["usage"] == {"prompt_tokens": 600, "completion_tokens": 22}
    async with db.sessionmaker() as session:
        message = await session.get(Message, events[-1][1]["message"]["id"])
        assert message is not None
        assert (message.prompt_tokens, message.completion_tokens) == (600, 22)


async def test_after_the_token_budget_no_further_tool_runs(db: Database) -> None:
    final = [Chunk(content="Soweit bekannt."), Chunk(prompt_tokens=50, completion_tokens=5)]
    llm = ScriptedLLM([asks(2, tokens=400), asks(2, first=2, tokens=600), final])
    box = CountingToolBox()

    events = await step(db, llm, box, token_budget=1000)

    assert len(box.runs) == 2
    notes = results(llm.requests[2])
    assert "the token budget" in notes["c2"] and "the token budget" in notes["c3"]
    assert llm.requests[2]["tool_choice"] == "none"
    assert events[-1][1]["message"]["content"] == "Soweit bekannt."


async def test_without_a_token_budget_tokens_stop_nothing(db: Database) -> None:
    llm = ScriptedLLM([asks(1, tokens=10**9), [Chunk(content="Fertig.")]])
    box = CountingToolBox()

    await step(db, llm, box)

    assert len(box.runs) == 1
