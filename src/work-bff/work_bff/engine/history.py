"""What a step sends of the earlier ones: the texts of the messages and, for the answers among
them, the tool calls with their results.

A stored result is foreign content and goes to the model as in the step that made the call: in a
`tool` message between the markers of `engine.tools.frame`. Messages and results have budgets of
their own. The messages, with the arguments of their calls, are picked newest first. Of the
results of the picked answers the newest are sent while they fit; the first that does not fit is
left out, and so is every older one. A single result above the whole budget is left out on its
own and takes no room. A call whose result is left out stays, with a note in place of the result:
for a reading call that the model can call the tool again, for a writing call, which ran, that it
must not repeat it.

Some model services refuse a question right after a tool result, so an answer that ended after its
calls, without a text, gets a note in place of the text.

A message of the person goes with its files (`engine/attachments.py`), which have a budget of their
own. The files of the conversation's project share it: they come after those of the newest
message that carries files and before those of older ones.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from work_bff.db import Message, MessageTool
from work_bff.engine import attachments
from work_bff.engine.classes import HIGHEST
from work_bff.engine.tools import ToolRef, frame
from work_bff.trace_content import UNKNOWN, Mark, Origin, Part, combined, whole

LEFT_OUT = (
    "The result of this call was left out of the context. If you need it, call the tool again, "
    "where it is offered."
)
# A writing call with a result was run: its note must not ask for a second run.
LEFT_OUT_WRITE = (
    "This writing action was run{failed}; its result was left out of the context. Do not run it "
    "again unless the person asks for it."
)
NO_TEXT = "(This answer ended after the tool calls, without a text.)"
# The answers whose text, and whose tool results, later steps get.
_ANSWERED = ("complete", "stopped")


@dataclass(frozen=True, slots=True)
class History:
    messages: list[dict[str, Any]]
    # The messages hold earlier tool calls, with their results or the note that one is left out.
    results: bool
    # There are earlier results the model does not get, as it takes no tools.
    unsent: bool
    # The conversation holds sent files: the request takes their data class.
    files: bool
    # The files the model does not get as they are.
    file_notes: list[dict[str, Any]]
    # The project's files between their marks, for the system message; "" without files.
    project_block: str = ""
    # Where the texts of `messages` came from, for the traces of debug.
    marks: list[Mark] = field(default_factory=list)
    # The message of the conversation each of `messages` stands for.
    ids: list[str] = field(default_factory=list)


async def stored_calls(
    db: AsyncSession, messages: list[Message], *, budget: int
) -> dict[str, list[MessageTool]]:
    """The calls of these messages that have a result, by message, in the order they ran. Only
    the results `budget` has room for are read; `result` of every other call is None."""
    order = {
        m.id: n for n, m in enumerate(messages) if m.role == "assistant" and m.status in _ANSWERED
    }
    rows = await db.execute(
        select(MessageTool, func.length(MessageTool.result)).where(
            MessageTool.message_id.in_(order),
            MessageTool.result.is_not(None),
            MessageTool.call_name.is_not(None),
        )
    )
    found = sorted(rows.all(), key=lambda row: (order[row[0].message_id], row[0].position))
    read = _within([(call.id, size) for call, size in found], budget)
    wanted = select(MessageTool.id, MessageTool.result).where(MessageTool.id.in_(read))
    results = {call_id: text for call_id, text in await db.execute(wanted)}
    calls: dict[str, list[MessageTool]] = {}
    for call, _ in found:
        # As loaded, not as changed: nothing is written back.
        set_committed_value(call, "result", results.get(call.id))
        calls.setdefault(call.message_id, []).append(call)
    return calls


def build(
    messages: list[Message],
    calls: dict[str, list[MessageTool]],
    *,
    char_budget: int,
    result_budget: int,
    send_results: bool,
    files: dict[str, list[attachments.Attached]] | None = None,
    terms: attachments.Terms = attachments.NO_FILES,
    project_files: list[attachments.Attached] | None = None,
    floor: str = HIGHEST,
) -> History:
    """The newest messages that fit `char_budget`, the last one always, each answer with its
    calls. With `send_results` False (a model without tools) the calls are left out. `files`
    holds the files of the messages, `project_files` those of the project, held to `terms`.
    `floor` is the class of the conversation: of a message of the person that has none stored."""
    files = files or {}
    picked: list[tuple[str, str, list[MessageTool], str]] = []
    used = 0
    unsent = False
    for message in reversed(messages):
        answered = message.status in _ANSWERED
        text = message.content if message.role == "user" or answered else ""
        own = calls.get(message.id, []) if message.role == "assistant" and answered else []
        if own and not send_results:
            own, unsent = [], True
        # A step that was paused or stopped may hold results without a text of its own.
        if not text and not own:
            continue
        used += len(text) + sum(len(_arguments(call)) for call in own)
        if picked and used > char_budget:
            break
        picked.append((message.role, text, own, message.id))
    picked.reverse()
    # Some models refuse a conversation that starts with the assistant.
    while picked and picked[0][0] != "user":
        picked.pop(0)

    carried = [files[m] for role, _, _, m in reversed(picked) if role == "user" and m in files]
    project = project_files or []
    if project:
        carried.insert(min(1, len(carried)), project)
    parts = attachments.plan(carried, terms)
    notes = [
        found
        for group in [project, *files.values()]
        for file in group
        if (found := attachments.note(file, parts.get(file.id, attachments.Part()), terms))
    ]

    replayed = [call for _, _, own, _ in picked for call in own]
    # One that was not read has no room (`stored_calls`).
    sizes = [(call.id, len(call.result)) for call in replayed if call.result is not None]
    sent = _within(sizes, result_budget)
    # Nine letters and digits: some model services take no other ids for calls.
    ids = {call.id: f"prev{n:05d}" for n, call in enumerate(replayed, 1)}
    context: list[dict[str, Any]] = []
    marks: list[Mark] = []
    sources: list[str] = []
    by_id = {message.id: message for message in messages}
    for role, text, own, message_id in picked:
        origin = _origin(by_id[message_id], floor)
        if role == "user" and context and context[-1]["role"] == "tool":
            context.append({"role": "assistant", "content": NO_TEXT})
            marks.append(whole(*origin))
        if own:
            marks.append(whole(*origin))
            # A result may repeat its arguments, which the model wrote.
            marks += [
                whole(combined([origin.data_class, call.data_class]), origin.release)
                for call in own
            ]
            context.append(
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": ids[call.id],
                            "type": "function",
                            "function": {"name": call.call_name, "arguments": _arguments(call)},
                        }
                        for call in own
                    ],
                }
            )
            context += [
                {
                    "role": "tool",
                    "tool_call_id": ids[call.id],
                    "content": _framed(call) if call.id in sent else _left_out(call),
                }
                for call in own
            ]
        if role == "user" and message_id in files:
            content = attachments.message_content(text, files[message_id], parts, terms)
            context.append({"role": role, "content": content})
            marks.append(_with_files(content, text, by_id[message_id], origin, terms))
        elif text:
            context.append({"role": role, "content": text})
            marks.append(whole(*origin))
        sources += [message_id] * (len(context) - len(sources))
    results = any(own for _, _, own, _ in picked)
    block = attachments.block(project, parts, terms) if project else ""
    return History(context, results, unsent, bool(files), notes, block, marks, sources)


def _origin(message: Message, floor: str) -> Origin:
    """An answer without a stored class was written before there was one, or with something whose
    class nobody knows."""
    data_class = message.data_class or (floor if message.role == "user" else None)
    return Origin(data_class, message.trace_debug_id or "")


def _with_files(
    content: str | list[dict[str, Any]],
    text: str,
    message: Message,
    origin: Origin,
    terms: attachments.Terms,
) -> Mark:
    """The files stand before the text. Those of an edited message may have come before the release
    it was edited under."""
    if not isinstance(content, str):
        content = "".join(part["text"] for part in content if part["type"] == "text")
    level = UNKNOWN if origin.data_class == UNKNOWN else terms.data_class
    files = Origin(level, "" if message.edited_at is not None else origin.release)
    return (Part(len(content) - len(text), files), Part(None, origin))


def named_in(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Definitions that only name the tools `messages` call, for a request that may call none:
    some model services refuse earlier calls without the tools they name."""
    names = dict.fromkeys(
        call["function"]["name"] for m in messages for call in m.get("tool_calls") or []
    )
    return [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": "Not offered now.",
                "parameters": {"type": "object", "properties": {}},
            },
        }
        for name in names
    ]


def _within(sizes: list[tuple[str, int]], budget: int) -> set[str]:
    """The ids of the calls whose results are sent; `sizes` of the results, oldest first."""
    sent: set[str] = set()
    left = budget
    for call_id, size in reversed(sizes):
        if size > budget:
            continue
        if size > left:
            break
        left -= size
        sent.add(call_id)
    return sent


def _left_out(call: MessageTool) -> str:
    if call.access != "write":
        return LEFT_OUT
    return LEFT_OUT_WRITE.format(failed=" and the tool reported an error" if call.error else "")


def _arguments(call: MessageTool) -> str:
    return json.dumps(call.arguments or {}, ensure_ascii=False)


def _framed(call: MessageTool) -> str:
    ref = ToolRef(
        model_name=call.call_name or "",
        server_id=call.server_id or "",
        server_title=call.server_title,
        tool=call.tool,
        tool_title=call.tool_title,
        access=call.access,
        external=call.external,
        max_class=call.data_class,
    )
    return frame(ref, call.result or "", call.data_class)
