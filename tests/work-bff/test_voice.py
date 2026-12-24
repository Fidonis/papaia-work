"""Dictation and reading aloud (api/voice.py, concept of the core's profile voice).

The stand-in of the model gateway takes the two audio routes as LiteLLM does: it needs one data
class of the scale and refuses above the class of the route.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import DATA_CLASSES, FakeLiteLLM, assert_envelope, delta, read_events, refusal
from work_bff.api import voice
from work_bff.config import Settings

STT = {"voice_stt_model": "voice-stt", "voice_tts_model": "voice-tts"}
AUDIO = b"RECORDED-AUDIO-MARKER" * 20
HEARD = "Guten Morgen, HEARD-MARKER."
SPOKEN = b"ID3SPOKEN-AUDIO-MARKER"


class SpeakingLiteLLM(FakeLiteLLM):
    def __init__(self) -> None:
        super().__init__()
        self.recordings: list[bytes] = []
        self.spoken: list[dict[str, Any]] = []
        self.speech_classes: list[str] = []
        self.speech_status = 200
        self.heard = HEARD

    def handler(self, request: httpx.Request) -> httpx.Response:
        if not request.url.path.startswith("/v1/audio/"):
            return super().handler(request)
        named = request.headers.get_list("x-papaia-data-class")
        if len(named) != 1 or named[0] not in DATA_CLASSES:
            return refusal("invalid_data_class", 400)
        self.speech_classes.append(named[0])
        model = "voice-stt" if request.url.path.endswith("transcriptions") else "voice-tts"
        route = self.routes.get(model)
        if route is not None and DATA_CLASSES.index(named[0]) > DATA_CLASSES.index(route):
            return refusal("class_exceeded", 403)
        if self.speech_status != 200:
            # An engine may repeat what it was sent.
            return httpx.Response(
                self.speech_status, content=b'{"error":"' + request.content[:2000] + b'"}'
            )
        if model == "voice-stt":
            self.recordings.append(request.content)
            return httpx.Response(200, json={"text": f" {self.heard} "})
        self.spoken.append(json.loads(request.content))
        return httpx.Response(200, content=SPOKEN, headers={"content-type": "audio/mpeg"})


@pytest.fixture
def fake_llm() -> SpeakingLiteLLM:
    return SpeakingLiteLLM()


@pytest.fixture
def voice_client(make_client: Callable[..., TestClient]) -> Callable[..., TestClient]:
    def factory(**overrides: Any) -> TestClient:
        client = make_client(**{**STT, **overrides})
        assert client.get("/auth/login", follow_redirects=False).status_code == 303
        client.headers["X-CSRF-Token"] = client.get("/api/v1/me").json()["csrf_token"]
        return client

    return factory


def dictate(
    client: TestClient,
    audio: bytes = AUDIO,
    media_type: str = "audio/webm;codecs=opus",
    **params: str,
) -> httpx.Response:
    return client.post(
        "/api/v1/dictation", content=audio, params=params, headers={"Content-Type": media_type}
    )


def answered(client: TestClient, fake_llm: FakeLiteLLM, answer: str) -> tuple[str, str]:
    """A conversation with one answer of `answer`: its id and the answer's."""
    cid = client.post("/api/v1/conversations", json={}).json()["id"]
    fake_llm.queue.append([delta(answer), "[DONE]"])
    response = client.post(f"/api/v1/conversations/{cid}/messages", json={"content": "Frage"})
    assert read_events(response)[-1][0] == "turn.finished"
    messages = client.get(f"/api/v1/conversations/{cid}").json()["messages"]
    return cid, messages[-1]["id"]


def read_aloud(client: TestClient, cid: str, mid: str, **body: Any) -> httpx.Response:
    return client.post(f"/api/v1/conversations/{cid}/messages/{mid}/speech", json=body)


def stored_text(settings: Settings) -> str:
    """Everything the database holds, as text."""
    path = settings.database_url.split("///", 1)[1]
    with sqlite3.connect(path) as conn:
        return "\n".join(conn.iterdump())


