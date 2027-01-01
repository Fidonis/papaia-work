"""One conversation step: store the message, assemble the context, stream the answer.

Events follow §6.4 of the concept: turn.started, reasoning.delta, text.delta, text.done,
conversation.updated, turn.finished and turn.failed; with tools (concept W2 §13.3) also
tool.started, tool.finished, confirm.requested, confirm.resolved and connection.required.
The answer is stored when the step ends, also when the person stops it (status "stopped") or
the model fails (status "failed").

A step also starts from a message the person edited (`Edit`): the message keeps its place with
the new text, everything after it is removed, and the conversation keeps its class. A write
waiting for a decision expires with it; a write that ran stays done at its server.

A failure carries the code and class of the kit's error envelope (turn.failed, tool.finished,
connection.required) and the request's correlation id (turn.failed, tool.finished); the model
service's own error text goes to the log only. Every model call of a step, the first and each
one after a tool, is checked against the platform halt first (`check_model`); a refusal ends
the step with turn.failed and `PK-HALT-001`.

Every model call names the data class of what it carries (`engine/classes.py`): the step starts
with the class the caller computed and the class the conversation already holds, and a tool
result raises it for the calls after it. The class is kept with the conversation and never
drops; turn.started, turn.finished and turn.failed carry it as `data_class`. Each model call
gets the tools of the servers that take its class; a server below it drops out of the calls
after the result that raised the class, and a call to it is not run. A write is proposed only
to a server that still takes the class after the step's reads, and a confirmed one runs only if
the server, as declared then, takes the conversation's class.

The text of a tool result is kept with its tool line, and later steps send it again with the call
(`engine/history.py`). A writing call waits for the person's confirmation in every step, also one
that follows on from an earlier result.

A step is bounded: it runs at most `max_calls` tool calls, also when one answer of the model asks
for more at once, and with a `token_budget` it starts no tool call after its model calls used that
many tokens. A call that was not run is answered with a note, and the model then writes its answer
without tools.

A message of the person may carry files (`engine/attachments.py`): the step attaches the uploaded
ones to it, and the context holds their text, or a picture, as foreign content. The data class of
files then counts for the step and for the conversation.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import anyio
from papaia_kit.halt import HALTED_CODE, PlatformHalted
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import undefer

from work_bff import projects, trace_content
from work_bff.correlation import current_correlation_id
from work_bff.db import (
    Conversation,
    ConversationPreset,
    ConversationTrace,
    McpServer,
    Message,
    MessageFile,
    MessageTool,
    MessageToolFile,
    PendingAction,
    utcnow,
)
from work_bff.engine import attachments, history
from work_bff.engine.classes import HIGHEST, highest, keep_class, stored_class, takes
from work_bff.engine.llm import LLMClient, LLMError
from work_bff.engine.memory import marked
from work_bff.engine.prompts import (
    held_context,
    held_project,
    hold_context,
    hold_project,
    project_section,
)
from work_bff.engine.tools import CALL_KEY, ToolBox, ToolOutcome, ToolRef, frame
from work_bff.errors import Path, Source, class_of, shown_code, translate
from work_bff.files.extract import FileRefused
from work_bff.mcp import directory
from work_bff.trace_content import (
    PERSONAL,
    UNKNOWN,
    Mark,
    ModelCall,
    Origin,
    Part,
    Transcript,
    combined,
    whole,
)
from work_bff.tracing import (
    OK,
    STOPPED,
    Ending,
    Tracer,
    TurnTrace,
    failed,
    interrupted,
    refused,
    tool_code,
)

logger = logging.getLogger(__name__)

TITLE_MAX = 60


class TurnError(Exception):
    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


class TurnLocks:
    """One running step per conversation in this process.

    A running step renews its lock with every chunk of the model and every finished tool call.
    A lock not renewed for `max_age` is treated as left behind by a step that never ended.
    """

    def __init__(self, max_age: float) -> None:
        self._busy: dict[str, float] = {}
        self._max_age = max_age

    def try_acquire(self, conversation_id: str) -> bool:
        now = time.monotonic()
        since = self._busy.get(conversation_id)
        if since is not None and now - since < self._max_age:
            return False
        self._busy[conversation_id] = now
        return True

    def renew(self, conversation_id: str) -> None:
        """The step holding the lock is still at work: its age counts from now."""
        if conversation_id in self._busy:
            self._busy[conversation_id] = time.monotonic()

    def release(self, conversation_id: str) -> None:
        self._busy.pop(conversation_id, None)


@dataclass(frozen=True, slots=True)
class Edit:
    """A message of the person to change and send again.

    `last_message_id` is the newest message the person saw: with any other one the conversation
    changed since, and nothing is removed unseen. `at` is the moment of the change, stored as
    the message's `edited_at`.
    """

    message_id: str
    last_message_id: str
    at: datetime


@dataclass(slots=True)
class Resume:
    """A write that waited for the person's decision, carried into the next step."""

    message_tool_id: str
    call_id: str
    ref: ToolRef
    arguments: dict[str, Any]
    confirmed: bool
    # Set: why the knowledge map does not allow the write any more (it is then not run).
    refused: str | None = None


@dataclass(slots=True)
class PreparedTurn:
    conversation_id: str
    assistant_id: str
    model: str
    context: list[dict[str, Any]]
    user_message: dict[str, Any] | None
    new_title: str | None
    owner: str = ""
    # The tools of the servers switched on in the conversation; None without MCP.
    toolbox: ToolBox | None = None
    max_calls: int = 8
    # Tokens of all model calls of the step after which no tool runs any more; 0: no limit.
    token_budget: int = 0
    resume: Resume | None = None
    # The data class of the step's first model call; tool results raise it for the next ones.
    data_class: str = HIGHEST
    # The person holds the memory of the platform out of the conversation.
    without_memory: bool = False
    # The files the model does not get as they are, kept with the answer.
    file_notes: list[dict[str, Any]] = field(default_factory=list)
    # The tool servers chosen for the question (`mcp/choice.py`), kept with the answer.
    tool_picks: list[dict[str, Any]] = field(default_factory=list)
    # Tokens used before the answer's first model call: by the choice of tool servers.
    usage: dict[str, int] = field(default_factory=dict)
    # The part of the system message that is a preset of the person's own, "" without one.
    own_section: str = ""
    # The same for the project of the conversation, and the state of the project it was made of.
    project_section: str = ""
    project_stamp: str = ""
    # The name of the model persons read, stored with the answer; "" is `model` itself.
    shown_model: str = ""
    started_at: float = field(default_factory=time.monotonic)
    # The trace of the answer for the telemetry add-on; does nothing while that is off.
    trace: TurnTrace = field(default_factory=TurnTrace)
    # Where the texts of `context` came from, in the same order (`work_bff.trace_content`). Without
    # it nobody knows: the answer then has no known class, and a trace shows none of it.
    marks: list[Mark] = field(default_factory=list)
    # The message of the conversation each of `context` stands for, empty for the instructions.
    sources: list[str] = field(default_factory=list)
    # The answer keeps its class: where there is a receiver of traces.
    keeps_class: bool = False


