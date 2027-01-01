"""The automatic choice of tool servers: which of them a question needs (concept W2 §10.10).

In a conversation with the choice on, each question gets the servers it needs beside those the
conversation has switched on. The choice is made by the conversation's own model in a request of
its own, from

- the person's own questions: the current one and up to two before it, so that "and last month?"
  keeps its server. Nothing else of the conversation: no answer, no file, no mail, no tool
  result, so no foreign text can change the choice;
- of every candidate its approved title, description and tool names.

The request carries the data class of the answer and goes to the answer's model. The reply only
selects among candidates, which are servers the person could switch on themselves. Whatever
fails, the answer goes on without a choice.

With the knowledge map bound (`knowledge_map.py`), the candidates are only those the map returns
for the person and the class, and the model reads the map's text of each instead of its title,
description and tool names.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from work_bff.auth.sessions import Principal
from work_bff.db import McpServer
from work_bff.engine.classes import takes
from work_bff.engine.llm import LLMClient, LLMError
from work_bff.mcp import builtin, knowledge_map, sandbox, websearch
from work_bff.mcp.knowledge_map import MapGate
from work_bff.mcp.service import McpService
from work_bff.trace_content import (
    INSTRUCTIONS,
    Mark,
    ModelCall,
    Origin,
    Part,
    Transcript,
    combined,
    whole,
)
from work_bff.tracing import OK, Ending, TurnTrace, failed, interrupted

logger = logging.getLogger(__name__)

# Servers chosen for one question, at most.
MAX_PICKS = 3
# The answer waits for the choice at most this long.
SECONDS = 15.0
# How often the choice looks whether the person is still waiting.
_POLL = 0.25
# Questions before the current one that go with it.
EARLIER = 2
_QUESTION_CHARS = 4000
_EARLIER_CHARS = 500
_DESCRIPTION_CHARS = 500
_TOOL_NAMES = 40
_LIST = re.compile(r"\[[^\[\]]*\]")

_RULES = {
    "de": (
        "Wählen Sie aus, welche Werkzeug-Server zur Beantwortung der letzten Frage einer Person "
        "gebraucht werden. Ein Server wird nur gebraucht, wenn die Antwort seine Daten oder "
        "Funktionen verlangt. Bei allgemeinen Fragen, Texten, Übersetzungen und Grüßen wird "
        "keiner gebraucht. Beantworten Sie die Frage nicht. Antworten Sie nur mit einer "
        "JSON-Liste der Kennungen, höchstens {count}, die passendste zuerst; [] wenn keiner "
        'gebraucht wird. Beispiel: ["kennung"]'
    ),
    "en": (
        "Choose which tool servers are needed to answer a person's last question. A server is "
        "needed only if the answer requires its data or functions. General questions, writing, "
        "translating and greetings need none. Do not answer the question. Reply with nothing "
        "but a JSON list of the ids, at most {count}, the best match first; [] if none is "
        'needed. Example: ["id"]'
    ),
}
_LABELS = {
    "de": ("Server", "Werkzeuge", "Frühere Fragen der Person", "Letzte Frage der Person"),
    "en": ("Servers", "Tools", "Earlier questions of the person", "Last question of the person"),
}


@dataclass(frozen=True, slots=True)
class Candidate:
    server_id: str
    # How the model names it.
    key: str
    title: str
    description: str
    tools: tuple[str, ...]
    # The knowledge map's text for the server (binding on): the model reads it instead of the
    # title, description and tool names.
    text: str | None = None
    # The id the map's texts name the server by (`[server: ...]`); a reply may use it as well.
    alias: str = ""


def _line(c: Candidate, tools: str, text_chars: int) -> str:
    if c.text is not None:
        return f"- {c.key}: {' '.join(c.text.split())[:text_chars]}"
    return (
        f"- {c.key}: {c.title}. {c.description[:_DESCRIPTION_CHARS]} "
        f"({tools}: {', '.join(c.tools[:_TOOL_NAMES])})"
    )


def request(
    candidates: Sequence[Candidate],
    questions: Sequence[str],
    locale: str,
    *,
    text_chars: int = _DESCRIPTION_CHARS,
) -> list[dict[str, str]]:
    """The chat messages of the choice. `questions` are the person's own, the current one last.
    `text_chars` cuts the knowledge map's text of a candidate; the description of a candidate
    without one is cut at 500 characters as ever."""
    lang = "en" if locale.startswith("en") else "de"
    servers, tools, earlier, last = _LABELS[lang]
    lines = [_line(c, tools, text_chars) for c in candidates]
    system = "\n".join([_RULES[lang].format(count=MAX_PICKS), "", f"{servers}:", *lines])
    before = [q[:_EARLIER_CHARS] for q in questions[:-1][-EARLIER:]]
    parts = [f"{earlier}:", *(f"- {q}" for q in before), ""] if before else []
    parts += [f"{last}:", *(q[:_QUESTION_CHARS] for q in questions[-1:])]
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": "\n".join(parts)},
    ]


def read(reply: str, candidates: Sequence[Candidate]) -> list[str] | None:
    """The server ids the reply names, in its order; None when it holds no list. Names that are
    no candidate are ignored. The last list counts: a model may reason before it."""
    ids = {c.key.casefold(): c.server_id for c in candidates}
    for c in candidates:
        if c.alias:
            ids.setdefault(c.alias.casefold(), c.server_id)
    for text in reversed(_LIST.findall(reply)):
        try:
            value = json.loads(text)
        except ValueError:
            continue
        if isinstance(value, list) and all(isinstance(v, str) for v in value):
            found = (ids.get(v.strip().casefold()) for v in value)
            return list(dict.fromkeys(i for i in found if i is not None))
    return None


def _question_mark(
    content: str, questions: Sequence[str], data_class: str, trace: TurnTrace, *, asked_now: bool
) -> Mark:
    """The last question ends the message; earlier ones before it are not told apart by when they
    were asked, and count as from before the release."""
    last = Origin(data_class, trace.debug_id if asked_now else "")
    size = len(content) - sum(len(q[:_QUESTION_CHARS]) for q in questions[-1:])
    before = Origin(data_class) if len(questions) > 1 else last
    return (Part(size, before), Part(None, last))


async def ask(
    llm: LLMClient,
    *,
    model: str,
    candidates: Sequence[Candidate],
    questions: Sequence[str],
    locale: str,
    user: str,
    data_class: str,
    usage: dict[str, int],
    trace: TurnTrace,
    text_chars: int = _DESCRIPTION_CHARS,
    asked_now: bool = False,
) -> list[str] | None:
    """The choice of the model; None when it cannot be read. The tokens the model reports are
    put into `usage`. `asked_now`: the last question was not asked before."""
    reply: list[str] = []
    call = trace.chat(model)
    messages = request(candidates, questions, locale, text_chars=text_chars)
    marks = [
        whole(combined([INSTRUCTIONS, data_class]), trace.debug_id),
        _question_mark(messages[1]["content"], questions, data_class, trace, asked_now=asked_now),
    ]
    got = Transcript(messages, marks, trace.debug_id, credentials=trace.credentials)
    if trace.debug_id:
        await got.look()
    call.says(ModelCall(got, got.seen(), text=reply))
    try:
        async for chunk in llm.stream_chat(
            model=model,
            messages=messages,
            user=user,
            data_class=data_class,
        ):
            reply.append(chunk.content)
            call.tokens(chunk.prompt_tokens, chunk.completion_tokens)
            if chunk.prompt_tokens is not None:
                usage["prompt_tokens"] = chunk.prompt_tokens
            if chunk.completion_tokens is not None:
                usage["completion_tokens"] = chunk.completion_tokens
    except LLMError as exc:
        call.end(failed(exc.code))
        raise
    call.end(OK)
    found = read("".join(reply), candidates)
    if found is None:
        logger.warning("tool choice: the reply of the model names no list")
    return found


async def choose(
    mcp: McpService,
    llm: LLMClient,
    principal: Principal,
    *,
    selection: Mapping[str, list[str] | None],
    own_selection: bool,
    questions: Sequence[str],
    asked: set[str],
    model: str,
    data_class: str,
    locale: str,
    user: str,
    usage: dict[str, int],
    gate: MapGate | None = None,
    trace: TurnTrace | None = None,
    asked_now: bool = False,
) -> list[dict[str, Any]]:
    """The servers chosen for the next answer, as `messages.tool_picks` keeps them: `server_id`,
    `title`, `sign_in` (the person has to sign in first) and `ask` (and is asked to now: not yet
    in this conversation, `asked`). Empty when none is needed or the choice failed.

    With the knowledge map bound (`gate`), only candidates the map returns are offered to the
    model, which reads the map's texts; entries with a `reason` come after the picks and say why
    a server was not offered (they are no picks). A map that cannot be used leaves one such entry
    and no pick.

    `selection` is what the conversation has switched on; the picks come on top of it and are
    chosen to fit within the tool limit together with what the person wants on. With
    `own_selection` the person has made that selection: a pick takes only the room it leaves,
    and a web search it lacks stays off. `usage` gets the tokens of the model request, `trace`
    the request itself. `asked_now`: the last question is new, not answered again."""
    trace = trace or TurnTrace()
    try:
        async with asyncio.timeout(SECONDS):
            return await _choose(
                mcp,
                llm,
                principal,
                selection=selection,
                own_selection=own_selection,
                questions=questions,
                asked=asked,
                model=model,
                data_class=data_class,
                locale=locale,
                user=user,
                usage=usage,
                gate=gate,
                trace=trace,
                asked_now=asked_now,
            )
    except asyncio.CancelledError as exc:
        # The person has gone.
        trace.end_open(interrupted(exc))
        raise
    except Exception as exc:
        late = isinstance(exc, TimeoutError)
        trace.end_open(Ending("stopped", "TimeoutError") if late else interrupted(exc))
        # The choice is a help: without it the answer comes with what is switched on.
        logger.warning("tool choice failed: %s %s", type(exc).__name__, exc)
        return []


async def unless_gone(
    gone: Callable[[], Awaitable[bool]], choosing: Awaitable[list[dict[str, Any]]]
) -> list[dict[str, Any]]:
    """`choosing`, given up when the client has gone: a person who stops before the answer has
    started does not wait for the choice before the next message is taken."""
    task = asyncio.ensure_future(choosing)
    try:
        while not (await asyncio.wait({task}, timeout=_POLL))[0]:
            if await gone():
                return []
        return task.result()
    finally:
        task.cancel()


def kept_on(server: McpServer, own: Mapping[str, bool]) -> bool:
    """A server that stays on whatever is chosen: the calculation tools, and one the person
    set to on. It comes first under the tool limit."""
    return builtin.is_builtin(server.id) or own.get(server.id) is True


async def _choose(
    mcp: McpService,
    llm: LLMClient,
    principal: Principal,
    *,
    selection: Mapping[str, list[str] | None],
    own_selection: bool,
    questions: Sequence[str],
    asked: set[str],
    model: str,
    data_class: str,
    locale: str,
    user: str,
    usage: dict[str, int],
    trace: TurnTrace,
    gate: MapGate | None = None,
    asked_now: bool = False,
) -> list[dict[str, Any]]:
    settings = mcp.settings
    own = await mcp.defaults(principal)
    servers = await mcp.choosable(principal)

    def count(server: McpServer, names: list[str]) -> int:
        chosen = selection.get(server.id)
        return len(names) if chosen is None else len(set(chosen) & set(names))

    on = [(s, n) for s, n in servers if s.id in selection and takes(s.max_class, data_class)]
    # With more switched on than the model gets, a server already on can be chosen as well:
    # it then comes before the ones that are cut.
    crowded = sum(count(s, n) for s, n in on) > settings.mcp_max_tools
    # Room left beside what stays on: what is kept on in any case, and the person's own
    # selection, which no pick pushes out of the request.
    held = own_selection and not crowded
    room = settings.mcp_max_tools - sum(count(s, n) for s, n in on if held or kept_on(s, own))
    by_id: dict[str, tuple[McpServer, list[str]]] = {}
    candidates: list[Candidate] = []
    for server, names in servers:
        usable = (
            server.auto_pick
            and names
            and not kept_on(server, own)
            and own.get(server.id) is not False
            and takes(server.max_class, data_class)
            and not websearch.off_in_new(
                server, settings.web_search_server, settings.web_search_default
            )
            # The choice never switches the web search on: what is searched for leaves the
            # installation, so only the administrator's default or the person does that.
            and not (
                server.id not in selection
                and websearch.is_search(server, settings.web_search_server)
            )
            # The person switched code execution off for this conversation: it stays off.
            and not (
                server.id not in selection
                and own_selection
                and sandbox.is_sandbox(server, settings.sandbox_server)
            )
            and (server.id not in selection or crowded)
            and len(names) <= room
        )
        if not usable:
            continue
        by_id[server.id] = (server, names)
        candidates.append(
            Candidate(server.id, server.slug, server.title, server.description, tuple(names))
        )
    notes: list[dict[str, Any]] = []
    text_chars = _DESCRIPTION_CHARS
    if gate is not None and candidates:
        binding = await gate.binding()
        if binding.answer is None:
            return [binding.failure()]
        allowed: list[Candidate] = []
        for c in candidates:
            server, names = by_id[c.server_id]
            reason = binding.reason(server) or binding.lacks(server, names)
            if reason is None:
                alias = knowledge_map.catalogue_id(server)
                allowed.append(replace(c, text=binding.text(server), alias=alias))
            elif reason != knowledge_map.NOT_IN_MAP:
                # The map names the reason; a server it merely did not return is no news.
                notes.append(knowledge_map.note(c.server_id, c.title, reason))
        candidates = allowed
        text_chars = settings.knowledge_map_text_chars
    if not candidates:
        return notes
    named = await ask(
        llm,
        model=model,
        candidates=candidates,
        questions=questions,
        locale=locale,
        user=user,
        data_class=data_class,
        usage=usage,
        trace=trace,
        text_chars=text_chars,
        asked_now=asked_now,
    )
    chosen = [by_id[server_id] for server_id in (named or [])[:MAX_PICKS]]
    states = await asyncio.gather(*(mcp.person_server(principal, s) for s, _ in chosen))
    picks: list[dict[str, Any]] = []
    for (server, names), state in zip(chosen, states, strict=True):
        sign_in = state.state == "sign_in" and server.mode == "oauth"
        if state.state != "connected" and not sign_in:
            continue
        size = len(names) if sign_in else len(state.tools)
        if not size or size > room:
            continue
        room -= size
        picks.append(
            {
                "server_id": server.id,
                "title": server.title,
                "sign_in": sign_in,
                "ask": sign_in and server.id not in asked,
            }
        )
    return picks + notes