@pytest.mark.parametrize(
    ("overrides", "dictation", "reading"),
    [
        ({}, True, True),
        ({"voice_stt_model": "", "voice_tts_model": ""}, False, False),
        ({"voice_tts_model": ""}, True, False),
    ],
)
def test_the_front_end_is_told_what_the_gateway_offers(
    voice_client: Callable[..., TestClient],
    overrides: dict[str, str],
    dictation: bool,
    reading: bool,
) -> None:
    me = voice_client(**overrides).get("/api/v1/me").json()

    assert me["voice"] == {"dictation": dictation, "read_aloud": reading, "max_seconds": 120}


def test_without_the_routes_there_is_nothing_to_call(
    voice_client: Callable[..., TestClient], fake_llm: SpeakingLiteLLM
) -> None:
    client = voice_client(voice_stt_model="", voice_tts_model="")
    cid, mid = answered(client, fake_llm, "Hallo.")

    assert_envelope(dictate(client), "PK-ACCESS-001", 404)
    assert_envelope(read_aloud(client, cid, mid), "PK-ACCESS-001", 404)
    assert fake_llm.speech_classes == []


def test_a_recording_becomes_text_and_nothing_of_it_is_kept(
    voice_client: Callable[..., TestClient],
    fake_llm: SpeakingLiteLLM,
    settings: Settings,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = voice_client()
    caplog.set_level(logging.DEBUG, logger="work_bff")

    response = dictate(client)

    assert response.status_code == 200, response.text
    assert response.json() == {"text": HEARD}
    assert response.headers["cache-control"] == "no-store"
    (sent,) = fake_llm.recordings
    assert AUDIO in sent and b'name="model"' in sent and b"voice-stt" in sent
    assert b'filename="recording.webm"' in sent
    # The language is left to the engine, so German and English both work.
    assert b'name="language"' not in sent
    assert fake_llm.speech_classes == ["internal"]
    kept = stored_text(settings)
    assert "MARKER" not in kept and "MARKER" not in caplog.text
    # Nothing was sent as a message.
    assert fake_llm.requests == []


@pytest.mark.parametrize(
    ("media_type", "filename"),
    [("audio/mp4", "recording.mp4"), ("audio/ogg; codecs=opus", "recording.ogg")],
)
def test_the_containers_browsers_record_in_are_taken(
    voice_client: Callable[..., TestClient],
    fake_llm: SpeakingLiteLLM,
    media_type: str,
    filename: str,
) -> None:
    assert dictate(voice_client(), media_type=media_type).status_code == 200
    assert f'filename="{filename}"'.encode() in fake_llm.recordings[0]


@pytest.mark.parametrize(
    ("audio", "media_type", "status"),
    [
        (b"", "audio/webm", 422),
        (b"x", "application/octet-stream", 422),
        (b"x" * (4 * 1024 * 1024 + 1), "audio/webm", 422),
    ],
)
def test_only_a_recording_of_limited_size_is_sent_on(
    voice_client: Callable[..., TestClient],
    fake_llm: SpeakingLiteLLM,
    audio: bytes,
    media_type: str,
    status: int,
) -> None:
    response = dictate(voice_client(), audio=audio, media_type=media_type)

    assert_envelope(response, "PK-INPUT-001", status)
    assert fake_llm.speech_classes == []


def test_a_recording_takes_the_class_of_typed_text_in_its_conversation(
    voice_client: Callable[..., TestClient], fake_llm: SpeakingLiteLLM
) -> None:
    client = voice_client(text_data_class="personal")
    cid = client.post("/api/v1/conversations", json={}).json()["id"]

    dictate(client)
    dictate(client, conversation_id=cid)

    assert fake_llm.speech_classes == ["personal", "personal"]
    assert_envelope(dictate(client, conversation_id="nobody"), "PK-ACCESS-001", 404)


def test_an_answer_is_read_with_the_class_of_its_conversation(
    voice_client: Callable[..., TestClient],
    fake_llm: SpeakingLiteLLM,
    settings: Settings,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = voice_client()
    cid, mid = answered(client, fake_llm, "Die Antwort.\n\n```\nsecret_code\n```\n")
    caplog.set_level(logging.DEBUG, logger="work_bff")

    response = read_aloud(client, cid, mid)

    assert response.status_code == 200, response.text
    assert response.content == SPOKEN
    assert response.headers["content-type"] == "audio/mpeg"
    assert response.headers["x-speech-parts"] == "1"
    assert response.headers["cache-control"] == "no-store"
    assert fake_llm.spoken == [
        {
            "model": "voice-tts",
            "input": "Die Antwort.",
            "voice": "Karlsson.wav",
            "response_format": "mp3",
        }
    ]
    assert fake_llm.speech_classes == fake_llm.classes[-1:]
    assert "SPOKEN-AUDIO" not in stored_text(settings) + caplog.text


def test_the_voice_follows_the_language_of_the_interface(
    voice_client: Callable[..., TestClient], fake_llm: SpeakingLiteLLM
) -> None:
    client = voice_client(voice_tts_voice_en="Test.wav")
    cid, mid = answered(client, fake_llm, "An answer.")

    read_aloud(client, cid, mid, locale="en")

    assert fake_llm.spoken[-1]["voice"] == "Test.wav"


def test_a_long_answer_is_read_part_by_part(
    voice_client: Callable[..., TestClient], fake_llm: SpeakingLiteLLM
) -> None:
    client = voice_client()
    cid, mid = answered(client, fake_llm, " ".join(f"Satz Nummer {i}." for i in range(100)))

    first = read_aloud(client, cid, mid)
    count = int(first.headers["x-speech-parts"])
    assert count > 1
    for part in range(1, count):
        assert read_aloud(client, cid, mid, part=part).status_code == 200

    assert " ".join(s["input"] for s in fake_llm.spoken).endswith("Satz Nummer 99.")
    assert_envelope(read_aloud(client, cid, mid, part=count), "PK-ACCESS-001", 404)


def test_an_answer_of_code_only_has_nothing_to_read(
    voice_client: Callable[..., TestClient], fake_llm: SpeakingLiteLLM
) -> None:
    client = voice_client()
    cid, mid = answered(client, fake_llm, "```\nx = 1\n```")

    response = read_aloud(client, cid, mid)

    assert response.status_code == 204
    assert response.headers["x-speech-parts"] == "0"
    assert fake_llm.speech_classes == []


def test_only_an_own_answer_is_read(
    voice_client: Callable[..., TestClient], fake_llm: SpeakingLiteLLM, settings: Settings
) -> None:
    client = voice_client()
    cid, mid = answered(client, fake_llm, "Meine Antwort.")
    question = client.get(f"/api/v1/conversations/{cid}").json()["messages"][0]["id"]
    other = client.post("/api/v1/conversations", json={}).json()["id"]

    for conversation, message in ((cid, question), (other, mid), (cid, "nobody")):
        assert_envelope(read_aloud(client, conversation, message), "PK-ACCESS-001", 404)

    path = settings.database_url.split("///", 1)[1]
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE conversations SET owner = 'someone-else'")
    assert_envelope(read_aloud(client, cid, mid), "PK-ACCESS-001", 404)
    assert_envelope(dictate(client, conversation_id=cid), "PK-ACCESS-001", 404)
    assert fake_llm.speech_classes == []


def test_a_request_above_the_class_of_a_speech_route_says_so(
    voice_client: Callable[..., TestClient], fake_llm: SpeakingLiteLLM
) -> None:
    fake_llm.routes = {"voice-stt": "public", "voice-tts": "public"}
    client = voice_client()
    cid, mid = answered(client, fake_llm, "Hallo.")

    assert_envelope(dictate(client), "PK-CLASS-001", 403)
    assert_envelope(read_aloud(client, cid, mid), "PK-CLASS-001", 403)
    assert fake_llm.recordings == [] and fake_llm.spoken == []


def test_a_failing_engine_is_an_error_without_its_words_and_typing_goes_on(
    voice_client: Callable[..., TestClient],
    fake_llm: SpeakingLiteLLM,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = voice_client()
    cid, mid = answered(client, fake_llm, "Antwort ANSWER-MARKER.")
    fake_llm.speech_status = 500
    caplog.set_level(logging.DEBUG, logger="work_bff")

    assert_envelope(dictate(client), "WORK-CHAT-003", 502)
    assert_envelope(read_aloud(client, cid, mid), "WORK-CHAT-003", 502)

    assert "MARKER" not in caplog.text
    answered(client, fake_llm, "Weiter.")


def test_a_speech_request_needs_the_csrf_token_and_a_session(
    voice_client: Callable[..., TestClient], fake_llm: SpeakingLiteLLM
) -> None:
    client = voice_client()
    cid, mid = answered(client, fake_llm, "Hallo.")
    del client.headers["X-CSRF-Token"]

    assert_envelope(dictate(client), "WORK-AUTH-001", 409)
    assert_envelope(read_aloud(client, cid, mid), "WORK-AUTH-001", 409)
    client.cookies.clear()
    assert_envelope(dictate(client), "PK-AUTH-001", 401)
    assert_envelope(read_aloud(client, cid, mid), "PK-AUTH-001", 401)
    assert fake_llm.speech_classes == []


def test_a_person_has_only_so_much_speech_in_work_at_a_time(
    voice_client: Callable[..., TestClient], fake_llm: SpeakingLiteLLM
) -> None:
    client = voice_client()
    cid, mid = answered(client, fake_llm, "Hallo.")
    state = client.app.state.work  # type: ignore[attr-defined]
    person = client.get("/api/v1/me").json()["sub"]
    state.dictations[person] = voice.DICTATIONS_AT_ONCE
    state.readings[person] = voice.PARTS_AT_ONCE

    assert_envelope(dictate(client), "PK-RATE-001", 429)
    assert_envelope(read_aloud(client, cid, mid), "PK-RATE-001", 429)
    assert fake_llm.speech_classes == []

    # One place each is free again; what another person has in work does not count.
    state.dictations[person] -= 1
    state.readings[person] -= 1
    state.dictations["someone-else"] = state.readings["someone-else"] = 100
    assert dictate(client).status_code == 200
    assert read_aloud(client, cid, mid).status_code == 200
    assert state.dictations[person] == voice.DICTATIONS_AT_ONCE - 1
    assert state.readings[person] == voice.PARTS_AT_ONCE - 1


def test_a_request_gives_its_place_back_however_it_ends(
    voice_client: Callable[..., TestClient], fake_llm: SpeakingLiteLLM
) -> None:
    client = voice_client()
    cid, mid = answered(client, fake_llm, "Hallo.")
    state = client.app.state.work  # type: ignore[attr-defined]

    assert_envelope(dictate(client, audio=b""), "PK-INPUT-001", 422)
    fake_llm.speech_status = 500
    assert_envelope(dictate(client), "WORK-CHAT-003", 502)
    assert_envelope(read_aloud(client, cid, mid), "WORK-CHAT-003", 502)
    fake_llm.speech_status = 200
    assert dictate(client).status_code == 200
    assert read_aloud(client, cid, mid).status_code == 200

    assert not state.dictations and not state.readings


def test_a_halted_platform_sends_no_audio_on(
    voice_client: Callable[..., TestClient],
    fake_llm: SpeakingLiteLLM,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    folder = tmp_path / "halt"
    folder.mkdir()
    state = {"active": False, "by": "host:ops", "reason": "test", "since": 1790000000}
    (folder / "halt.json").write_text(json.dumps(state), encoding="utf-8")
    monkeypatch.setenv("PAPAIA_HALT_DIR", str(folder))
    client = voice_client()
    cid, mid = answered(client, fake_llm, "Hallo.")
    (folder / "halt.json").write_text(json.dumps({**state, "active": True}), encoding="utf-8")

    assert_envelope(dictate(client), "PK-HALT-001", 503)
    assert_envelope(read_aloud(client, cid, mid), "PK-HALT-001", 503)
    assert fake_llm.speech_classes == []