def sse(event: str, data: dict[str, Any]) -> bytes:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return f"event: {event}\ndata: {payload}\n\n".encode()


def message_error(message: Message) -> tuple[str | None, str | None]:
    """Envelope code and class of a failed answer; every stored failure is a model call's."""
    code = shown_code(Source.LLM, message.error)
    return code, class_of(code) if code else None


def message_dict(message: Message, files: Sequence[MessageFile] = ()) -> dict[str, Any]:
    code, error_class = message_error(message)
    return {
        "files": [attachments.file_dict(f) for f in files],
        "file_notes": message.file_notes or [],
        "tool_picks": message.tool_picks or [],
        "id": message.id,
        "role": message.role,
        "content": message.content,
        "reasoning": message.reasoning,
        "status": message.status,
        "error": code,
        "error_class": error_class,
        "model": message.model,
        "created_at": message.created_at.isoformat(),
    }


def tool_dict(
    row: MessageTool,
    action_id: str | None = None,
    sources: list[dict[str, Any]] | None = None,
    calculation: dict[str, Any] | None = None,
    sandbox: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A tool line as the browser shows it (event payload and stored message alike). `sources`
    is a list for a web or knowledge search, also an empty one, and None for every other call;
    `calculation` the answer of a calculation tool; `sandbox` the output, files and differences
    of a call in the sandbox. The result of any other tool stays here."""
    status, error = row.status, row.error
    if error == "stopped":
        # Lines stopped before the status "stopped" existed kept it as their error.
        status, error = "stopped", None
    code = shown_code(Source.MCP, error, Path.TOOL)
    return {
        "id": row.id,
        "server_id": row.server_id,
        "server": row.server_title,
        "tool": row.tool,
        "title": row.tool_title or row.tool,
        "access": row.access,
        "external": row.external,
        "data_class": row.data_class,
        "status": status,
        "error": code,
        "error_class": class_of(code) if code else None,
        "arguments": row.arguments,
        "action_id": action_id,
        "sources": sources,
        "calculation": calculation,
        "sandbox": sandbox,
    }


def connection_required(ref: ToolRef, outcome: ToolOutcome) -> bytes:
    """The event that opens the connection card, with the code of the refused call."""
    code = outcome.error or "WORK-MCP-001"
    return sse(
        "connection.required",
        {
            "server_id": ref.server_id,
            "server": ref.server_title,
            "code": code,
            "class": class_of(code),
        },
    )


def tool_finished(row_id: str, outcome: ToolOutcome) -> bytes:
    """The event of a finished tool call; a failure carries the request's correlation id, a web
    or knowledge search its sources, a calculation its answer."""
    failed = outcome.error is not None
    return sse(
        "tool.finished",
        {
            **outcome.shown,
            "id": row_id,
            "status": "failed" if failed else "done",
            "error": outcome.error,
            "error_class": class_of(outcome.error) if outcome.error else None,
            "correlation_id": current_correlation_id() if failed else None,
            "data_class": outcome.data_class,
        },
    )


def derive_title(text: str) -> str:
    flat = re.sub(r"\s+", " ", text).strip()
    if len(flat) <= TITLE_MAX:
        return flat
    cut = flat[:TITLE_MAX].rsplit(" ", 1)[0] or flat[:TITLE_MAX]
    return cut.rstrip(" ,.;:") + "…"


def _edit_target(messages: list[Message], edit: Edit) -> Message:
    """The message `edit` changes: one of the person's, in a conversation as they saw it."""
    target = next((m for m in messages if m.id == edit.message_id and m.role == "user"), None)
    if target is None:
        raise TurnError("not_found", 404)
    if messages[-1].id != edit.last_message_id:
        raise TurnError("conversation_changed", 409)
    return target


async def check_edit(
    sessionmaker: async_sessionmaker[AsyncSession], conversation_id: str, edit: Edit
) -> None:
    """Refuses an edit before anything of it is written down (the erasure journal)."""
    async with sessionmaker() as db:
        _edit_target(await _messages(db, conversation_id), edit)


async def _messages(db: AsyncSession, conversation_id: str) -> list[Message]:
    query = select(Message).where(Message.conversation_id == conversation_id)
    return list(await db.scalars(query.order_by(Message.position)))


async def own_questions(
    sessionmaker: async_sessionmaker[AsyncSession],
    conversation_id: str,
    content: str | None,
    edit: Edit | None = None,
) -> tuple[list[str], set[str]]:
    """What the choice of tool servers reads of a conversation before the next step: the
    person's own messages, the current one last (`content`; None to regenerate), and the ids of
    the servers whose sign-in an answer has asked for. No other content."""
    async with sessionmaker() as db:
        messages = await _messages(db, conversation_id)
    asked = {p["server_id"] for m in messages for p in m.tool_picks or [] if p.get("sign_in")}
    if edit is not None:
        messages = messages[: messages.index(_edit_target(messages, edit))]
    questions = [m.content for m in messages if m.role == "user"]
    if content is not None:
        questions.append(content)
    return questions, asked


async def _delete_traces(db: AsyncSession, removed: Sequence[Message]) -> None:
    """The traces of answers that go are deleted at the receiver too (`work_bff.trace_deletions`),
    with the text they answered. Answers before them never saw it, and keep their traces. So does
    an answer without debug: its trace holds measurements alone, and its rating still tells why it
    was replaced. It goes with the conversation."""
    trace_ids = {message.trace_id for message in removed if message.trace_id}
    if trace_ids:
        await db.execute(
            update(ConversationTrace)
            .where(
                ConversationTrace.trace_id.in_(trace_ids),
                ConversationTrace.measures_only.is_(False),
            )
            .values(conversation_id=None)
        )


async def _attach(
    db: AsyncSession, conversation_id: str, message_id: str, file_ids: Sequence[str]
) -> list[MessageFile]:
    """The uploaded files of the conversation that the new message carries, in their order."""
    if not file_ids:
        return []
    rows = await db.scalars(
        select(MessageFile).where(
            MessageFile.id.in_(file_ids),
            MessageFile.conversation_id == conversation_id,
            MessageFile.message_id.is_(None),
        )
    )
    found = {row.id: row for row in rows}
    if len(found) != len(set(file_ids)) or len(set(file_ids)) != len(file_ids):
        raise FileRefused("file_missing")
    for position, file_id in enumerate(file_ids):
        found[file_id].message_id = message_id
        found[file_id].position = position
    await db.flush()
    return [found[file_id] for file_id in file_ids]


async def prepare_turn(
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    conversation_id: str,
    owner: str,
    model: str,
    content: str | None,
    system: Callable[..., str],
    char_budget: int,
    result_budget: int,
    send_results: bool,
    data_class: str,
    file_terms: attachments.Terms = attachments.NO_FILES,
    files: Sequence[str] = (),
    edit: Edit | None = None,
    record_edit: Callable[[AsyncSession, int], Awaitable[None]] | None = None,
    tool_picks: Sequence[dict[str, Any]] = (),
    own_section: str = "",
    shown_model: str = "",
    locale: str = "de",
    trace: TurnTrace | None = None,
    text_class: str | None = None,
) -> PreparedTurn:
    """Store the person's message (or drop the answer to regenerate) and build the context.

    With `edit`, `content` replaces the text of that message and every later message is removed;
    `record_edit` gets the number removed and writes in the same transaction.

    `files` names uploaded files the new message carries; `file_terms` holds what files are held
    to. `tool_picks` are the tool servers chosen for the question, kept with the answer.

    The conversation keeps `model`, which requests name. The answer keeps `shown_model`, the name
    of the model behind it, so it stays right when the alias leads to another model later.

    `system` writes the instructions, given what the context holds of earlier tool calls
    (`results`, `unsent`) and of files (`files`; `engine/history.py`), and, for a conversation
    of a project, the project's part in `locale` (`project`, `project_files`). `data_class` is
    the class of what this step adds (the person's input, a mailbox); the step carries at least
    the class the conversation already holds, and the conversation keeps it. `text_class` is that
    of what the person types, kept with the message, as the answer then keeps its own; None without
    a receiver of traces. The answer keeps the ids of `trace`, whose
    spans the caller releases once this has returned."""
    trace = trace or TurnTrace()
    async with sessionmaker() as db, db.begin():
        # A deletion takes no turn lock. On PostgreSQL one of the two waits for this row: a
        # deletion cannot take messages away once the edit is in the erasure journal, and a
        # message sent while its conversation is deleted (also by its age) finds none.
        conversation = await db.scalar(
            select(Conversation)
            .where(Conversation.id == conversation_id, Conversation.owner == owner)
            .with_for_update()
        )
        if conversation is None:
            raise TurnError("not_found", 404)
        # Before a removed answer goes: its tool results were in the context once.
        turn_class = await keep_class(
            db, conversation_id, highest([data_class, await stored_class(db, conversation_id)])
        )
        messages = await _messages(db, conversation_id)

        # A write still waiting for a decision expires when the person goes on without one.
        waiting = list(
            await db.scalars(
                select(PendingAction).where(PendingAction.conversation_id == conversation_id)
            )
        )
        for action in waiting:
            row = await db.get(MessageTool, action.message_tool_id)
            if row is not None:
                row.status = "expired"
                paused = await db.get(Message, row.message_id)
                if paused is not None and paused.trace_id:
                    server = await db.get(McpServer, action.server_id)
                    declared = directory.is_declared(server, action.tool)
                    arguments = _without_key(action.arguments or {})
                    trace.expired(paused, action.tool if declared else "", arguments)
            await db.delete(action)

        user_message: Message | None = None
        if edit is not None and content is not None:
            user_message = _edit_target(messages, edit)
            # The expired writes are stored before the rows they belong to go.
            await db.flush()
            gone = []
            while messages[-1] is not user_message:
                # The database removes what hangs on a message (tool lines, waiting writes).
                gone.append(messages.pop())
                await db.delete(gone[-1])
            await _delete_traces(db, gone)
            # A title taken from the old text goes with it; one the person chose stays.
            first = next(m for m in messages if m.role == "user")
            if first is user_message and conversation.title == derive_title(first.content):
                conversation.title = ""
            user_message.content = content
            user_message.edited_at = edit.at
            user_message.data_class = text_class
            user_message.trace_debug_id = trace.debug_id or None
            if record_edit is not None:
                await record_edit(db, len(gone))
        elif content is not None:
            user_message = Message(
                conversation_id=conversation_id,
                position=(messages[-1].position + 1) if messages else 0,
                role="user",
                content=content,
                status="complete",
                data_class=text_class,
                trace_debug_id=trace.debug_id or None,
            )
            db.add(user_message)
            messages.append(user_message)
            await db.flush()
            await _attach(db, conversation_id, user_message.id, files)
        else:
            gone = []
            while messages and messages[-1].role == "assistant":
                gone.append(messages.pop())
                await db.delete(gone[-1])
            await _delete_traces(db, gone)
            if not messages:
                raise TurnError("nothing_to_regenerate", 409)

        new_title = None
        if not conversation.title:
            first_user = next((m for m in messages if m.role == "user"), None)
            if first_user is not None:
                new_title = derive_title(first_user.content)
                conversation.title = new_title

        assistant = Message(
            conversation_id=conversation_id,
            position=messages[-1].position + 1,
            role="assistant",
            content="",
            status="streaming",
            model=(shown_model or model)[:200],
            tool_picks=list(tool_picks) or None,
        )
        trace.keep(assistant)
        db.add(assistant)
        if assistant.trace_id is not None:
            db.add(
                ConversationTrace(
                    trace_id=assistant.trace_id,
                    conversation_id=conversation_id,
                    measures_only=assistant.trace_debug_id is None,
                )
            )
        conversation.model = model
        conversation.updated_at = utcnow()
        await db.flush()

        ids = [m.id for m in messages]
        project = await projects.context(db, conversation_id, owner, chars=file_terms.char_budget)
        earlier = history.build(
            messages,
            await history.stored_calls(db, messages, budget=result_budget if send_results else 0),
            char_budget=char_budget,
            result_budget=result_budget,
            send_results=send_results,
            files=await attachments.sent_files(db, ids, chars=file_terms.char_budget),
            terms=file_terms,
            project_files=project.files if project else None,
            floor=turn_class,
        )
        if earlier.files or (project and project.files):
            turn_class = await keep_class(
                db, conversation_id, highest([turn_class, file_terms.data_class])
            )
        assistant.file_notes = earlier.file_notes or None
        carried: list[MessageFile] = []
        if user_message is not None:
            carried = list(
                await db.scalars(
                    select(MessageFile)
                    .where(MessageFile.message_id == user_message.id)
                    .order_by(MessageFile.position)
                )
            )
        section = ""
        if project:
            section = project_section(
                project.name, project.instructions, earlier.project_block, locale
            )
        instructions = system(
            results=earlier.results,
            unsent=earlier.unsent,
            files=earlier.files,
            **(
                {"project": section, "project_files": bool(earlier.project_block)}
                if section
                else {}
            ),
        )
        context = [{"role": "system", "content": instructions}, *earlier.messages]
        # For the traces alone: the class of each part of the instructions. Instructions that do
        # not say it may hold anything of the step.
        parts = getattr(instructions, "parts", None) or (
            (len(instructions), combined([PERSONAL, turn_class])),
        )
        instructed = tuple(Part(n, Origin(level, trace.debug_id)) for n, level in parts)
        return PreparedTurn(
            conversation_id=conversation_id,
            assistant_id=assistant.id,
            model=model,
            context=context,
            user_message=message_dict(user_message, carried) if user_message else None,
            new_title=new_title,
            owner=owner,
            without_memory=conversation.without_memory,
            data_class=turn_class,
            file_notes=earlier.file_notes,
            tool_picks=list(tool_picks),
            own_section=own_section,
            shown_model=shown_model,
            project_section=section,
            project_stamp=project.stamp if project and section else "",
            trace=trace,
            marks=[instructed, *earlier.marks],
            sources=["", *earlier.ids],
            keeps_class=text_class is not None,
        )


async def prepare_resume(
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    conversation_id: str,
    owner: str,
    action_id: str,
    confirmed: bool,
    data_class: str,
    own_presets: bool,
    takes_over: Callable[[str], tuple[str, str] | None] | None = None,
    tracer: Tracer | None = None,
    keeps_class: bool = False,
) -> PreparedTurn:
    """The step after the person's decision on a write: a new answer that runs (or skips) the
    write and lets the model go on from where it stopped. The stored context holds the results
    of the paused step, whose classes the conversation already keeps. The instructions of a
    preset of the person's own go on only while it exists and `own_presets` are switched on.
    `takes_over` names another model, and its shown name, where the paused step's is gone. The
    trace of the paused answer goes on: with the decision it is one answer (`work_bff.tracing`)."""
    async with sessionmaker() as db, db.begin():
        action = await db.scalar(
            select(PendingAction).where(
                PendingAction.id == action_id,
                PendingAction.conversation_id == conversation_id,
                PendingAction.owner == owner,
            )
        )
        if action is None:
            raise TurnError("action_not_found", 404)
        row = await db.get(MessageTool, action.message_tool_id)
        conversation = await db.get(Conversation, conversation_id, with_for_update=True)
        if row is None or conversation is None:
            raise TurnError("action_not_found", 404)
        last = await db.scalar(
            select(Message.position)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.position.desc())
            .limit(1)
        )
        assistant = Message(
            conversation_id=conversation_id,
            position=(last or 0) + 1,
            role="assistant",
            content="",
            status="streaming",
            model=action.model,
        )
        # The step goes on with what the paused one had of the files.
        paused = await db.get(Message, row.message_id)
        if paused is not None and paused.model:
            assistant.model = paused.model
        assistant.file_notes = paused.file_notes if paused is not None else None
        # And with the servers chosen for its question: the choice is not made again.
        assistant.tool_picks = paused.tool_picks if paused is not None else None
        trace = (tracer or Tracer()).resume(paused)
        trace.keep(assistant)
        db.add(assistant)
        conversation.updated_at = utcnow()
        # The server's class as declared now, not as when the write was proposed: it decides
        # whether the write still runs, and stands for a result that names no class.
        server = await db.get(McpServer, action.server_id)
        ref = ToolRef(
            model_name="",
            server_id=action.server_id,
            server_title=row.server_title,
            tool=action.tool,
            tool_title=row.tool_title,
            access="write",
            external=row.external,
            max_class=server.max_class if server is not None else row.data_class,
            input_class=directory.takes_up_to(server, action.tool, "write")
            if server is not None
            else "",
            declared=directory.is_declared(server, action.tool),
        )
        resume = Resume(
            message_tool_id=row.id,
            call_id=action.call_id,
            ref=ref,
            arguments=dict(action.arguments or {}),
            confirmed=confirmed,
        )
        # Deleting a preset takes the conversation's link to it along.
        applies = own_presets and await db.get(ConversationPreset, conversation_id) is not None
        context, marks, sources = trace_content.held(action.context or [])
        if marks is None:
            # The class of the paused answer covers what it saw.
            seen = paused.data_class if paused is not None else None
            marks = [whole(seen)] * len(context)
        context, own_section = held_context(context, keep=applies)
        # The project goes on only in the state the paused step had it.
        project_stamp = await projects.stamp(db, conversation_id, owner)
        context, section = held_project(context, project_stamp)
        model = action.model
        if takes_over is not None and (other := takes_over(model)) is not None:
            model, assistant.model = other
        turn_class = await keep_class(
            db, conversation_id, highest([data_class, await stored_class(db, conversation_id)])
        )
        # Taken now, so a second click cannot run the write twice.
        await db.delete(action)
        await db.flush()
        return PreparedTurn(
            conversation_id=conversation_id,
            assistant_id=assistant.id,
            model=model,
            context=context,
            user_message=None,
            new_title=None,
            owner=owner,
            without_memory=conversation.without_memory,
            resume=resume,
            data_class=turn_class,
            file_notes=assistant.file_notes or [],
            tool_picks=assistant.tool_picks or [],
            own_section=own_section,
            shown_model=assistant.model or "",
            project_section=section,
            project_stamp=project_stamp if project_stamp and section else "",
            trace=trace,
            marks=marks,
            sources=sources,
            keeps_class=keeps_class,
        )


