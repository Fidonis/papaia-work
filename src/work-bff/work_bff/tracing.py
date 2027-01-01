"""Traces of answers for the platform's telemetry add-on (trace contract, version 1).

Off unless `WORK_TRACES_URL` names a receiver. Then each answer is one trace: the span `work.turn`
with a child `chat` for each model call and `execute_tool` for each tool call the model asked for,
also one that did not run. They hold times, outcomes, the model, the tool and tokens; no person and
no conversation, and content in debug alone. Traces are sent as OTLP over HTTP with JSON.

**An answer waits for nothing here.** A finished span goes into a bounded queue, which a task of its
own sends. A full queue drops what comes, and a batch the receiver does not take is lost.

**One trace per answer**, also over the confirmation of a write: the step after the decision goes on
with the trace of the paused one (`Tracer.resume`), and `work.turn` is sent when that ends. So the
ids and the start stand with the answer (`messages.trace_id`, `trace_span_id`, `trace_started_ns`).
Spans are held until the answer is stored (`TurnTrace.release`): every trace id that leaves the
workplace is one it can name again.

**Modes.** The administration sets one mode for the installation (`work_bff.trace_mode`): `quality`
sends the measurements above, `off` sends nothing. Each change begins a new period, and a trace
belongs to the period it was started in (`messages.trace_period`). So switching off also ends the
traces of answers that are going on or wait for a decision, and switching on again does not bring
them back.

**Debug** is a release beside the mode, with an end: of one's own conversations
(`work_bff.trace_debug`) or of all (`work_bff.trace_central`). `Tracer.releases` holds those in
effect, and an answer belongs to the one it began under (`messages.trace_debug_id`). Each span asks
again whether that still stands; after its end the rest of the answer is measured as in `quality`.
The spans name the release, and those of calls hold content (`work_bff.trace_content`), judged when
the span ends and **again right before it is sent** (`Tracer.clear`): the release stands by its real
end and by work-db, the conversation is still there, and the platform is not halted. Otherwise, and
where one of these cannot be told, every text is replaced first. What ends a release or removes a
conversation also replaces the content that waits and cuts off a request that carries such
(`Sender.recheck`).

**Names come from catalogues only.** A model is named by the alias the operator configured at the
gateway, a tool where the platform catalogue declares it. Any other tool may be named after a person
and is sent as `other`, and so are a model nobody configured and a tool name the model made up.
Which of the names are shown is decided by the receiver. An error is a code of the workplace or the
name of a class, never its text.

The memory of the platform is not reported: the model gateway adds its entries and does not tell.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import re
import secrets
import ssl
import time
from collections import deque
from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import httpx
from papaia_kit.halt import HALTED_CODE

from work_bff import trace_content
from work_bff.engine.llm import GATEWAY_CODES
from work_bff.trace_credentials import Credentials, Room

if TYPE_CHECKING:
    from work_bff.db import Message

logger = logging.getLogger(__name__)

SERVICE = "work-bff"
SCOPE = "papaia-work"
# The name the workplace signs in with at the receiver.
USER = "work"
# What the installation records: nothing, or measurements without content.
Mode = Literal["off", "quality"]
Problem = Literal["ca_file", "secret_file"]
OFF: Mode = "off"
QUALITY: Mode = "quality"
# The period while nobody has changed the mode.
FIRST_PERIOD = 1
# In place of a name that is in no catalogue.
OTHER = "other"

MAX_QUEUE = 2048
MAX_BATCH = 256
# Bytes of content that wait at most, beyond which a span goes without, and that one request holds
# at most: the receiver takes 4 MiB.
MAX_CONTENT = 32 * 1024 * 1024
MAX_BATCH_CONTENT = 3 * 1024 * 1024
# Seconds spans gather before they are sent, one request may take, and the last one may take when
# the workplace stops.
GATHER_SECONDS = 1.0
SEND_SECONDS = 10.0
CLOSE_SECONDS = 2.0
# Seconds the look into work-db before content is sent may take.
CHECK_SECONDS = 5.0

_SECRET = re.compile(r"[A-Za-z0-9_-]{32,128}")
_INTERNAL = 1
_STATUS_OK, _STATUS_ERROR = 1, 2
_MAX_COUNT = 10**9
_HOUR_NS = 3600 * 10**9
# The contract's code: a technical name, no address, account id or pseudonym.
_CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/+-]*")
_NO_CODE = re.compile(r"://|[0-9a-fA-F]{16}|[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
_ERROR_MAX, _MODEL_MAX, _TOOL_MAX = 64, 100, 128
# Refusals by the platform halt and because of the data class, by the model gateway or here.
_REFUSALS = frozenset({*GATEWAY_CODES, HALTED_CODE, "PK-CLASS-001"})


@dataclass(frozen=True, slots=True)
class Ending:
    """How a span ended: the contract's outcome and, unless it is `ok`, the exact code."""

    outcome: str
    error: str = ""


