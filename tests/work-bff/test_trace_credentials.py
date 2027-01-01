"""Credentials in the content of the traces of debug (`work_bff.trace_credentials`).

`fixtures/credential_cases.json` is shared with the other module that records content, and is the
same there. All of it is invented."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import test_trace_content
from conftest import FakeLiteLLM, delta
from mcpfakes import FakeMcpServer, tool_call
from test_mcp import _new_conversation, _say
from test_trace_content import OWN, SEARCH, asked, calls, content_of, logged, on, texts
from test_traces import ANSWERS, DELETES, URL, USAGE, Receiver, _decide, _started, transport
from work_bff import trace_content, trace_credentials
from work_bff.db import Message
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
    whole,
)
from work_bff.trace_credentials import LEFT_OUT, Credentials, Room
from work_bff.tracing import OK, Sender, Tracer

issuer, qdrant = test_trace_content.issuer, test_trace_content.qdrant
router, services_file = test_trace_content.router, test_trace_content.services_file
mcp_client, receiver = test_trace_content.mcp_client, test_trace_content.receiver
papaia_chat, traced = test_trace_content.papaia_chat, test_trace_content.traced
debugged = test_trace_content.debugged
logs, _any_route = test_trace_content.logs, test_trace_content._any_route

FIXTURE = Path(__file__).parent / "fixtures" / "credential_cases.json"
SHARED: dict[str, Any] = json.loads(FIXTURE.read_text(encoding="utf-8"))
CASES: list[dict[str, Any]] = SHARED["cases"]
# In parts, so that no scan for credentials takes it for one.
SECRET = "-".join(("Geheim", "4711", "Nordwind"))
# Suspected, and not to be told from the rest.
DOUBT = f"Passwort:\n{SECRET}\n"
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


def test_tel_20_words_that_follow_a_name_in_a_sentence_stay() -> None:
    for word in SHARED["followers"]:
        for text in (f"Passwort {word}", f"password {word}", f"| Passwort | {word} |"):
            assert Credentials().clean(text) == text
    assert set(SHARED["followers"]) == trace_credentials._FOLLOWS


HARMLESS = [
    "Wie ändere ich mein Passwort? Die Passwort-Regeln stehen im Wiki.",
    "Bitte das Passwort zurücksetzen und danach neu anmelden.",
    "Das Passwort ist seit 2023 abgelaufen.",
    "passwort-richtlinie.pdf, token_usage.csv und secrets.md liegen im Ordner",
    "Signatur: Erika Muster, Schlüsseldienst: Muster GmbH, Pinnwand: Flur, Author: Erika",
    "Commit df32609dd62f8d593ee9a6ba297e87ea0c14820f, Vorgang 123e4567-e89b-42d3-a456-426614174000",
    '{"key": "PROJ-4711", "keyword": "Lieferung", "password_required": true, "token": null}',
    "https://example.org/reset-password?lang=de&page=2",
    "Das Passwort bitte an erika@example.org senden, es steht in v1.2 und notiz7.pdf.",
    "Mein Passwort wurde am 12.01.2027 um 14:20 gesperrt, zu 50% liegt es an mir.",
    "docker run -p 8080:80 -p8081:81 example",
    "Passwort vergessen",
    "Ich habe ein neues Passwort. Danke dafür!",
    "Passwort zurücksetzen",
    "Passwort ändern? Das Passwort funktioniert nicht.",
    "Your password must have 12 characters. Password required.",
    "Der Code 482913 ist die Artikelnummer, PIN oder TAN braucht es nicht.",
    '{"columns": ["user", "city"], "rows": [["erika", "Passau"]]}',
    "user,city\nerika,Passau",
    "The task-force-2027 and basic information about bearer bonds.",
]


@pytest.mark.parametrize("text", HARMLESS)
def test_tel_20_harmless_text_stays_as_it_is(text: str) -> None:
    assert Credentials().clean(text) == text


# Short with a special character, letters alone, digits alone, an umlaut, blanks, long.
KINDS = ["Hund12!", "Geheim1!", "Sommerregen", "482913", "Grünkohl", "rote Katze 9!", SECRET]
KINDS += ["Sehr-langes-Kennwort-" + "Abc9" * 40]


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
        "Das Passwort ist {}",
        "The password is {}",
        "bindpw {}",
        "ldap: bindpw: {}",
        "user,password,city\nerika,{},Passau",
        "| User | Password |\n|---|---|\n| erika | {} |",
        "Passwort {}",
        "Feld | Wert\nPasswort | {}",
        "Das Kennwort für das WLAN ist {}",
        "Paßwort: {}",
        "Wiederherstellungsschlüssel: {}",
        "Recovery-Codes: {}",
        "mysql -u erika -p{}",
        "sshpass -p {} ssh host",
        "docker login -u erika -p {} example.org",
        "https://hooks.slack.com/services/{}",
    ],
)
@pytest.mark.parametrize("secret", KINDS)
def test_tel_20_other_notations_hide_it_as_well(text: str, secret: str) -> None:
    """Also a short one, which is not looked for elsewhere."""
    if "{} " in text or "-p{}" in text or "://" in text:
        secret = secret.replace(" ", "-")  # no blank can stand in it there
    shown = str(Credentials().clean(text.replace("{}", secret)))
    for word in secret.split():
        assert len(word) < 3 or word not in shown


@pytest.mark.parametrize("kind", SHARED["values"])
@pytest.mark.parametrize("case", CASES, ids=lambda c: str(c["name"]))
def test_tel_20_the_cases_hold_for_every_kind_of_value(case: dict[str, Any], kind: str) -> None:
    """Short, letters alone, digits alone, with an umlaut, with blanks, long. `not_for` names those
    nobody can tell from an ordinary word there."""
    text = "".join(case["text"])
    value = SHARED["values"][kind]
    if SECRET in text and case["expect"] == "gone" and kind not in case.get("not_for", []):
        assert value not in str(Credentials().clean(text.replace(SECRET, value)))


@pytest.mark.parametrize("case", SHARED["repeated"], ids=lambda c: str(c["name"]))
def test_tel_20_an_ordinary_word_with_a_name_is_found_again_without_it(
    case: dict[str, Any],
) -> None:
    """Also where the sentence goes on behind it, so that nobody knows where the value ends."""
    found = Credentials()
    shown = [str(found.clean("".join(case[part]))) for part in ("text", "again")]
    assert all(word not in text for word in case["secret"] for text in shown)
    assert LEFT_OUT in shown[1]


@pytest.mark.parametrize(
    "case",
    [case for case in SHARED["repeated"] if case["text"][0][0] in "[{"],
    ids=lambda c: str(c["name"]),
)
def test_tel_20_a_value_in_the_arguments_of_a_tool_is_found_again(case: dict[str, Any]) -> None:
    """There they are values, not a text: a number stays one."""
    found = Credentials()
    given = json.loads("".join(case["text"]))
    given = given if isinstance(given, dict) else {"list": given}
    again = "".join(case["again"])
    call = ToolCall(given, "r", "internal", again, "internal", credentials=found)
    shown = json.dumps(content_of(call).fields, ensure_ascii=False)
    assert all(word not in shown for word in case["secret"])
    assert LEFT_OUT in content_of(call).fields[RESULT]


@pytest.mark.parametrize("case", SHARED["unharmed"], ids=lambda c: str(c["name"]))
def test_tel_20_what_is_no_credential_beside_one_stays_elsewhere(case: dict[str, Any]) -> None:
    found = Credentials()
    found.clean("".join(case["text"]))
    assert found.clean("".join(case["again"])) == "".join(case["again"])


@pytest.mark.parametrize("text", ["Cookie: sid={}==; a=b", "Authorization: Basic {}=="])
def test_tel_20_a_value_is_found_without_the_signs_that_fill_it_up(text: str) -> None:
    found = Credentials()
    found.clean(text.replace("{}", WORD))
    assert found.clean(f"Es ist {WORD}.") == f"Es ist {LEFT_OUT}."


@pytest.mark.parametrize(
    "text", ["Kennwort: {}\nEnde", "password={}, user=erika", "name: password\nvalue: {} # alt"]
)
def test_tel_20_the_rest_of_the_sentence_is_still_shown(text: str) -> None:
    found = Credentials()
    assert WORD not in str(found.clean(text.replace("{}", WORD)))
    assert found.clean(f"Gern, ich nehme {WORD} dafür.") == f"Gern, ich nehme {LEFT_OUT} dafür."


def test_tel_20_ordinary_texts_lose_no_word_elsewhere() -> None:
    found = Credentials()
    for text in HARMLESS:
        found.clean(text)
    assert not found._forms


WORD, DIGITS = "".join(("sonnen", "blume")), "".join(("4829", "1573"))


@pytest.mark.parametrize("value", [WORD, DIGITS])
@pytest.mark.parametrize(
    "text",
    [
        "Cookie: sid={}; lang=de",
        "Cookie: lang=de; sid={}",
        "Cookie: lang=de; a=1; sid={}; b=2",
        "Cookie: {}",
        "Cookie: {}; lang=de",
        "Authorization: {}, realm=lieferung",
        'Set-Cookie: sid="{}"; Path=/; Max-Age=3600; SameSite=Strict',
        "Set-Cookie: sid={}; Expires=Wed, 06 Jan 2027 10:00:00 GMT",
        "curl -H 'Cookie: sid={}' https://example.org/?page=lieferung",
        "Authorization: Bearer {}",
        "Authorization: Basic {}",
        "Authorization: ApiKey {}",
        "Authorization: {}",
        "Proxy-Authorization: Token token={}, realm=lieferung",
        'Authorization: Digest username="erika", realm="lieferung", response="{}"',
        '{"cookie": "lang=de; sid={}"}',
        '{"headers": {"Authorization": "Bearer {}"}}',
        '{"headers": {"set-cookie": ["a=1; Path=/", "sid={}; Path=/"]}}',
        '["Set-Cookie", "sid={}; Path=/"]',
        '{"name": "Cookie", "value": "lang=de; sid={}"}',
        '{"columns": ["user", "cookie"], "rows": [["erika", "lang=de; sid={}"]]}',
        "- name: Cookie\n  value: lang=de; sid={}",
        "<cookie>lang=de; sid={}</cookie>",
    ],
)
def test_tel_20_each_value_of_a_header_is_found_again_without_it(text: str, value: str) -> None:
    found = Credentials()
    assert value not in str(found.clean(text.replace("{}", value)))
    assert found.clean(f"Gern, ich nehme {value} dafür.") == f"Gern, ich nehme {LEFT_OUT} dafür."
    harmless = "Strict, lieferung, erika, 3600, 10:00:00 und ApiKey bleiben."
    assert found.clean(harmless) == harmless


def test_tel_20_what_looks_like_one_behind_the_value_of_a_header_is_found_again() -> None:
    found = Credentials()
    found.clean(f"Cookie: sid=abc sonst {SECRET}")
    assert found.clean(f"Es ist {SECRET}.") == f"Es ist {LEFT_OUT}."


@pytest.mark.parametrize(
    "text",
    [
        '{"rawHeaders": ["Host", "example.org", "Cookie", "sid={}; lang=de"]}',
        '{"rawHeaders": ["Host", "example.org", "X-Api-Key", "{}"]}',
        '{"headers": ["Authorization", "Bearer {}"]}',
        '{"args": ["run", "--password", "{}", "--verbose"]}',
        '{"required": ["--password", "{}"]}',
        '{"data": {"rawHeaders": ["Cookie", "sid={}"]}, "rows": [["a", "b"]]}',
        '{"headers": ["Cookie", "sid={}"], "rows": [["a", "b"]]}',
        '[["Cookie", "sid={}"], ["Host", "example.org"]]',
        '[["password", "{}"], ["user", "erika"]]',
        '{"headers": [["Cookie", "sid={}"], ["Host", "example.org"]]}',
        '{"users": [{"name": "token-service", "password": "{}"}]}',
        '{"fields": [{"name": "password", "default": "{}"}]}',
    ],
)
def test_tel_20_a_value_that_follows_its_name_in_a_list_is_left_out(text: str) -> None:
    """In an object as well, where such a list could also name the columns of a table."""
    found = Credentials()
    assert WORD not in str(found.clean(text.replace("{}", WORD)))
    assert found.clean(f"Es ist {WORD}.") == f"Es ist {LEFT_OUT}."
    assert SECRET not in str(Credentials().clean(text.replace("{}", SECRET)))


@pytest.mark.parametrize(
    "text",
    [
        '{"required": ["user", "password", "email"]}',
        '{"columns": ["user", "password", "last login"]}',
        '{"headers": ["user", "password", "city"], "rows": [["erika", null, "Passau"]]}',
        '{"fields": [{"name": "password", "type": "text"}, {"name": "city", "type": "text"}]}',
    ],
)
def test_tel_20_the_names_of_columns_and_fields_stay(text: str) -> None:
    assert Credentials().clean(text) == text


def test_tel_20_a_header_with_too_many_values_leaves_later_texts_in_doubt() -> None:
    found = Credentials()
    found.clean("Cookie: " + "; ".join(f"c{n}=wert-{n:05d}" for n in range(1_000)))
    assert found.clean("Gern, ich nehme wert-00999 dafür.") is None


def test_tel_20_a_header_hides_no_word_of_its_own_elsewhere() -> None:
    found = Credentials()
    found.clean(f"Authorization: Bearer {SECRET}\nCookie: session={SECRET}; Path=/")
    found.clean(json.dumps({"authorization": f"Bearer {SECRET}", "cookie": f"session={SECRET}"}))
    found.clean(json.dumps({"authorization": f"Negotiate {SECRET}", "auth": f"Digest {SECRET}"}))
    harmless = "The bearer of this session, a Bearer token. Negotiate the Digest."
    assert found.clean(harmless) == harmless


def test_tel_20_a_value_at_the_start_goes_to_the_end_of_its_line() -> None:
    cleaned = Credentials().clean("password: drei Worte 4711\nport: 5432")
    assert cleaned == f"password: {LEFT_OUT}\nport: 5432"


TABLES = [
    '{"columns": ["user", "password"], "rows": [["erika", "%s"], ["max", "%s"]]}',
    '{"headers": ["user", "password"], "data": [["erika", "%s"]]}',
    '{"fields": [{"name": "user"}, {"name": "password"}], "rows": [["erika", "%s"]]}',
    '{"schema": {"columns": ["user", "password"]}, "rows": [["erika", "%s"]]}',
    '{"columns": ["user", "password"], "result": {"rows": [["erika", "%s"]]}}',
    '[["user", "password"], ["erika", "%s"]]',
    "user,password\nerika,%s\nmax,%s",
    "user;password;city\nerika;%s;Passau",
    "user\tpassword\nerika\t%s",
    "| user | password |\n|---|:---:|\n| erika | %s |\n| max | %s |\n\nDanach",
    'Ergebnis: [["user", "password"], ["erika", "%s"]] gefunden',
]


@pytest.mark.parametrize("framed", ["%s", "<<<TOOL-RESULT-1>>> DB\n%s\n<<<END-TOOL-RESULT-1>>>"])
@pytest.mark.parametrize("secret", ["Hund12!", "Sommerregen", "4711", SECRET])
@pytest.mark.parametrize("table", TABLES)
def test_tel_20_a_column_of_credentials_is_left_out(table: str, secret: str, framed: str) -> None:
    """As tools for databases answer, also between the marks of a result."""
    shown = Credentials().clean(framed.replace("%s", table.replace("%s", secret)))
    assert shown is not None
    assert secret not in shown
    for word in ("erika", "password", "user"):
        assert word in shown


def test_tel_20_a_table_that_is_cut_off_is_in_doubt() -> None:
    cut = f'{{"columns": ["user", "password"], "rows": [["e", "{SECRET}'
    assert Credentials().clean(cut) is None


@pytest.mark.parametrize("shift", range(-60, 61, 3))
def test_tel_20_a_value_on_an_edge_between_two_pieces_is_found(shift: int) -> None:
    for edge in (trace_credentials._PIECE, 2 * trace_credentials._PIECE - 400):
        start = ("Wort " * edge)[: edge + shift - 20]
        found = Credentials()
        assert found.look(f"{start}\npassword: {SECRET}\n" + "Wort " * 9_000)
        assert found.clean(f"Es ist {SECRET}") == f"Es ist {LEFT_OUT}"


@pytest.mark.parametrize(
    ("text", "secret"),
    [
        ("https://x.webhook.office.com/webhookb2/abc@def/IncomingWebhook/{}/1", "a1b2c3d4"),
        ("https://api.telegram.org/bot123456:{}/sendMessage", "AAErfunden"),
        ("Ihr Einmalcode lautet {}.", "482913"),
        ("Ihr Bestätigungscode: {}", "4829"),
        ("Your verification code is {}", "482 913"),
        ("PIN {}", "4821"),
        ("2FA-Code: {}", "483920"),
        ("MFA code {}", "483920"),
        ('Digest username="erika", nonce="{}", response="{}"', "0cc175b9c0f1b6a8"),
    ],
)
def test_tel_20_secret_addresses_and_codes(text: str, secret: str) -> None:
    assert secret not in str(Credentials().clean(text.replace("{}", secret)))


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


def test_tel_07_attempts_to_read_json_are_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    attempts = 0
    decode = json.JSONDecoder.raw_decode

    def counted(self: json.JSONDecoder, text: str, at: int = 0) -> Any:
        nonlocal attempts
        attempts += 1
        return decode(self, text, at)

    monkeypatch.setattr(json.JSONDecoder, "raw_decode", counted)
    found = Credentials()
    assert found.clean("Text " + '[{"' * 21_800) is None
    assert attempts < 1_000
    # A few of them change nothing.
    table = json.dumps([["user", "password"], ["erika", SECRET]])
    shown = found.clean('siehe ["a und {"b ' * 20 + table)
    assert shown is not None and SECRET not in shown and "erika" in shown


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
    """In the same answer and in the next one. The class of the first stays, so the rest of it
    shows; as history it is of an unknown class, because what names the credential may no longer go
    along then. The model gets everything as it is."""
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
    assert second[-1][OUTPUT] == notice(None)
    assert texts(second[-1], INPUT)[-1] == "Und noch einmal?"
    for attributes in first:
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
    qdrant.result_text = DOUBT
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


async def test_tel_20_a_value_beyond_what_a_field_takes_is_known_all_the_same() -> None:
    filler = "Ein Satz über die Lieferung. " * 5_000
    found = Credentials()
    assert await certain(f"{filler}\npassword: {SECRET}\n{filler}", found) is True
    assert found.clean(f"Es ist {SECRET}.") == f"Es ist {LEFT_OUT}."


async def test_tel_20_a_doubt_beyond_what_a_field_takes_counts_all_the_same() -> None:
    got = Transcript([], [], "r")
    got.add({"role": "user", "content": "Ein Satz. " * 10_000 + "\n" + DOUBT}, "internal")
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
    _say(client, cid, DOUBT)
    (chat,) = calls(client, receiver)
    assert SECRET not in json.dumps(chat)
    assert chat[OUTPUT] == notice(None)


def test_tel_07_a_text_that_could_not_be_looked_at_is_in_doubt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(*_: Any) -> None:
        raise RuntimeError

    monkeypatch.setattr(trace_credentials, "_text", broken)
    call = ToolCall({"q": "x"}, "r", "internal", "harmlos", "internal")
    assert call.content(OWN) is None or "harmlos" not in str(call.content(OWN))
    assert list(trace_content._looked("harmlos", Credentials())) == [False]


def test_tel_20_a_credential_named_later_is_left_out_of_the_earlier_call(
    debugged: Factory, fake_llm: FakeLiteLLM, qdrant: FakeMcpServer, receiver: Receiver
) -> None:
    """The question holds it without a name, the tool names it afterwards."""
    client = debugged()
    cid = _started(client)
    on(client, cid)
    qdrant.result_text = json.dumps({"password": SECRET})
    fake_llm.queue = _search()
    _say(client, cid, f"Wozu gehört {SECRET} ?")
    found = calls(client, receiver)
    assert len(found) == 3
    assert SECRET not in json.dumps(found)
    assert texts(found[0], INPUT)[-1] == f"Wozu gehört {LEFT_OUT} ?"


def test_tel_20_behind_an_ordinary_word_what_looks_like_one_replaces_the_text() -> None:
    assert Credentials().clean("Das Passwort bitte Hund12! nehmen") is None


def test_tel_20_a_result_may_repeat_what_is_suspected_in_its_arguments() -> None:
    found = content_of(ToolCall({"q": DOUBT}, "r", "internal", f"Echo {SECRET}", "internal"))
    assert SECRET not in json.dumps(found.fields)
    assert found.fields[RESULT] == notice(None)


async def test_tel_20_a_suspected_argument_leaves_the_result_without_a_class() -> None:
    got = Transcript([], [], "r")
    call = {"id": "c", "function": {"name": "x", "arguments": DOUBT}}
    got.add({"role": "assistant", "content": None, "tool_calls": [call]}, "internal")
    got.add({"role": "tool", "tool_call_id": "c", "content": f"Echo {SECRET}"}, "internal")
    got.add({"role": "user", "content": "Danke"}, "internal")
    await got.look()
    assert [mark[0].origin.data_class for mark in got.marks] == [None, None, "internal"]


def test_tel_20_the_last_answer_names_what_the_first_call_held(
    debugged: Factory, fake_llm: FakeLiteLLM, receiver: Receiver
) -> None:
    client = debugged()
    cid = _started(client)
    on(client, cid)
    search = [tool_call(SEARCH, {"q": "Zugang"}), USAGE, "[DONE]"]
    fake_llm.queue = [search, [delta(f"password: {SECRET}"), USAGE, "[DONE]"]]
    _say(client, cid, f"Wozu gehört {SECRET} ?")
    found = calls(client, receiver)
    assert len(found) == 3 and SECRET not in json.dumps(found)


NAMED = f'{{"password": "{SECRET}"}}'
LONG = "Ein Satz über die Lieferung.\n" * 6_000


@pytest.mark.parametrize(
    "history",
    [
        [("user", NAMED), *[("user", "x")] * 400],
        [("user", NAMED), *[("user", LONG)] * 3],
        [("user", f"{LONG}{NAMED}")],
        [("tool", f"{LONG}{NAMED}")],
        [("tool", f"{LONG}{NAMED}\n{LONG}"), ("user", LONG), ("user", LONG)],
    ],
    ids=["401 messages back", "behind the limit", "long question", "long result", "both"],
)
async def test_tel_20_a_credential_in_what_is_not_shown_is_known_all_the_same(
    history: list[tuple[str, str]],
) -> None:
    """The bounds say what is recorded as text, never what is looked through."""
    got = Transcript([], [], "r")
    for role, content in history:
        got.add({"role": role, "tool_call_id": "c", "content": content}, "internal")
    await got.look()
    assert got.seen() == "internal"
    call = ModelCall(got, got.seen(), text=[f"Es ist {SECRET}, gern."])
    fields = content_of(call).fields
    assert SECRET not in json.dumps(fields)
    assert f"Es ist {LEFT_OUT}, gern." in fields[OUTPUT]


async def test_tel_20_what_can_no_longer_be_looked_through_makes_the_answer_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(trace_content, "MOST_LOOKED", len(LONG))
    got = Transcript([], [], "r")
    for content in ("kurz", LONG, NAMED):
        got.add({"role": "user", "content": content}, "internal")
    await got.look()
    assert got.seen() is None
    call = ModelCall(got, got.seen(), text=[f"Es ist {SECRET}"])
    assert content_of(call).fields[OUTPUT] == notice(None)


# --- what stays in the history without its name ------------------------------------------------


def _classes(client: TestClient) -> list[str | None]:
    async def read() -> list[str | None]:
        async with client.app.state.work.db.sessionmaker() as db:  # type: ignore[attr-defined]
            return list(await db.scalars(select(Message.data_class).order_by(Message.created_at)))

    return client.portal.call(read)  # type: ignore[union-attr,no-any-return]


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("way", ["stays", "too long", "pushed out", "question gone", "no tools"])
def test_tel_20_an_answer_that_repeats_a_credential_is_hidden_as_history(
    debugged: Factory,
    fake_llm: FakeLiteLLM,
    qdrant: FakeMcpServer,
    receiver: Receiver,
    logs: pytest.LogCaptureFixture,
    tmp_path: Path,
    way: str,
    restart: bool,
) -> None:
    """Whether what named it still goes along or not, also after a restart."""
    settings: dict[str, Any] = {"database_url": f"sqlite+aiosqlite:///{tmp_path / 'history.db'}"}
    if way in ("too long", "pushed out"):
        settings |= {"mcp_result_chars": 300, "context_result_chars": 300}
    if way == "question gone":
        settings["context_char_budget"] = 160
    client = debugged(**settings)
    cid = _started(client)
    on(client, cid)
    named = json.dumps({"password": SECRET})
    repeats = [delta(f"Es lautet so: {SECRET}"), USAGE, "[DONE]"]
    search = [tool_call(SEARCH, {"q": "Zugang"}), USAGE, "[DONE]"]
    if way == "question gone":
        fake_llm.queue = [ANSWERS, repeats]
        _say(client, cid, f"{named} {'x' * (125 - len(named))}")
        calls(client, receiver)
        _say(client, cid, "Wie lautet es?")
    else:
        qdrant.result_text = named + (" Ende" * 70 if way == "too long" else "")
        fake_llm.queue = [search, repeats]
        _say(client, cid)
    first = calls(client, receiver)
    assert SECRET not in json.dumps(first) and LEFT_OUT in json.dumps(first)
    assert _classes(client)[-1] == "unknown"
    gateway = fake_llm.classes[-1]
    if way == "pushed out":
        qdrant.result_text = "Anderes " * 36
        fake_llm.queue = [[tool_call(SEARCH, {"q": "a"}, "call_2"), USAGE, "[DONE]"], ANSWERS]
        _say(client, cid, "Und sonst?")
        calls(client, receiver)
    if way == "no tools":
        for entry in fake_llm.model_info:
            entry["model_info"]["supports_function_calling"] = False
    if restart or way == "no tools":
        client = debugged(**settings)
    fake_llm.queue = [repeats]
    _say(client, cid, "Noch einmal?")
    asked_with = json.dumps(fake_llm.requests[-1]["messages"])
    assert SECRET in asked_with, "the model got it"
    assert ("password" in asked_with.replace("passwords", "")) == (way == "stays")
    second = calls(client, receiver)
    assert SECRET not in json.dumps(second)
    assert second[-1][OUTPUT] == notice(None)
    assert texts(second[-1], INPUT)[-1] == "Noch einmal?"
    # The class the model gateway is asked with does not follow from it.
    assert fake_llm.classes[-1] == gateway == "internal"
    assert SECRET not in logged(logs)
    # Another conversation is as before.
    other = _new_conversation(client)
    on(client, other)
    fake_llm.queue = [ANSWERS]
    _say(client, other)
    assert texts(calls(client, receiver)[-1], OUTPUT) == ["Fertig."]


@pytest.mark.parametrize("where", ["question", "result"])
@pytest.mark.parametrize("text", ["Kennwort: {}", "Das Passwort lautet {} und gilt ab morgen"])
def test_tel_20_an_answer_repeats_an_ordinary_word_that_was_named(
    debugged: Factory,
    fake_llm: FakeLiteLLM,
    qdrant: FakeMcpServer,
    receiver: Receiver,
    where: str,
    text: str,
) -> None:
    client = debugged()
    cid = _started(client)
    on(client, cid)
    repeats = [delta(f"Gern, ich nehme {WORD} dafür."), USAGE, "[DONE]"]
    search = [tool_call(SEARCH, {"q": "Zugang"}), USAGE, "[DONE]"]
    fake_llm.queue = [search, repeats]
    qdrant.result_text = text.replace("{}", WORD) if where == "result" else "nichts"
    _say(client, cid, text.replace("{}", WORD) if where == "question" else "Such danach")
    found = calls(client, receiver)
    assert WORD not in json.dumps(found)
    assert texts(found[-1], OUTPUT) == [f"Gern, ich nehme {LEFT_OUT} dafür."]


def test_tel_20_a_credential_named_in_a_later_answer_hides_the_earlier_messages(
    debugged: Factory, fake_llm: FakeLiteLLM, qdrant: FakeMcpServer, receiver: Receiver
) -> None:
    client = debugged()
    cid = _started(client)
    on(client, cid)
    fake_llm.queue = [[delta(f"Gemeint ist {SECRET}"), USAGE, "[DONE]"]]
    _say(client, cid, f"Wozu gehört {SECRET} ?")
    assert _classes(client) == ["internal", "internal"]
    qdrant.result_text = json.dumps({"password": SECRET})
    fake_llm.queue = [[tool_call(SEARCH, {"q": "Zugang"}), USAGE, "[DONE]"], ANSWERS]
    _say(client, cid, "Such danach")
    assert _classes(client)[:2] == ["unknown", "unknown"]
    assert _classes(client)[2:] == ["internal", "internal"]


@pytest.mark.parametrize("restart", [False, True])
def test_tel_20_a_credential_named_after_a_decision_hides_the_answer_that_waited(
    debugged: Factory,
    fake_llm: FakeLiteLLM,
    qdrant: FakeMcpServer,
    receiver: Receiver,
    tmp_path: Path,
    restart: bool,
) -> None:
    settings = {"database_url": f"sqlite+aiosqlite:///{tmp_path / 'decided.db'}"}
    client = debugged(**settings)
    cid = _started(client)
    on(client, cid)
    fake_llm.queue = [[delta(f"Ich nehme {SECRET}."), *DELETES], ANSWERS, ANSWERS]
    events = _say(client, cid, "Lösche es")
    if restart:
        client = debugged(**settings)
    qdrant.result_text = json.dumps({"password": SECRET})
    _decide(client, cid, events, "confirm")
    assert _classes(client) == ["internal", "unknown", "internal"]
    calls(client, receiver)
    _say(client, cid, "Danke")
    last = calls(client, receiver)[-1]
    assert SECRET not in json.dumps(last) and last[OUTPUT] == notice(None)


@pytest.mark.parametrize("before", [True, False], ids=["debug before", "never a receiver"])
def test_tel_20_without_a_receiver_no_class_is_written_for_a_credential(
    debugged: Factory, fake_llm: FakeLiteLLM, qdrant: FakeMcpServer, tmp_path: Path, before: bool
) -> None:
    """Nothing changes without one: neither for new messages nor for those from before."""
    settings = {"database_url": f"sqlite+aiosqlite:///{tmp_path / 'without.db'}"}
    client = debugged(**settings, **({} if before else {"traces_url": ""}))
    cid = _started(client)
    if before:
        on(client, cid)
    fake_llm.queue = [[delta(f"Gemeint ist {SECRET}"), USAGE, "[DONE]"]]
    _say(client, cid, f"Wozu gehört {SECRET} ?")
    kept = ["internal", "internal"] if before else [None, None]
    assert _classes(client) == kept
    client = debugged(**settings, traces_url="")
    qdrant.result_text = json.dumps({"password": SECRET})
    fake_llm.queue = [
        [tool_call(SEARCH, {"q": "Zugang"}), USAGE, "[DONE]"],
        [delta(f"Es lautet so: {SECRET}"), USAGE, "[DONE]"],
    ]
    assert _say(client, cid, "Such danach")[-1][0] == "turn.finished"
    assert _classes(client) == [*kept, None, None]


def test_tel_20_a_text_that_names_its_credential_itself_stays_as_it_is(
    debugged: Factory, fake_llm: FakeLiteLLM, receiver: Receiver
) -> None:
    """It is found again in it, whatever else goes along."""
    client = debugged()
    cid = _started(client)
    on(client, cid)
    fake_llm.queue = [[delta(f"password: {SECRET}\nAlso {SECRET}."), USAGE, "[DONE]"], ANSWERS]
    _say(client, cid)
    _say(client, cid, "Danke")
    assert _classes(client) == ["internal"] * 4
    last = calls(client, receiver)[-1]
    assert texts(last, OUTPUT) == ["Fertig."] and SECRET not in json.dumps(last)


async def test_tel_07_what_could_not_be_looked_at_counts_as_repeating_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(*_: Any) -> None:
        raise RuntimeError

    monkeypatch.setattr(Credentials, "relies", broken)
    got = Transcript([], [], "r", own="answer")
    got.add({"role": "assistant", "content": "harmlos"}, "internal")
    assert await got.relying("harmlos") == {"answer"}


# Every place where the texts of an answer are looked through or made ready, and whether all of its
# texts are replaced then: the last two come after their spans were made.
PLACES_OF_ERRORS: list[tuple[Any, str, bool]] = [
    (trace_credentials, "_text", True),
    (trace_credentials, "_forms", True),
    (Credentials, "_take", True),
    (Credentials, "_keep", True),
    (Credentials, "reads", True),
    (Credentials, "pieces", True),
    (Credentials, "clean", True),
    (trace_content, "_start_of", True),
    (trace_content, "_looked", True),
    (trace_content, "certain", True),
    (trace_content, "_pieces", True),
    (trace_content, "_content", True),
    (Transcript, "_judged", True),
    (ModelCall, "_written", True),
    (ToolCall, "_given", True),
    (trace_content, "_clean", True),
    (trace_content, "_fitted", True),
    (ModelCall, "content", True),
    (ToolCall, "content", False),
    (Credentials, "relies", False),
    (Transcript, "_relying", False),
]


@pytest.mark.parametrize(
    ("owner", "name", "hidden"), PLACES_OF_ERRORS, ids=lambda v: v if isinstance(v, str) else ""
)
def test_tel_07_an_error_in_any_look_leaves_the_answer_as_it_is(
    debugged: Factory,
    fake_llm: FakeLiteLLM,
    qdrant: FakeMcpServer,
    receiver: Receiver,
    logs: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    owner: Any,
    name: str,
    hidden: bool,
) -> None:
    """What the person gets, what is stored and what is measured stay; the trace shows no text that
    was not looked through, and every message of the answer is kept as of an unknown class."""

    def broken(*_: Any, **__: Any) -> None:
        raise RuntimeError(SECRET)

    client = debugged()
    cid = _started(client)
    on(client, cid)
    _say(client, cid, "Vorher")
    calls(client, receiver)
    assert set(_classes(client)) == {"internal"}
    monkeypatch.setattr(owner, name, broken)
    logs.clear()
    filler = " Ende" * 20_000 if name == "pieces" else ""
    qdrant.result_text = json.dumps({"password": SECRET}) + filler
    search = [tool_call(SEARCH, {"q": "Zugang"}), USAGE, "[DONE]"]
    fake_llm.queue = [search, [delta(f"Es ist {SECRET}."), USAGE, "[DONE]"]]
    events = _say(client, cid, "Such danach")
    assert events[-1][0] == "turn.finished"
    kept = client.get(f"/api/v1/conversations/{cid}").json()["messages"][-1]
    assert (kept["content"], kept["status"]) == (f"Es ist {SECRET}.", "complete")
    assert set(_classes(client)) == {"unknown"}
    assert set(fake_llm.classes) == {"internal"}
    found = calls(client, receiver)
    assert len(found) == 3 and _held(client) == 0
    assert [a.get("gen_ai.usage.input_tokens") for a in found].count(321) == 2
    assert SECRET not in json.dumps(found) and SECRET not in logged(logs)
    shown = {a[key] for a in found for key in (INPUT, OUTPUT, ARGUMENTS, RESULT) if key in a}
    assert notice(None) in shown or not hidden
    assert logs.text.count("recorded without its texts: RuntimeError") == 1


# --- what the answers under way hold together --------------------------------------------------


def _texts(number: int) -> Iterator[str]:
    return (f"{n} " + "Ein Satz über die Lieferung. " * 300 for n in range(number))


def _size(number: int) -> int:
    return sum(sys.getsizeof(text) for text in _texts(number))


def test_tel_07_a_long_answer_does_not_take_debug_from_the_others(
    monkeypatch: pytest.MonkeyPatch, logs: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(trace_credentials, "MOST_BYTES_OF_ONE", _size(10))
    room = Room()
    long, other = Credentials(room), Credentials(room)
    assert [long.clean(text) is not None for text in _texts(12)] == [True] * 10 + [False] * 2
    assert long.clean("kurz genug") is None and not long.look("kurz genug")
    assert other.clean("kurz genug") == "kurz genug"
    assert room.held == sys.getsizeof("kurz genug")
    assert logs.text.count("without its texts: it is too long") == 1
    assert "Lieferung" not in logged(logs)


def test_tel_07_all_answers_together_are_bounded_and_give_back_what_they_held(
    monkeypatch: pytest.MonkeyPatch, logs: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(trace_credentials, "MOST_BYTES", _size(10))
    room = Room()
    first, late = Credentials(room), Credentials(room)
    for text in _texts(10):
        assert first.clean(text) == text
    assert late.clean("x" * 100) is None
    assert logs.text.count("without its texts: too many run at once") == 1
    first.close()
    assert room.held == 0
    given_up = Credentials(room)
    assert given_up.clean("x" * 100) == "x" * 100
    del given_up
    assert room.held == 0


def _held(client: TestClient) -> int:
    return int(client.app.state.work.tracer.room.held)  # type: ignore[attr-defined]


def test_tel_07_an_answer_that_waits_or_has_ended_holds_nothing(
    debugged: Factory, fake_llm: FakeLiteLLM, receiver: Receiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its content has left by then; only its request in work-db waits for the person."""
    highest = 0
    take = Credentials._take

    def watched(self: Credentials, text: str) -> bool:
        nonlocal highest
        found = take(self, text)
        highest = max(highest, self.room.held)
        return found

    monkeypatch.setattr(Credentials, "_take", watched)
    client = debugged()
    cid = _started(client)
    on(client, cid)
    fake_llm.queue = [DELETES, ANSWERS]
    events = _say(client, cid)
    assert highest > 0 and _held(client) == 0
    (chat,) = calls(client, receiver)
    assert texts(chat, INPUT)[-1] == "Suche"
    _decide(client, cid, events, "confirm")
    assert _held(client) == 0
    fake_llm.status = 500
    _say(client, cid)
    assert _held(client) == 0