async def stream_turn(
    turn: PreparedTurn,
    *,
    sessionmaker: async_sessionmaker[AsyncSession],
    llm: LLMClient,
    pseudonym: str,
    locks: TurnLocks,
    check_model: Callable[[], None] | None = None,
    memory: Callable[[], Awaitable[dict[str, str]]] | None = None,
) -> AsyncIterator[bytes]:
    """Streams one step. With tools, the model may call them up to `max_calls` times and within
    the `token_budget`: reading tools run at once as the person; a writing tool stops the step
    with a confirmation card (W1 §7.4), and `prepare_resume` continues it after the person's
    decision.

    `check_model` runs before every model call and raises `PlatformHalted` to refuse it.
    `memory` gives the headers for the memory of the platform (`engine/memory.py`); none are sent
    where the person switched it off for the conversation."""
    text_parts: list[str] = []
    current: list[str] = []
    reasoning: list[str] = []
    # Tokens of all model calls of the step.
    usage: dict[str, int] = dict(turn.usage)
    persisted = False
    running: set[str] = set()
    positions = iter(range(1_000))
    # The class of the next model call: never lower than an earlier call of the step.
    request_class = turn.data_class
    trace = turn.trace
    said = Transcript(
        list(turn.context),
        list(turn.marks),
        trace.debug_id,
        list(turn.sources),
        turn.assistant_id,
        trace.credentials,
    )
    # The messages to be kept as of an unknown class, see `Transcript.relying`.
    relying: set[str] = set()
    # The class of the answer as it is kept: of everything its model calls saw so far.
    answer_class = combined([turn.data_class])
    # The step waits for the person's decision; its trace goes on with that.
    paused = False

    def answer_text() -> str:
        return "\n\n".join(p for p in [*text_parts, "".join(current)] if p.strip())

    async def persist(status: str, error: str | None) -> Message | None:
        async with sessionmaker() as db, db.begin():
            message = await db.get(Message, turn.assistant_id)
            if message is None:  # conversation deleted meanwhile
                return None
            message.content = answer_text()
            message.reasoning = "".join(reasoning) or None
            message.status = status
            message.error = error
            if turn.keeps_class:
                message.data_class = answer_class
                if relying:
                    await db.execute(
                        update(Message)
                        .where(
                            Message.id.in_(relying),
                            Message.conversation_id == turn.conversation_id,
                        )
                        .values(data_class=UNKNOWN)
                    )
            message.prompt_tokens = usage.get("prompt_tokens")
            message.completion_tokens = usage.get("completion_tokens")
            for row_id in running:
                row = await db.get(MessageTool, row_id)
                if row is not None and row.status == "running":
                    row.status = "stopped"
            await db.execute(
                update(Conversation)
                .where(Conversation.id == turn.conversation_id)
                .values(updated_at=utcnow())
            )
            return message

    pictures: dict[str, str | None] = {}

    async def picture(file_id: str) -> tuple[str, bytes] | None:
        async with sessionmaker() as db:
            row = await db.scalar(
                select(MessageFile)
                .where(
                    MessageFile.id == file_id,
                    MessageFile.conversation_id == turn.conversation_id,
                )
                .options(undefer(MessageFile.data))
            )
            return (row.media_type, row.data) if row is not None else None

    async def add_tool(ref: ToolRef, status: str, arguments: dict[str, Any]) -> MessageTool:
        row = MessageTool(
            message_id=turn.assistant_id,
            position=next(positions),
            server_id=ref.server_id,
            server_title=ref.server_title,
            tool=ref.tool,
            tool_title=ref.tool_title,
            access=ref.access,
            external=ref.external,
            data_class=ref.max_class,
            status=status,
            arguments=arguments,
            call_name=ref.model_name,
        )
        async with sessionmaker() as db, db.begin():
            db.add(row)
        return row

    async def finish_tool(row_id: str, outcome: ToolOutcome, status: str | None = None) -> None:
        """Stores the tool line with the text of the tool; a result the model gets raises the
        class of the calls after it, kept with the conversation in the same transaction."""
        nonlocal request_class
        locks.renew(turn.conversation_id)
        if outcome.tool_text:
            request_class = highest([request_class, outcome.data_class])
        async with sessionmaker() as db, db.begin():
            row = await db.get(MessageTool, row_id)
            if row is not None:
                row.status = status or ("failed" if outcome.error else "done")
                row.error = outcome.error
                row.data_class = outcome.data_class
                if outcome.tool_text:
                    row.result = outcome.text
                    await keep_class(db, turn.conversation_id, request_class)
                for position, made in enumerate(outcome.files):
                    db.add(
                        MessageToolFile(
                            id=made.id,
                            message_tool_id=row_id,
                            conversation_id=turn.conversation_id,
                            position=position,
                            name=made.name,
                            media_type=made.media_type,
                            size=made.size,
                            sha256=made.sha256,
                            data_class=made.data_class,
                            data=made.data,
                        )
                    )
        running.discard(row_id)

    def begin_tool(
        name: str, arguments: dict[str, Any] | str, asked_class: str | None
    ) -> Callable[..., str | None]:
        """A tool call for the trace, whose arguments have the class of the model call that wrote
        them. Returns what ends it, given how and with which outcome, and says the class of what
        the model gets of it: at least that of the arguments, which the result may repeat."""
        call = trace.tool(name)
        content = trace_content.ToolCall(
            arguments, trace.debug_id, asked_class, credentials=trace.credentials
        )
        call.says(content)

        def end(ending: Ending, outcome: ToolOutcome | None = None) -> str | None:
            nonlocal answer_class
            result_class = asked_class
            if outcome is not None:
                if outcome.tool_text:
                    named = outcome.data_class if outcome.class_known else None
                    result_class = combined([asked_class, named])
                content.result, content.result_class = outcome.text, result_class
            answer_class = combined([answer_class, result_class])
            call.end(ending)
            return result_class

        return end

    async def run_tool(
        ref: ToolRef, arguments: dict[str, Any], call_id: str, asked_class: str | None
    ) -> AsyncIterator[bytes]:
        """Runs a reading tool and gives the model its result; yields the events."""
        row = await add_tool(ref, "running", arguments)
        running.add(row.id)
        yield sse("tool.started", tool_dict(row, sources=[] if ref.lists_sources else None))
        if turn.toolbox is None:  # only called with a toolbox
            raise RuntimeError("tool call without a toolbox")
        end = begin_tool(ref.traced, arguments, asked_class)
        outcome = await turn.toolbox.run(ref, arguments, may_repeat=True)
        result_class = end(failed(outcome.error) if outcome.error else OK, outcome)
        await finish_tool(row.id, outcome)
        yield tool_finished(row.id, outcome)
        if outcome.sign_in:
            yield connection_required(ref, outcome)
        said.add(
            {"role": "tool", "tool_call_id": call_id, "content": _content(ref, outcome)},
            result_class,
        )

    async def settle() -> None:
        """Makes the content of the spans so far. Only debug looks for credentials: a text with one
        that cannot be told from the rest leaves the answer without a known class."""
        nonlocal answer_class, relying
        if trace.debug_id:
            await said.look()
            answer_class = combined([answer_class, said.seen()])
        await trace.settle()
        if trace.debug_id:
            relying = await said.relying(answer_text())

    def named_in_trace(name: str) -> str:
        """A tool in the messages, as a trace may name it."""
        ref = turn.toolbox.lookup(name) if turn.toolbox is not None else None
        return tool_code(ref.traced if ref is not None else "")

    try:
        yield sse(
            "turn.started",
            {
                "conversation_id": turn.conversation_id,
                "assistant_message_id": turn.assistant_id,
                "user_message": turn.user_message,
                "model": turn.shown_model or turn.model,
                "data_class": request_class,
                "file_notes": turn.file_notes,
                "tool_picks": turn.tool_picks,
            },
        )
        if turn.new_title:
            yield sse(
                "conversation.updated",
                {"conversation_id": turn.conversation_id, "title": turn.new_title},
            )

        messages = said.messages
        toolbox = turn.toolbox
        specs = toolbox.specs if toolbox is not None else []
        calls_left = turn.max_calls
        used_tools = False
        # Also the calls of earlier answers in the context.
        calls_made = any(m.get("tool_calls") for m in messages)
        error: LLMError | None = None
        halted = False

        resume = turn.resume
        if resume is not None:
            used_tools = True
            # Also a confirmed write is not run on a server below the class: the server may
            # have been lowered or a class setting raised while it waited, or it waited since
            # before servers were offered by the class of the conversation.
            withheld = not takes(resume.ref.limit, request_class) or resume.refused is not None
            proposed = (resume.ref.traced, _without_key(resume.arguments), said.asked())
            if resume.confirmed and toolbox is not None and not withheld:
                yield sse("confirm.resolved", {"id": resume.message_tool_id, "status": "confirmed"})
                running.add(resume.message_tool_id)
                end_tool = begin_tool(*proposed)
                outcome = await toolbox.run(resume.ref, resume.arguments, may_repeat=False)
                result_class = end_tool(failed(outcome.error) if outcome.error else OK, outcome)
                await finish_tool(resume.message_tool_id, outcome)
                yield tool_finished(resume.message_tool_id, outcome)
                if outcome.sign_in:
                    yield connection_required(resume.ref, outcome)
                content = _content(resume.ref, outcome)
            else:
                status = "expired" if resume.confirmed and withheld else "declined"
                not_run = ToolOutcome("", resume.ref.max_class, tool_text=False)
                result_class = begin_tool(*proposed)(refused(status))
                await finish_tool(resume.message_tool_id, not_run, status=status)
                yield sse("confirm.resolved", {"id": resume.message_tool_id, "status": status})
                content = (
                    _refused_note(resume.ref, resume.refused)
                    if status == "expired" and resume.refused
                    else _withheld_note(resume.ref, request_class)
                    if status == "expired"
                    else "The person declined this action; it was not run. Do not run it again "
                    "unless the person asks for it."
                )
            said.add(
                {"role": "tool", "tool_call_id": resume.call_id, "content": content}, result_class
            )

        for step in range(turn.max_calls + 1):
            calls: dict[int, dict[str, Any]] = {}
            current = []
            used = dict(usage)
            asked = request_class
            allowed = _taking(toolbox, specs, asked)
            offer = bool(allowed)
            # Once the step holds tool calls, some model services want the tools named even
            # where none may be called any more.
            named = allowed
            if not offer:
                named = (specs or history.named_in(messages)) if calls_made else []
            if check_model is not None:
                try:
                    check_model()
                except PlatformHalted:
                    halted = True
                    break
            remember = await memory() if memory is not None and not turn.without_memory else {}
            if trace.debug_id:
                await said.look()
            # Of what the model writes now. The gateway does not tell what it adds of the memory.
            seen = None if remember else combined([asked, said.seen()])
            answer_class = combined([answer_class, seen])
            asking = trace.chat(turn.model)
            asked_model = ModelCall(said.copy(), seen, named_in_trace, current, calls)
            asking.says(asked_model)
            try:
                # Pictures are put in only here: the context of a paused step stores none.
                sent = await attachments.resolve_pictures(messages, picture, pictures)
                async for chunk in llm.stream_chat(
                    model=turn.model,
                    messages=marked(sent) if remember else sent,
                    user=pseudonym,
                    data_class=asked,
                    tools=named or None,
                    tool_choice="none" if named and (not offer or calls_left <= 0) else None,
                    **({"memory": remember} if remember else {}),
                ):
                    locks.renew(turn.conversation_id)
                    asking.tokens(chunk.prompt_tokens, chunk.completion_tokens)
                    if chunk.prompt_tokens is not None:
                        usage["prompt_tokens"] = used.get("prompt_tokens", 0) + chunk.prompt_tokens
                    if chunk.completion_tokens is not None:
                        usage["completion_tokens"] = (
                            used.get("completion_tokens", 0) + chunk.completion_tokens
                        )
                    if chunk.reasoning:
                        reasoning.append(chunk.reasoning)
                        yield sse("reasoning.delta", {"delta": chunk.reasoning})
                    if chunk.content:
                        if not current and text_parts:
                            yield sse("text.delta", {"delta": "\n\n"})
                        current.append(chunk.content)
                        yield sse("text.delta", {"delta": chunk.content})
                    for piece in chunk.tool_calls:
                        call = calls.setdefault(
                            piece["index"], {"id": None, "name": "", "arguments": ""}
                        )
                        call["id"] = call["id"] or piece.get("id")
                        call["name"] += piece.get("name") or ""
                        call["arguments"] += piece.get("arguments") or ""
            except LLMError as exc:
                asking.end(failed(exc.code))
                error = exc
                break
            if trace.debug_id:
                await asked_model.look()
            asking.end(OK)
            step_text = "".join(current)
            if step_text:
                text_parts.append(step_text)
            current = []
            if not offer or calls_left <= 0 or not calls:
                break

            spent = 0 < turn.token_budget <= sum(usage.values())
            if spent:
                calls_left = 0
            used_tools = True
            calls_made = True
            tool_calls: list[dict[str, Any]] = [
                {
                    "id": str(call["id"] or f"call_{step}_{index}"),
                    "type": "function",
                    "function": {"name": call["name"], "arguments": call["arguments"] or "{}"},
                }
                for index, call in sorted(calls.items())
            ]
            said.add(
                {"role": "assistant", "content": step_text or None, "tool_calls": tool_calls}, seen
            )
            writes: list[tuple[ToolRef, str, dict[str, Any]]] = []
            for call in tool_calls:
                call_id = str(call["id"])
                name = str(call["function"]["name"])
                ref = toolbox.lookup(name) if toolbox is not None else None
                traced = ref.traced if ref is not None else ""
                raw = str(call["function"]["arguments"])
                if calls_left <= 0:
                    limit = "token_budget" if spent else "tool_call_limit"
                    begin_tool(traced, raw, seen)(refused(limit))
                    said.add(_tool_note(call_id, _limit_note(spent=spent)), seen)
                    continue
                calls_left -= 1
                if ref is None:
                    begin_tool(traced, raw, seen)(failed("unknown_tool"))
                    said.add(_tool_note(call_id, f"There is no tool named {name!r}."), seen)
                    continue
                # Against the class of the call that asked: the arguments of the other calls
                # it made were written before any of their results.
                if not takes(ref.limit, asked):
                    begin_tool(traced, raw, seen)(refused("class_exceeded"))
                    said.add(_tool_note(call_id, _withheld_note(ref, asked)), seen)
                    continue
                try:
                    arguments = _call_arguments(raw)
                except ValueError:
                    begin_tool(traced, raw, seen)(failed("invalid_arguments"))
                    note = "The arguments are not a usable JSON object; not run."
                    said.add(_tool_note(call_id, note), seen)
                    continue
                if ref.access == "write":
                    if ref.call_key:  # not the model's to set, see below
                        arguments.pop(CALL_KEY, None)
                    writes.append((ref, call_id, arguments))
                    continue
                async for event in run_tool(ref, arguments, call_id, seen):
                    yield event

            # The write is chosen after the reads: a result may have raised the class above a
            # server, and no confirmation is asked for what would not run.
            write: tuple[ToolRef, str, dict[str, Any]] | None = None
            for ref, call_id, arguments in writes:
                if not takes(ref.limit, request_class):
                    begin_tool(ref.traced, arguments, seen)(refused("class_exceeded"))
                    said.add(_tool_note(call_id, _withheld_note(ref, request_class)), seen)
                elif write is None:
                    write = (ref, call_id, arguments)
                else:
                    begin_tool(ref.traced, arguments, seen)(refused("one_write_per_step"))
                    said.add(
                        _tool_note(
                            call_id,
                            "Only one writing action per step; it was not run. Propose "
                            "it again after the person decided on the first one.",
                        ),
                        seen,
                    )

            if write is not None:
                ref, call_id, arguments = write
                row = await add_tool(ref, "pending", arguments)
                action = PendingAction(
                    conversation_id=turn.conversation_id,
                    owner=turn.owner,
                    message_tool_id=row.id,
                    server_id=ref.server_id,
                    tool=ref.tool,
                    call_id=call_id,
                    arguments=arguments,
                    model=turn.model,
                )
                async with sessionmaker() as db, db.begin():
                    if ref.call_key:
                        key = await _call_key(db, turn.conversation_id, row)
                        action.arguments = {**arguments, CALL_KEY: key}
                    held = hold_context(messages, turn.own_section)
                    # Deleted while the model answered: its instructions are not kept.
                    if (
                        turn.own_section
                        and await db.get(ConversationPreset, turn.conversation_id) is None
                    ):
                        held = held_context(held, keep=False)[0]
                    held = hold_project(held, turn.project_section, turn.project_stamp)
                    # The same for a project changed or deleted meanwhile.
                    if turn.project_section:
                        now = await projects.stamp(db, turn.conversation_id, turn.owner)
                        if now != turn.project_stamp:
                            held = held_project(held, None)[0]
                    if trace.debug_id:
                        held = trace_content.hold(held, said.marks, said.ids)
                    action.context = held
                    db.add(action)
                paused = True
                yield sse("confirm.requested", tool_dict(row, action.id))
                break

        if error is None and not halted and not answer_text() and not used_tools:
            error = LLMError("empty_answer", "the model returned no text")

        failure: str | None = None
        if halted:
            failure = HALTED_CODE
        elif error is not None:
            failure = translate(Source.LLM, error.code).code
        await settle()
        message = await persist("failed" if failure else "complete", failure)
        persisted = True
        if halted:
            trace.end(refused(HALTED_CODE))
        elif error is not None:
            trace.end(failed(error.code))
        elif not paused:
            trace.end(OK)
        if failure is not None:
            correlation_id = current_correlation_id()
            if error is not None:
                logger.warning(
                    "model call failed: %s %s correlation_id=%s",
                    error.code,
                    error.detail[:300],
                    correlation_id,
                )
            yield sse(
                "turn.failed",
                {
                    "assistant_message_id": turn.assistant_id,
                    "code": failure,
                    "class": class_of(failure),
                    "correlation_id": correlation_id,
                    # The class of the refused call, which the message names for a refusal by
                    # class (PK-CLASS-001).
                    "data_class": request_class,
                },
            )
            return
        yield sse("text.done", {"assistant_message_id": turn.assistant_id, "text": answer_text()})
        yield sse(
            "turn.finished",
            {
                "message": message_dict(message) if message else None,
                "usage": usage,
                "paused": paused,
                "duration_ms": int((time.monotonic() - turn.started_at) * 1000),
                "data_class": request_class,
            },
        )
    except BaseException as exc:
        with anyio.CancelScope(shield=True):
            await settle()
        if not paused:
            trace.end(interrupted(exc))
        raise
    finally:
        if not persisted:
            # Stopped by the person (connection closed) or ended by an unexpected error.
            # Shielded: the surrounding task is being cancelled.
            with anyio.CancelScope(shield=True):
                try:
                    await persist("stopped", None)
                except Exception:
                    logger.exception("could not store the stopped answer")
        trace.rest()
        locks.release(turn.conversation_id)