OK = Ending("ok")
STOPPED = Ending("stopped", "stopped")


def refused(code: str) -> Ending:
    """A person, a limit or the data class did not let it happen."""
    return Ending("refused", code)


def failed(code: str) -> Ending:
    """It did not succeed; refused where `code` is one of the platform's refusals."""
    return Ending("refused" if code in _REFUSALS else "failed", code)


def interrupted(exc: BaseException) -> Ending:
    """Ended by the person, or failed by an error nobody expected. The workplace stores both as
    stopped; the trace tells them apart."""
    if isinstance(exc, GeneratorExit | asyncio.CancelledError):
        return STOPPED
    return Ending("failed", type(exc).__name__)


def clock() -> int:
    """Now, in seconds: what the end of a release is measured against."""
    return int(time.time())


def moment() -> datetime:
    """Now by the same clock, for what is stored beside the end of a release."""
    return datetime.fromtimestamp(clock(), UTC)


def _shown_until(ended_ns: int) -> int:
    """`papaia.debug.expires_at` with the scope `own`: the next full hour after the end of the span,
    plus one hour. Not the end of the release, which all conversations of a person may share and
    which leads to the audit row of the switch. That stays here (`Tracer.standing`)."""
    return (-(-ended_ns // _HOUR_NS) + 1) * 3600


async def repeat(once: Callable[[], Awaitable[bool]], seconds: float, what: str) -> None:
    """Runs `once` every so many seconds until it says there is nothing more to do. An outage is
    logged when it begins and when it is over, not each time."""
    down = False
    while True:
        await asyncio.sleep(seconds)
        try:
            more = await once()
        except Exception as exc:
            if not down:
                logger.warning("%s: the check fails and is repeated: %s", what, type(exc).__name__)
            down = True
            continue
        if down:
            logger.info("%s: the check works again", what)
        down = False
        if not more:
            return


@dataclass(frozen=True, slots=True)
class Release:
    """A debug release in effect: until when it stands and up to which class content may show. Its
    end is set once, when it begins; only with the scope `central` the spans name it."""

    id: str
    scope: Literal["own", "central"]
    expires_at: int
    max_class: Literal["internal", "personal"]
    # `own` only, of one conversation: what the person passes on to have the trace found.
    number: str = ""
    # A further condition, asked for each span: what ends the release, empty while nothing does.
    # `against_now` is the same without anything read before, asked before content is sent.
    against: Callable[[], str] = str
    against_now: Callable[[], str] = str

    def fields(self, ended_ns: int) -> dict[str, str | int]:
        """What a span that ended at `ended_ns` says of it."""
        own = self.scope == "own"
        number = {"papaia.debug.number": self.number} if self.number else {}
        return {
            "papaia.debug.scope": self.scope,
            "papaia.debug.expires_at": _shown_until(ended_ns) if own else self.expires_at,
            "papaia.debug.max_class": self.max_class,
            **number,
        }


def _code(value: str, longest: int) -> str:
    fits = len(value) <= longest and _CODE.fullmatch(value) and not _NO_CODE.search(value)
    return value if fits else OTHER


def _otlp(value: str | int) -> dict[str, str]:
    return {"intValue": str(value)} if isinstance(value, int) else {"stringValue": value}


def tool_code(name: str) -> str:
    """The name of a tool as a trace may hold it; `name` is empty for one outside the catalogue."""
    return _code(name, _TOOL_MAX)


@dataclass(eq=False, slots=True)
class Outgoing:
    """A span on its way, and its content with the release and the conversation it came from."""

    span: dict[str, Any]
    content: trace_content.Content | None = None
    release_id: str = ""
    conversation_id: str = ""
    # Its content was replaced before sending; its content as it was is in a request.
    cleared: bool = False
    given: bool = False

    @property
    def size(self) -> int:
        return self.content.size if self.content is not None else 0

    def redact(self, reason: str) -> None:
        if self.content is not None and not self.cleared:
            self.content.redact(reason)
            self.cleared = True

    def wire(self) -> dict[str, Any]:
        if self.content is None:
            return self.span
        self.given = not self.cleared
        more = [{"key": k, "value": _otlp(v)} for k, v in self.content.attributes().items()]
        return {**self.span, "attributes": [*self.span["attributes"], *more]}


async def _unclear(items: Sequence[Outgoing]) -> None:
    """Nobody can say whether the content may still be sent."""
    for item in items:
        item.redact(trace_content.NO_RELEASE)


async def _all_wanted(trace_ids: Collection[str]) -> Collection[str]:
    return trace_ids


class SecretError(Exception):
    """The secret file cannot be used. Says nothing of its content."""


def read_secret(file: Path) -> str:
    """The secret of a sign-in at the receiver, read anew for each request."""
    try:
        secret = file.read_text(encoding="ascii").strip()
    except (OSError, ValueError):
        raise SecretError from None
    if not _SECRET.fullmatch(secret):
        raise SecretError
    return secret


def open_client(
    ca_file: str | None, transport: httpx.AsyncBaseTransport | None
) -> httpx.AsyncClient:
    """The client for the receiver: `ca_file` is then the only trust anchor, and neither a proxy of
    the environment nor a redirect is followed."""
    context = ssl.create_default_context(cafile=ca_file or None)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    if ca_file:
        # Also an intermediate CA can be the anchor.
        context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    return httpx.AsyncClient(
        verify=context,
        trust_env=False,
        follow_redirects=False,
        timeout=SEND_SECONDS,
        transport=transport,
    )


class Sender:
    """Sends finished spans to one https address in the background.

    `ca_file` is then the only trust anchor. Neither a proxy of the environment nor a redirect is
    followed, so spans go to that address or nowhere.

    `secret_file` holds the secret of the sign-in (HTTP Basic). It is read for each request, so a
    new one needs no restart; while it cannot be read nothing is sent. The secret is in no log:
    an error is named by its class alone."""

    def __init__(
        self,
        url: str,
        *,
        ca_file: str | None = None,
        secret_file: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._secret_file = Path(secret_file) if secret_file else None
        self._url = f"{url.rstrip('/')}/v1/traces"
        self._http = open_client(ca_file, transport)
        self._queue: deque[Outgoing] = deque()
        # The spans of the request under way, and the bytes of content that wait.
        self._current: list[Outgoing] = []
        self._content = 0
        # Replaces the content that may not be sent any more (`Tracer.clear`).
        self.clear: Callable[[Sequence[Outgoing]], Awaitable[None]] = _unclear
        # Which of these traces may still leave: not one that is being deleted at the receiver.
        self.wanted: Callable[[Collection[str]], Awaitable[Collection[str]]] = _all_wanted
        # That could not be told the last time; logged once per outage.
        self._unchecked = False
        self._waiting = asyncio.Event()
        self._sending = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        # The time limit of the request under way, and whether it was cut off.
        self._limit: asyncio.Timeout | None = None
        self._cut = False
        self._down = False
        self.dropped = 0

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    def add(self, item: Outgoing) -> None:
        if len(self._queue) >= MAX_QUEUE:
            self.dropped += 1
            return
        if self._content + item.size > MAX_CONTENT:
            item.content = None
        self._content += item.size
        self._queue.append(item)
        self._waiting.set()

    def _batch(self) -> list[Outgoing]:
        batch: list[Outgoing] = []
        size = 0
        while self._queue and len(batch) < MAX_BATCH:
            size += self._queue[0].size
            if batch and size > MAX_BATCH_CONTENT:
                break
            batch.append(self._queue.popleft())
        self._content = sum(item.size for item in self._queue)
        return batch

    async def _run(self) -> None:
        while True:
            await self._waiting.wait()
            await asyncio.sleep(GATHER_SECONDS)
            self._waiting.clear()
            await self.flush()
            if self._queue:
                self._waiting.set()

    async def flush(self) -> None:
        """Sends what is queued, up to the first batch the receiver does not take."""
        async with self._sending:
            while self._queue:
                self._current = batch = self._batch()
                try:
                    batch = await self._still_wanted(batch)
                    with_content = [item for item in batch if item.content is not None]
                    if with_content:
                        await self.clear(with_content)
                    if self._cut:
                        return
                    if not batch:
                        continue
                    # Nothing comes between the check and this.
                    problem = await self._send([item.wire() for item in batch])
                finally:
                    self._current = []
                if self._cut:
                    return
                if problem:
                    self.dropped += len(batch)
                if bool(problem) != self._down:
                    # Once per outage, not once per batch.
                    self._down = bool(problem)
                    if problem:
                        logger.warning("traces are not taken and dropped: %s", problem)
                    else:
                        logger.info("traces are taken again; %d spans dropped", self.dropped)
                if problem:
                    return

    async def _still_wanted(self, batch: list[Outgoing]) -> list[Outgoing]:
        """Without the spans of traces that are deleted. What cannot be told does not leave."""
        try:
            async with asyncio.timeout(CHECK_SECONDS):
                wanted = await self.wanted({item.span["traceId"] for item in batch})
        except Exception as exc:
            if not self._unchecked:
                logger.warning("spans are dropped, unchecked: %s", type(exc).__name__)
            self._unchecked = True
            self.dropped += len(batch)
            return []
        if self._unchecked:
            self._unchecked = False
            logger.info("spans are checked and sent again")
        return [item for item in batch if item.span["traceId"] in wanted]

    async def discard(self) -> None:
        """Drops what waits and cuts off the request under way. Once this returns, nothing that
        was added before leaves any more."""
        self._queue.clear()
        self._content = 0
        await self._cut_off()

    async def recheck(self) -> None:
        """Something ended that content may depend on. What waits and may not be sent any more is
        replaced at once, and a request that carries such is cut off and dropped. Once this
        returns, none of it leaves any more."""
        items = [i for i in (*self._queue, *self._current) if i.content is not None]
        if not items:
            return
        await self.clear(items)
        if any(item.given and item.cleared for item in self._current):
            await self._cut_off()

    async def _cut_off(self) -> None:
        self._cut = True
        if self._limit is not None and not self._limit.expired():
            self._limit.reschedule(0)
        async with self._sending:
            self._cut = False

    def _sign_in(self) -> dict[str, str]:
        if self._secret_file is None:
            return {}
        secret = read_secret(self._secret_file)
        token = base64.b64encode(f"{USER}:{secret}".encode("ascii")).decode("ascii")
        return {"Authorization": f"Basic {token}"}

    def can_sign_in(self) -> bool:
        """False while the secret file cannot be used: nothing is sent then."""
        try:
            self._sign_in()
        except SecretError:
            return False
        return True

    async def _send(self, batch: list[dict[str, Any]]) -> str:
        """Why the batch was not taken, empty when it was. The answer's body is not read."""
        resource = {"attributes": [{"key": "service.name", "value": _otlp(SERVICE)}]}
        scopes = [{"scope": {"name": SCOPE}, "spans": batch}]
        body = {"resourceSpans": [{"resource": resource, "scopeSpans": scopes}]}
        try:
            async with asyncio.timeout(SEND_SECONDS) as self._limit:
                async with self._http.stream(
                    "POST",
                    self._url,
                    content=json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode(),
                    headers={"Content-Type": "application/json", **self._sign_in()},
                ) as response:
                    return "" if response.is_success else f"status {response.status_code}"
        except Exception as exc:
            # Whatever it is, it concerns the add-on alone.
            if isinstance(exc, SecretError):
                return "WORK_TRACES_SECRET_FILE cannot be used"
            return type(exc).__name__
        finally:
            self._limit = None

    async def aclose(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(CLOSE_SECONDS):
                await self.flush()
        await self._http.aclose()


@dataclass(eq=False, slots=True)
class Call:
    """A model or tool call that is going on."""

    trace: TurnTrace
    name: str
    started_ns: int
    fields: dict[str, str | int]
    # What the call was about; only under a debug release.
    source: trace_content.Source | None = None

    def says(self, source: trace_content.Source) -> None:
        """What debug shows of the call, read when it ends."""
        if self.trace.may_record_content():
            self.source = source

    def tokens(self, prompt: object, completion: object) -> None:
        """What the model service reported of this call so far; the last report counts."""
        for key, value in (("input", prompt), ("output", completion)):
            if type(value) is int and 0 <= value <= _MAX_COUNT:
                self.fields[f"gen_ai.usage.{key}_tokens"] = value

    def end(self, ending: Ending) -> None:
        self.trace._ended_call(self, ending)


@dataclass(eq=False, slots=True)
class TurnTrace:
    """The trace of one answer. Without a tracer, and once the period it was started in has ended,
    nothing is measured, stored or sent."""

    tracer: Tracer | None = None
    trace_id: str = ""
    span_id: str = ""
    started_ns: int = 0
    period: int = 0
    # The debug release the answer began under; empty for none.
    debug_id: str = ""
    conversation_id: str = ""
    # Those found in the texts of the answer so far: in memory alone, for as long as this is.
    credentials: Credentials = field(default_factory=Credentials, repr=False)
    # Spans that wait for the answer to be stored; None once it is.
    _held: list[Outgoing] | None = field(default_factory=list)
    _open: list[Call] = field(default_factory=list)
    # Spans whose content is made when the answer ends or waits: a credential may get its name only
    # in a later call, and is then left out of the earlier ones as well.
    _unsettled: list[tuple[Outgoing, trace_content.Source, Release]] = field(default_factory=list)
    _done: bool = False

    @property
    def _sender(self) -> Sender | None:
        """Where its spans go now; asked for each of them, because the mode may have changed."""
        tracer = self.tracer
        return tracer.sender if tracer is not None and tracer.records(self.period) else None

    def may_record_content(self) -> bool:
        """Whether content of this answer may be recorded now. **The one place that says so**, asked
        when a call begins and when its span is made: the answer began under a debug release that
        still stands. A release stands only where people are told (`NOTICE_SHOWN` in `trace_debug`
        and `trace_central`). Whether what was recorded may be sent is asked again right before
        (`Tracer.clear`)."""
        return self.tracer is not None and self.tracer.standing(self.debug_id) is not None

    def chat(self, model: str) -> Call:
        """A model call that starts now."""
        known = self.tracer is not None and model in self.tracer.models()
        name = _code(model, _MODEL_MAX) if known else OTHER
        return self._call("chat", {"gen_ai.request.model": name})

    def tool(self, name: str) -> Call:
        """A tool call that starts now; `name` is empty for a tool outside the catalogue."""
        return self._call("execute_tool", {"gen_ai.tool.name": tool_code(name)})

    def _call(self, name: str, fields: dict[str, str | int]) -> Call:
        call = Call(self, name, time.time_ns(), {"gen_ai.operation.name": name, **fields})
        self._open.append(call)
        return call

    def _ended_call(self, call: Call, ending: Ending) -> None:
        if call in self._open:
            self._open.remove(call)
            self._record(
                call.name,
                secrets.token_hex(8),
                call.started_ns,
                ending,
                call.fields,
                self.span_id,
                call.source,
            )
            call.source = None

    def end_open(self, ending: Ending) -> None:
        """Ends the calls that were cut off."""
        for call in list(self._open):
            call.end(ending)

    def end(self, ending: Ending) -> None:
        """The answer has ended, and with it the trace."""
        if self._done:
            return
        self.end_open(ending)
        self.settle_now()
        self.credentials.close()
        self._done = True
        self._record("work.turn", self.span_id, self.started_ns, ending, {}, "")

    def _record(
        self,
        name: str,
        span_id: str,
        started_ns: int,
        ending: Ending,
        fields: dict[str, str | int],
        parent: str,
        source: trace_content.Source | None = None,
    ) -> None:
        sender = self._sender
        if sender is None:
            return
        # The clock may have been set back meanwhile.
        ended_ns = max(started_ns, time.time_ns())
        release = self.tracer.standing(self.debug_id) if self.tracer is not None else None
        mode: dict[str, str | int] = {"papaia.mode": QUALITY}
        if release is not None:
            mode = {"papaia.mode": "debug", **release.fields(ended_ns)}
        values = {**mode, "papaia.outcome": ending.outcome, **fields}
        if ending.error:
            values["error.type"] = _code(ending.error, _ERROR_MAX)
        span = {
            "traceId": self.trace_id,
            "spanId": span_id,
            **({"parentSpanId": parent} if parent else {}),
            "name": name,
            "kind": _INTERNAL,
            "startTimeUnixNano": str(started_ns),
            "endTimeUnixNano": str(ended_ns),
            "attributes": [{"key": k, "value": _otlp(v)} for k, v in values.items()],
            "status": {"code": _STATUS_ERROR if ending.outcome == "failed" else _STATUS_OK},
        }
        item = Outgoing(span, None, self.debug_id, self.conversation_id)
        if release is not None and source is not None and self.may_record_content():
            self._unsettled.append((item, source, release))
        else:
            self._pass_on(item)

    def _pass_on(self, item: Outgoing) -> None:
        sender = self._sender
        if self._held is not None:
            self._held.append(item)
        elif sender is not None:
            sender.add(item)

    def _settle_first(self) -> None:
        item, source, release = self._unsettled.pop(0)
        try:
            item.content = source.content(release)
        except Exception as exc:
            # An answer never fails with the telemetry: the span shows the notice alone.
            item.content = source.failed(exc)
        self._pass_on(item)

    def settle_now(self) -> None:
        """Makes the content of the spans so far and lets them go."""
        while self._unsettled:
            self._settle_first()

    def rest(self) -> None:
        """The answer has ended or waits for a decision: what is left goes, and nothing is held."""
        self.settle_now()
        self.credentials.close()

    async def settle(self) -> None:
        """The same, with room for other work in between. All texts are looked through first."""
        for _, source, _ in list(self._unsettled):
            await source.look()
        while self._unsettled:
            self._settle_first()
            await asyncio.sleep(0)

    def keep(self, answer: Message) -> None:
        """Puts the ids with the answer, in the transaction that stores it."""
        if self._sender is not None:
            answer.trace_id = self.trace_id
            answer.trace_span_id = self.span_id
            answer.trace_started_ns = self.started_ns
            answer.trace_period = self.period
            answer.trace_debug_id = self.debug_id or None

    def release(self) -> None:
        """The answer is stored: its spans may leave."""
        held, self._held = self._held, None
        sender = self._sender
        if sender is not None:
            for item in held or ():
                sender.add(item)

    def expired(self, paused: Message, tool: str, arguments: dict[str, Any]) -> None:
        """The person went on without deciding on a write of the answer `paused`, which ends its
        trace. Leaves with the spans of this one."""
        earlier = self.tracer.of(paused) if self.tracer is not None else None
        if earlier is not None:
            earlier._held = self._held
            call = earlier.tool(tool)
            call.says(
                trace_content.ToolCall(
                    arguments, earlier.debug_id, paused.data_class, credentials=self.credentials
                )
            )
            call.end(refused("expired"))
            earlier.end(OK if paused.status == "complete" else STOPPED)


Kept = tuple[set[str], set[str], set[str]]


async def _nothing_kept(releases: Collection[str], conversations: Collection[str]) -> Kept:
    return set(), set(), set()


class Tracer:
    """Starts the traces of this process; without a sender, and in the mode `off`, they do nothing.

    `mode` is that of the whole installation, `period` counts its changes."""

    def __init__(
        self, sender: Sender | None = None, models: Callable[[], Collection[str]] = tuple
    ) -> None:
        self.sender = sender
        if sender is not None:
            sender.clear = self.clear
        # Which of these releases and conversations work-db still holds, and whether the platform is
        # halted: asked before content is sent. Without an answer none is.
        self.kept: Callable[[Collection[str], Collection[str]], Awaitable[Kept]] = _nothing_kept
        self.halted: Callable[[], bool] = lambda: False
        # The model aliases configured at the gateway.
        self.models = models
        self.mode: Mode = QUALITY
        self.period = FIRST_PERIOD
        # Off and not to be switched on, until what follows a restore is done (`trace_mode`).
        self.held = False
        # The debug releases in effect, by id.
        self.releases: dict[str, Release] = {}
        # What the texts of all answers under way take in debug.
        self.room = Room()
        # What ended a release, as `standing` found it, until it is written down.
        self.ended: dict[str, str] = {}
        # People may take a conversation out of debug of all.
        self.exclusion = True
        # Why nothing can be sent although a receiver is configured.
        self.problem: Problem | None = None

    def records(self, period: int | None) -> bool:
        """Whether a trace started in `period` still goes on."""
        return self.sender is not None and self.mode != OFF and period == self.period

    async def switch(self, mode: Mode, period: int) -> None:
        """The mode from now on. Once this returns, nothing of an earlier period leaves. Its debug
        releases end with it."""
        self.mode, self.period = mode, period
        self.releases.clear()
        self.ended.clear()
        if self.sender is not None:
            await self.sender.discard()

    def leave(self, period: int) -> None:
        """Off at once, without waiting for the request under way. What is still queued is asked
        for before it is sent (`Sender.wanted`) and finds no period of its own."""
        self.mode, self.period = OFF, period
        self.releases.clear()
        self.ended.clear()

    async def clear(self, items: Sequence[Outgoing]) -> None:
        """Replaces the content that may not be sent any more. Never fails: what cannot be told
        speaks against it."""
        try:
            async with asyncio.timeout(CHECK_SECONDS):
                releases, conversations, excluded = await self.kept(
                    {i.release_id for i in items}, {i.conversation_id for i in items}
                )
            known = True
        except Exception as exc:
            logger.warning("content of debug is not sent, unchecked: %s", type(exc).__name__)
            releases, conversations, excluded, known = set(), set(), set(), False
        # Nothing is waited for from here on.
        standing = {r for r in releases if self._stands_now(r)}
        try:
            halted = self.halted()
        except Exception:
            halted = True
        for item in items:
            central = (release := self.releases.get(item.release_id)) and release.scope == "central"
            if known and (
                item.conversation_id not in conversations
                or (central and item.conversation_id in excluded)
            ):
                item.redact(trace_content.EXCLUDED)
            elif halted:
                item.redact(trace_content.HALTED)
            elif item.release_id not in standing:
                item.redact(trace_content.NO_RELEASE)

    def _stands_now(self, release_id: str) -> bool:
        try:
            return self.standing(release_id, now=True) is not None
        except Exception:
            return False

    async def recheck(self) -> None:
        """A release has ended or a conversation is gone: none of its content leaves from now on."""
        if self.sender is not None:
            await self.sender.recheck()

    def standing(self, release_id: str, *, now: bool = False) -> Release | None:
        """The release while it stands; one whose end has come is gone for good. `now`: judged by
        nothing that was read before."""
        release = self.releases.get(release_id)
        if release is None:
            return None
        against = release.against_now if now else release.against
        why = "expired" if release.expires_at <= clock() else against()
        if why:
            del self.releases[release_id]
            self.ended[release_id] = why
            return None
        return release

    def resting(self) -> Problem | None:
        """The file that keeps the traces from being sent, if there is one."""
        if self.problem is None and self.sender is not None and not self.sender.can_sign_in():
            return "secret_file"
        return self.problem

    def start(self) -> TurnTrace:
        """The trace of a new answer. Its id is drawn here and continues nothing."""
        if not self.records(self.period):
            return TurnTrace()
        ids = secrets.token_hex(16), secrets.token_hex(8)
        credentials = Credentials(self.room)
        return TurnTrace(self, *ids, time.time_ns(), self.period, credentials=credentials)

    def of(self, answer: Message) -> TurnTrace | None:
        """The trace stored with an answer; None without one and once its period has ended."""
        if not self.records(answer.trace_period) or not answer.trace_id or not answer.trace_span_id:
            return None
        ids = answer.trace_id, answer.trace_span_id
        started = answer.trace_started_ns or time.time_ns()
        debug = answer.trace_debug_id or ""
        credentials = Credentials(self.room)
        return TurnTrace(
            self, *ids, started, self.period, debug, answer.conversation_id, credentials
        )

    def resume(self, paused: Message | None) -> TurnTrace:
        """The trace of the step after a decision: that of the paused answer. Without one the step
        has none either: it is no new answer."""
        return (self.of(paused) if paused is not None else None) or TurnTrace()

    async def aclose(self) -> None:
        if self.sender is not None:
            await self.sender.aclose()


def open_tracer(
    url: str,
    ca_file: str | None,
    secret_file: str | None,
    models: Callable[[], Collection[str]],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> Tracer:
    """The tracer of the settings. A CA file that cannot be used switches the traces off and is
    logged: the workplace never fails to start because of the add-on."""
    if not url:
        return Tracer()
    try:
        sender = Sender(url, ca_file=ca_file, secret_file=secret_file, transport=transport)
    except OSError as exc:  # ssl.SSLError is one
        logger.error("traces off: WORK_TRACES_CA_FILE cannot be used (%s)", type(exc).__name__)
        resting = Tracer()
        resting.problem = "ca_file"
        return resting
    if not secret_file:
        logger.warning("traces are sent without a sign-in: WORK_TRACES_SECRET_FILE is not set")
    sender.start()
    return Tracer(sender, models)