def test_tel_07_an_answer_without_room_keeps_its_measurements(
    debugged: Factory, fake_llm: FakeLiteLLM, receiver: Receiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(trace_credentials, "MOST_BYTES_OF_ONE", 100)
    client = debugged()
    cid = _started(client)
    on(client, cid)
    fake_llm.queue = _search()
    assert _say(client, cid)[-1][0] == "turn.finished"
    found = calls(client, receiver)
    assert len(found) == 3 and _held(client) == 0
    for attributes in found:
        assert attributes["papaia.redaction.reason"] == "data_class"
        for key in (INPUT, OUTPUT, ARGUMENTS, RESULT):
            assert attributes.get(key, notice(None)) == notice(None)
    assert found[0]["gen_ai.usage.input_tokens"] == 321
    # A credential in them without its name could not be found: none counts as known any more.
    assert set(_classes(client)) == {"unknown"}


async def test_tel_07_with_too_much_to_look_through_no_message_counts_as_known(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def said() -> Transcript:
        got = Transcript([{"role": "user", "content": "Hallo"}], [whole("internal")], "r", ["one"])
        got.own = "answer"
        return got

    got = said()
    await got.look()
    assert await got.relying("Ja.") == set()
    many = said()
    many.credentials.look("Cookie: " + "; ".join(f"c{n}=wert-{n:05d}" for n in range(1_000)))
    assert await many.relying("Ja.") == {"one", "answer"}
    monkeypatch.setattr(trace_content, "MOST_LOOKED", 3)
    long = said()
    await long.look()
    assert await long.relying("Ja.") == {"one", "answer"}


@pytest.mark.parametrize("debug", [True, False])
async def test_tel_02_only_content_waits_for_the_end_of_an_answer(debug: bool) -> None:
    """Without debug each call is on its way when it ends, as ever: a crash costs the one that was
    going on. In debug those with content come with the end."""
    receiver = Receiver()
    tracer = Tracer(Sender(URL, transport=transport(receiver)), lambda: ["m"])
    tracer.releases["r"] = OWN
    trace = tracer.start()
    trace.debug_id = "r" if debug else ""
    trace.release()
    call = trace.chat("m")
    call.says(asked(("user", "Frage")))
    call.end(OK)
    assert tracer.sender is not None
    await tracer.sender.flush()
    assert len(receiver.requests) == (0 if debug else 1)
    trace.end(OK)
    await tracer.aclose()
    assert [s["name"] for s in receiver.spans()] == ["work.turn", "chat"]