# Levels of objects and lists the arguments of a call may nest. Writing a conversation for the
# browser fails somewhere below a hundred; documents handed to a tool stay well below this.
_ARGUMENT_LEVELS = 64


def _call_arguments(raw: str) -> dict[str, Any]:
    """The arguments of a tool call as the model wrote them. ValueError for anything but a JSON
    object, and for what `json` reads but no answer can carry: a lone surrogate (not UTF-8), NaN
    and Infinity (not JSON) and deep nesting. Kept with a tool line, they would break the event
    stream and every later reading of the conversation."""
    try:
        arguments = json.loads(raw or "{}")
    except RecursionError:
        raise ValueError("arguments are nested too deeply") from None
    if not isinstance(arguments, dict) or not _nested_within(arguments, _ARGUMENT_LEVELS):
        raise ValueError("arguments are not an object of a few levels")
    json.dumps(arguments, ensure_ascii=False, allow_nan=False).encode()
    return arguments


def _without_key(arguments: dict[str, Any]) -> dict[str, Any]:
    """The arguments as the model wrote them: the key of a write is the workplace's own, and the id
    of a row of work-db."""
    return {name: value for name, value in arguments.items() if name != CALL_KEY}


def _nested_within(value: object, levels: int) -> bool:
    if isinstance(value, dict):
        value = list(value.values())
    if not isinstance(value, list):
        return True
    return levels > 0 and all(_nested_within(item, levels - 1) for item in value)


