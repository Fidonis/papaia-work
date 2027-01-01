"""Credentials in the content of the traces of debug (`work_bff.trace_credentials`).

`fixtures/credential_cases.json` is shared with the other module that records content, and is the
same there. All of it is invented."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import test_trace_content
from conftest import FakeLiteLLM, delta
from mcpfakes import FakeMcpServer, tool_call
from test_mcp import _new_conversation, _say
from test_trace_content import SEARCH, asked, calls, content_of, logged, on, texts
from test_traces import ANSWERS, USAGE, Receiver, _started
from work_bff import trace_credentials
from work_bff.trace_content import (
    ARGUMENTS,
    INPUT,
    OUTPUT,
    RESULT,
    ModelCall,
    ToolCall,
    Transcript,
    certain,
    notice,
)
from work_bff.trace_credentials import LEFT_OUT, Credentials

issuer, qdrant = test_trace_content.issuer, test_trace_content.qdrant
router, services_file = test_trace_content.router, test_trace_content.services_file
mcp_client, receiver = test_trace_content.mcp_client, test_trace_content.receiver
papaia_chat, traced = test_trace_content.papaia_chat, test_trace_content.traced
debugged = test_trace_content.debugged
logs, _any_route = test_trace_content.logs, test_trace_content._any_route

FIXTURE = Path(__file__).parent / "fixtures" / "credential_cases.json"
CASES: list[dict[str, Any]] = json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"]
SECRET = "Geheim-4711-Nordwind"
Factory = Callable[..., TestClient]


def _shown(place: str, text: str) -> str:
    """The content field of a span that holds `text` in this place."""
    if place == "argument":
        return content_of(ToolCall({"text": text}, "r", "internal")).fields[ARGUMENTS]
    if place == "raw argument":
        return content_of(ToolCall(text, "r", "internal")).fields[ARGUMENTS]
    if place == "result":
        return content_of(ToolCall({}, "r", "internal", text, "internal")).fields[RESULT]
    if place == "answer":
        return content_of(asked(("user", "Frage"), text=text)).fields[OUTPUT]
    if place == "earlier argument":
        got = Transcript([], [], "r")
        call = {"id": "c", "function": {"name": "x", "arguments": text}}
        got.add({"role": "assistant", "content": None, "tool_calls": [call]}, "internal")
        return content_of(ModelCall(got, "internal", text=["Ja."])).fields[INPUT]
    return content_of(asked((place, text), ("user", "Frage"))).fields[INPUT]


PLACES = ["user", "system", "tool", "answer"]
PLACES += ["argument", "raw argument", "earlier argument", "result"]


def _in_json(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)[1:-1]


@pytest.mark.parametrize("place", PLACES)
@pytest.mark.parametrize("case", CASES, ids=lambda c: str(c["name"]))
def test_tel_20_credentials_are_left_out_wherever_they_stand(
    case: dict[str, Any], place: str
) -> None:
    text = "".join(case["text"])
    shown = _shown(place, text)
    if case["expect"] == "readable":
        assert text in shown or _in_json(text) in shown
        return
    for word in case["secret"]:
        assert word not in shown and _in_json(word) not in shown
    for word in case.get("kept", []):
        assert word in shown or _in_json(word) in shown


HARMLESS = [
    "Wie ändere ich mein Passwort? Die Passwort-Regeln stehen im Wiki.",
    "Bitte das Passwort zurücksetzen und danach neu anmelden.",
    "Das Passwort ist seit 2023 abgelaufen.",
    "passwort-richtlinie.pdf, token_usage.csv und secrets.md liegen im Ordner",
    "Signatur: Erika Muster, Schlüsseldienst: Muster GmbH, Pinnwand: Flur, Author: Erika",
    "Commit df32609dd62f8d593ee9a6ba297e87ea0c14820f, Vorgang 123e4567-e89b-42d3-a456-426614174000",
    '{"key": "PROJ-4711", "keyword": "Lieferung", "password_required": true, "token": null}',
    "https://example.org/reset-password?lang=de&page=2",
    "The task-force-2027 and basic information about bearer bonds.",
]


@pytest.mark.parametrize("text", HARMLESS)
def test_tel_20_harmless_text_stays_as_it_is(text: str) -> None:
    assert Credentials().clean(text) == text


@pytest.mark.parametrize(
    "text",
    [
        "Passwort: {}, mit Leerzeichen dahinter {}",
        "password => {}",
        "- Passwort: **{}**",
        "Passwort `{}`",
        "Benutzer erika / Passwort {}",
        "pw: {}",
        "set PASSWORD {}",
        "| Passwort | {} |",
        "Passwort\n{}",
        "AccountKey={};EndpointSuffix=x",
        "{{'password': '{}'}}",
        '<input type="password" value="{}">',
        "CREATE USER erika IDENTIFIED BY '{}'",
        "SECRET_KEY = os.environ.get('X', '{}')",
        "https://example.org/?a=1#access_token={}",
        "WLAN-Schlüssel: {}",
    ],
)
def test_tel_20_other_notations_hide_it_as_well(text: str) -> None:
    assert SECRET not in str(Credentials().clean(text.replace("{}", SECRET)))


def test_tel_20_a_value_at_the_start_goes_to_the_end_of_its_line() -> None:
    cleaned = Credentials().clean("password: drei Worte 4711\nport: 5432")
    assert cleaned == f"password: {LEFT_OUT}\nport: 5432"


def test_tel_20_json_keeps_its_form_and_a_name_given_twice_hides_nothing() -> None:
    assert Credentials().clean('{"a": 1.10,  "b": [1]}') == '{"a": 1.10,  "b": [1]}'
    assert SECRET not in str(Credentials().clean(f'{{"password": "{SECRET}", "password": ""}}'))
    assert "rot" not in str(Credentials().clean('{"password": "rot", "password": ""}'))
    cleaned = Credentials().clean(f'{{"password": "{SECRET}", "b": "\\ud83d"}}')
    assert cleaned is not None and cleaned.encode("utf-8")


def test_tel_20_a_name_in_the_answer_counts_for_the_question_as_well() -> None:
    call = asked(("user", f"Was ist {SECRET}?"), text=f"password: {SECRET}")
    assert SECRET not in json.dumps(content_of(call).fields)


@pytest.mark.parametrize("form", ["plain", "json", "address"])
def test_tel_20_a_value_found_once_is_found_again_without_its_name(form: str) -> None:
    value = 'Ge"heim 4711/Nord'
    found = Credentials()
    found.clean(json.dumps({"password": value}))
    again = {"plain": value, "json": json.dumps(value)[1:-1], "address": "Ge%22heim%204711%2FNord"}
    assert found.clean(f"Es ist {again[form]}, gern.") == f"Es ist {LEFT_OUT}, gern."


def test_tel_20_short_values_and_placeholders_do_not_destroy_other_text() -> None:
    found = Credentials()
    found.clean('{"password": "rot", "secret": "string", "pin": 4711}')
    text = "Die rote Karte, string und 4711."
    assert found.clean(text) == text


def test_tel_20_with_too_many_values_nobody_can_say() -> None:
    found = Credentials()
    many = [{"password": f"Kennwort-{n}-Nordwind"} for n in range(700)]
    assert found.look(json.dumps(many)) is False
    assert found.clean("harmlos") is None


def _search() -> list[list[Any]]:
    return [
        [tool_call(SEARCH, {"q": "Zugang"}), USAGE, "[DONE]"],
        [delta(f"Der Wert lautet so: {SECRET}."), USAGE, "[DONE]"],
    ]


def test_tel_20_the_model_repeats_a_credential_without_a_name(
    debugged: Factory,
    fake_llm: FakeLiteLLM,
    qdrant: FakeMcpServer,
    receiver: Receiver,
    logs: pytest.LogCaptureFixture,
) -> None:
    """In the same answer and in the next one, where the result is history. The class of the answer
    stays, so the rest of it shows; the model gets everything as it is."""
    client = debugged()
    cid = _started(client)
    on(client, cid)
    qdrant.result_text = json.dumps({"user": "erika", "password": SECRET})
    fake_llm.queue = _search()
    _say(client, cid)
    assert SECRET in json.dumps(fake_llm.requests[-1])
    first = calls(client, receiver)
    fake_llm.queue = [[delta(f"Noch einmal: {SECRET}"), USAGE, "[DONE]"]]
    _say(client, cid, "Und noch einmal?")
    assert SECRET in json.dumps(fake_llm.requests[-1])
    second = calls(client, receiver)
    assert SECRET not in json.dumps([first, second])
    assert texts(first[-1], OUTPUT) == [f"Der Wert lautet so: {LEFT_OUT}."]
    assert texts(second[-1], OUTPUT) == [f"Noch einmal: {LEFT_OUT}"]
    for attributes in (*first, *second):
        assert attributes["papaia.data_class"] == "internal"
        assert "papaia.redaction.reason" not in attributes
    assert "erika" in first[1][RESULT]
    assert SECRET not in logged(logs)


def test_tel_20_what_saw_a_suspected_credential_is_unknown(
    debugged: Factory, fake_llm: FakeLiteLLM, qdrant: FakeMcpServer, receiver: Receiver
) -> None:
    client = debugged()
    cid = _started(client)
    on(client, cid)
    qdrant.result_text = f"user;password\nerika;{SECRET}\n"
    fake_llm.queue = _search()
    _say(client, cid, "Was steht dort?")
    first = calls(client, receiver)
    fake_llm.queue = [[delta(f"Noch einmal: {SECRET}"), USAGE, "[DONE]"]]
    _say(client, cid, "Und noch einmal?")
    second = calls(client, receiver)
    assert SECRET not in json.dumps([first, second])
    assert first[1][RESULT] == first[-1][OUTPUT] == second[-1][OUTPUT] == notice(None)
    assert second[-1]["papaia.redaction.reason"] == "data_class"
    assert "Was steht dort?" in texts(second[-1], INPUT)
    # Another conversation is not touched by it.
    other = _new_conversation(client)
    on(client, other)
    fake_llm.queue = [ANSWERS]
    _say(client, other)
    assert texts(calls(client, receiver)[-1], OUTPUT) == ["Fertig."]


@pytest.mark.parametrize("debug", [True, False])
def test_tel_07_texts_are_looked_at_in_debug_alone_and_an_error_costs_the_content(
    debugged: Factory,
    fake_llm: FakeLiteLLM,
    receiver: Receiver,
    logs: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    debug: bool,
) -> None:
    def broken(*_: Any) -> None:
        raise RuntimeError(SECRET)

    monkeypatch.setattr(trace_credentials, "_text", broken)
    client = debugged()
    cid = _new_conversation(client)
    if debug:
        on(client, cid)
    fake_llm.queue = [ANSWERS]
    assert _say(client, cid, f"password: {SECRET}")[-1][0] == "turn.finished"
    (chat,) = calls(client, receiver)
    assert SECRET not in json.dumps(chat) and SECRET not in logged(logs)
    assert ("RuntimeError" in logs.text) == debug


def test_tel_20_a_value_beyond_what_a_field_takes_is_known_all_the_same() -> None:
    filler = "Ein Satz über die Lieferung. " * 5_000
    found = Credentials()
    assert certain(f"{filler}\npassword: {SECRET}\n{filler}", found) is True
    assert found.clean(f"Es ist {SECRET}.") == f"Es ist {LEFT_OUT}."


TABLE = f"user;password\nerika;{SECRET}\n"


async def test_tel_20_a_doubt_beyond_what_a_field_takes_counts_all_the_same() -> None:
    got = Transcript([], [], "r")
    got.add({"role": "user", "content": "Ein Satz. " * 10_000 + "\n" + TABLE}, "internal")
    got.add({"role": "user", "content": "Frage"}, "internal")
    await got.look()
    assert got.seen() is None
    assert SECRET not in json.dumps(content_of(ModelCall(got, got.seen(), text=["Ja."])).fields)


def test_tel_20_a_question_with_a_suspected_credential_makes_the_answer_unknown(
    debugged: Factory, fake_llm: FakeLiteLLM, receiver: Receiver
) -> None:
    client = debugged()
    cid = _new_conversation(client)
    on(client, cid)
    fake_llm.queue = [[delta(f"Gemeint ist {SECRET}"), USAGE, "[DONE]"]]
    _say(client, cid, TABLE)
    (chat,) = calls(client, receiver)
    assert SECRET not in json.dumps(chat)
    assert chat[OUTPUT] == notice(None)


def test_tel_07_a_text_that_could_not_be_looked_at_is_in_doubt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(*_: Any) -> None:
        raise RuntimeError

    monkeypatch.setattr(trace_credentials, "_text", broken)
    call = ToolCall({"q": "x"}, "r", "internal")
    assert call.judge_arguments() is None
    assert call.returned("harmlos", "internal") is None
