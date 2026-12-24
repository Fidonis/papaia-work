"""Dictation and reading aloud over the speech routes of the model gateway (the core's profile
voice).

Nothing is kept: a recording is read into memory, sent on and dropped with the request, the text
goes back to the browser, and the audio of an answer is made when it is asked for. Neither is
logged. The browser names the message to be read, never the text.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from work_bff.api.conversations import conversation_class
from work_bff.auth.deps import CurrentPrincipal
from work_bff.db import Conversation, Message
from work_bff.engine import speech
from work_bff.engine.llm import LLMError
from work_bff.errors import Source, WorkError
from work_bff.guard import require_model, require_route_class
from work_bff.state import AppState, get_state

router = APIRouter(prefix="/api/v1", tags=["voice"])
State = Annotated[AppState, Depends(get_state)]

# The longest recording; the browser stops there. work-bff sees bytes, not seconds, so it
# caps the size: room for two minutes at the bit rates browsers record with, Safari's
# included (work-web takes at most 5 MB on this path).
MAX_SECONDS = 120
MAX_BYTES = 4 * 1024 * 1024
# What one person may have in work at a time, since everybody shares the speech engine. More
# than one each: a recording or a reading the person gave up goes on until the engine has
# answered, and reading aloud asks for the next part while one plays.
DICTATIONS_AT_ONCE = 2
PARTS_AT_ONCE = 3
# The containers browsers record in, to the file name the gateway gets.
_FORMATS = {"audio/webm": "webm", "audio/ogg": "ogg", "audio/mp4": "mp4"}
_NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


class Dictation(BaseModel):
    text: str


class SpeechRequest(BaseModel):
    # Which part of the answer; the answer to the first says how many there are.
    part: int = Field(default=0, ge=0)
    # The language of the interface, which picks the voice.
    locale: Literal["de", "en"] = "de"


def _busy() -> HTTPException:
    return HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, detail="speech_busy")


@contextmanager
def _in_work(running: Counter[str], sub: str) -> Iterator[None]:
    """Counts one request of the person until it ends, however it ends."""
    running[sub] += 1
    try:
        yield
    finally:
        running[sub] -= 1
        if running[sub] <= 0:
            del running[sub]


async def _recording(request: Request) -> bytes:
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BYTES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="recording_too_large")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_BYTES:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="recording_too_large")
    if not data:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="recording_empty")
    return bytes(data)


@router.post("/dictation", response_model=Dictation)
async def dictate(
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    state: State,
    conversation_id: Annotated[str | None, Query(max_length=64)] = None,
) -> Dictation:
    """The text of the recording in the request body, for the person to check and send. It has
    the class of what they type: in a conversation, the conversation's."""
    model = state.settings.voice_stt_model
    if not model:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type not in _FORMATS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="voice_format")
    data_class = state.settings.text_class
    if conversation_id is not None:
        async with state.db.sessionmaker() as db:
            found = await db.scalar(
                select(Conversation.id).where(
                    Conversation.id == conversation_id, Conversation.owner == principal.sub
                )
            )
        if found is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
        data_class = await conversation_class(state, conversation_id)
    if state.dictations[principal.sub] >= DICTATIONS_AT_ONCE:
        # Read and thrown away, so the answer arrives instead of a broken connection.
        async for _ in request.stream():
            pass
        raise _busy()
    with _in_work(state.dictations, principal.sub):
        audio = await _recording(request)
        require_route_class(state, model, data_class)
        require_model(state)
        try:
            text = await state.llm.transcribe(
                model=model,
                audio=audio,
                media_type=media_type,
                filename=f"recording.{_FORMATS[media_type]}",
                data_class=data_class,
            )
        except LLMError as exc:
            raise WorkError.of(Source.LLM, exc.code) from exc
    response.headers.update(_NO_STORE)
    return Dictation(text=text.strip())


@router.post(
    "/conversations/{conversation_id}/messages/{message_id}/speech", response_class=Response
)
async def read_aloud(
    conversation_id: str,
    message_id: str,
    body: SpeechRequest,
    principal: CurrentPrincipal,
    state: State,
) -> Response:
    """One part of an answer as MP3, with the class of its conversation. `X-Speech-Parts` says
    how many parts the answer has; 204 when nothing of it can be read aloud."""
    model = state.settings.voice_tts_model
    if not model:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    async with state.db.sessionmaker() as db:
        message = await db.scalar(
            select(Message)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(
                Message.id == message_id,
                Message.conversation_id == conversation_id,
                Message.role == "assistant",
                Conversation.owner == principal.sub,
            )
        )
    if message is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    if message.status == "streaming":
        raise HTTPException(status.HTTP_409_CONFLICT, detail="turn_running")
    parts = speech.parts(message.content)
    headers = {**_NO_STORE, "X-Speech-Parts": str(len(parts))}
    if not parts:
        return Response(status_code=status.HTTP_204_NO_CONTENT, headers=headers)
    if body.part >= len(parts):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    data_class = await conversation_class(state, conversation_id)
    require_route_class(state, model, data_class)
    require_model(state)
    if state.readings[principal.sub] >= PARTS_AT_ONCE:
        raise _busy()
    with _in_work(state.readings, principal.sub):
        try:
            audio = await state.llm.speak(
                model=model,
                text=parts[body.part],
                voice=state.settings.voice_for(body.locale),
                data_class=data_class,
            )
        except LLMError as exc:
            raise WorkError.of(Source.LLM, exc.code) from exc
    return Response(audio, media_type="audio/mpeg", headers=headers)