def _taking(
    toolbox: ToolBox | None, specs: list[dict[str, Any]], data_class: str
) -> list[dict[str, Any]]:
    """The tools of `specs` that take content of `data_class`."""
    if toolbox is None:
        return []
    refs = [(spec, toolbox.lookup(spec["function"]["name"])) for spec in specs]
    return [spec for spec, ref in refs if ref is not None and takes(ref.limit, data_class)]


def _withheld_note(ref: ToolRef, data_class: str) -> str:
    # Named by the tool where the server itself still takes the conversation: its other tools
    # stay usable.
    what = ref.server_title
    if takes(ref.max_class, data_class):
        what = f"{ref.tool_title or ref.tool} of {ref.server_title}"
    return (
        f"{what} is not offered: the conversation holds content above its data class. It was "
        "not run."
    )


def _refused_note(ref: ToolRef, reason: str | None) -> str:
    return (
        f"{ref.server_title} is not offered: the knowledge map does not allow it for this "
        f"person and conversation now ({reason}). It was not run."
    )


def _limit_note(*, spent: bool) -> str:
    limit = "the token budget" if spent else "the limit of tool calls"
    return (
        f"Not run: {limit} of this answer is reached. Call no more tools; answer with what you "
        "have and say what is missing."
    )


def _content(ref: ToolRef, outcome: ToolOutcome) -> str:
    """A call's outcome as the model gets it: the text of the tool, also an error it reported,
    between the markers of foreign content; the workplace's own notes as they are."""
    if not outcome.tool_text:
        return outcome.text
    return frame(ref, outcome.text, outcome.data_class)


async def _call_key(db: AsyncSession, conversation_id: str, row: MessageTool) -> str:
    """The key of the write `row` proposes: one per action, not one per attempt.

    The same call proposed again while it has not succeeded is that action sent again, and keeps
    the key of its first attempt: the server may have run it although no answer came back (a
    timeout, a stop, a restart), and must not run it twice. A call that was never sent (declined,
    expired) opens no action; one that succeeded closes it. The attempts are the tool lines of
    the conversation: once a new answer or an edited message removed them, the key is new."""
    earlier = await db.execute(
        select(MessageTool.id, MessageTool.status, MessageTool.arguments)
        .join(Message, Message.id == MessageTool.message_id)
        .where(
            Message.conversation_id == conversation_id,
            MessageTool.server_id == row.server_id,
            MessageTool.tool == row.tool,
        )
        .order_by(Message.position, MessageTool.position)
    )
    first: str | None = None
    for attempt, status, arguments in earlier:
        if arguments != row.arguments or status in ("declined", "expired"):
            continue
        first = None if status == "done" else first or attempt
    return first or row.id


def _tool_note(call_id: str, text: str) -> dict[str, Any]:
    return {"role": "tool", "tool_call_id": call_id, "content": text}


async def recover_interrupted(
    sessionmaker: async_sessionmaker[AsyncSession], tracer: Tracer | None = None
) -> int:
    """Answers still marked as streaming belong to a process that ended; mark them stopped, and
    end their traces. When the process ended is not known: a trace ends now."""
    streaming = Message.status == "streaming"
    async with sessionmaker() as db, db.begin():
        # A write that waits keeps its trace open.
        waiting = select(MessageTool.message_id).join(
            PendingAction, PendingAction.message_tool_id == MessageTool.id
        )
        cut_off = list(
            await db.scalars(
                select(Message).where(
                    streaming, Message.trace_id.is_not(None), Message.id.not_in(waiting)
                )
            )
        )
        traces = [tracer.of(answer) for answer in cut_off] if tracer is not None else []
        result = await db.execute(update(Message).where(streaming).values(status="stopped"))
    for trace in traces:
        if trace is not None:
            trace.end(STOPPED)
            trace.release()
    return int(getattr(result, "rowcount", 0) or 0)
