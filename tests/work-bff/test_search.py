"""The search over the own conversations (`POST /api/v1/conversations/search`) and the list
read page by page, on SQLite and, where `WORK_TEST_POSTGRES_URL` is set, on PostgreSQL."""

from __future__ import annotations

import base64
import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, text

from conftest import assert_envelope, read_events
from work_bff import search
from work_bff.db import (
    Analysis,
    Conversation,
    Database,
    MailAccount,
    MailConversation,
    Message,
    new_id,
    utcnow,
)
from work_bff.migrations import MIGRATIONS, m0003_add_conversation_search
from work_bff.state import AppState

ME = "dev-user"
MOMENT = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)


def _sign_in(client: TestClient) -> TestClient:
    client.get("/auth/login", follow_redirects=False)
    client.headers["X-CSRF-Token"] = client.get("/api/v1/me").json()["csrf_token"]
    return client


@pytest.fixture(params=["sqlite", "postgresql"])
def engine(request: pytest.FixtureRequest) -> str:
    name: str = request.param
    return name


@pytest.fixture(
    params=[
        # Every conversation is among the newest.
        {},
        # All but one are older ones, picked with the indexes.
        {"NEWEST": 1},
        # The indexes hold too many to be of use: the rows are tested.
        {"NEWEST": 1, "RARE_ROWS": 1, "WORD_ROWS": 1},
    ],
    ids=["newest", "older", "older-rows"],
)
def reach(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """The ways the search takes through a history, on data as small as a test's."""
    for name, value in request.param.items():
        monkeypatch.setattr(search, name, value)


@pytest.fixture
def work(
    engine: str, request: pytest.FixtureRequest, make_client: Callable[..., TestClient]
) -> TestClient:
    """The signed-in person on the engine under test."""
    if engine == "sqlite":
        return _sign_in(make_client())
    url: str = request.getfixturevalue("postgres_url")
    return _sign_in(make_client(database_url=url, raise_server_exceptions=False))


@pytest.fixture
def postgres(postgres_url: str, make_client: Callable[..., TestClient]) -> TestClient:
    return _sign_in(make_client(database_url=postgres_url))


def _state(client: TestClient) -> AppState:
    state: AppState = client.app.state.work
    return state


def _store(client: TestClient, *rows: Any) -> None:
    async def store() -> None:
        async with _state(client).db.sessionmaker() as db:
            for row in rows:
                db.add(row)
                await db.flush()
            await db.commit()

    client.portal.call(store)


def _add(
    client: TestClient, *contents: str, title: str = "", owner: str = ME, minutes: int = 0
) -> Conversation:
    """A conversation changed `minutes` after `MOMENT`, its messages in turns of the person and
    the answer."""
    at = MOMENT + timedelta(minutes=minutes)
    conversation = Conversation(owner=owner, title=title, created_at=at, updated_at=at)
    conversation.messages = [
        Message(position=n, role="user" if n % 2 == 0 else "assistant", content=content)
        for n, content in enumerate(contents)
    ]
    _store(client, conversation)
    return conversation


def _wide_text() -> str:
    """Nearly 100,000 characters of hyphenated words of a three-byte script that German and
    English each stem their own way: their word forms together do not fit into one tsvector."""

    def word(n: int) -> str:
        return chr(0x4E00 + n // 1000) + chr(0x5000 + n % 1000) + "\u00fc"

    return " ".join(f"{word(2 * n)}-{word(2 * n + 1)}" for n in range(12_400))


def _find(client: TestClient, query: str, **body: Any) -> dict[str, Any]:
    response = client.post("/api/v1/conversations/search", json={"query": query, **body})
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()
    return found


def _ids(found: dict[str, Any]) -> list[str]:
    return [item["id"] for item in found["items"]]


def _marked(item: dict[str, Any]) -> list[str]:
    return [part["text"] for part in item["snippet"] if part["match"]]


def _plain(item: dict[str, Any]) -> str:
    return "".join(part["text"] for part in item["snippet"])


def test_terms_of_a_query() -> None:
    query = '  "Rechnung" rechnung, C++ 12.5 (RE-2026)\x00 \ud800 '
    assert search.parse_terms(query) == ["Rechnung", "C++", "12.5", "RE-2026"]
    assert len(search.parse_terms(" ".join(f"t{n}" for n in range(20)))) == search.MAX_TERMS
    assert search.parse_terms("?! () \u201e\u201c") == []


@pytest.mark.usefixtures("reach")
def test_a_word_from_an_old_conversation_is_found_at_its_place(work: TestClient) -> None:
    filler = "Ein Satz ohne Belang. " * 30
    old = _add(
        work,
        "Was wurde gestern gespielt?",
        "Ein langer Bericht folgt.",
        "Und weiter?",
        f"{filler}Gespielt wurde die Zauberflöte im kleinen Saal.\n\n{filler}",
        "Danke.",
        title="Gestern",
    )
    for n in range(3):
        _add(work, "Etwas ganz anderes", minutes=10 + n)

    found = _find(work, "zauberflöte")

    assert _ids(found) == [old.id]
    hit = found["items"][0]
    assert hit["title"] == "Gestern"
    assert hit["message_id"] == old.messages[3].id
    assert hit["role"] == "assistant"
    assert _marked(hit) == ["Zauberflöte"]
    # A piece around the place, on one line, not the whole message.
    assert "Gespielt wurde die Zauberflöte im kleinen Saal." in _plain(hit)
    assert _plain(hit).startswith("… ") and _plain(hit).endswith(" …")
    assert "\n" not in _plain(hit) and len(_plain(hit)) < 260
    assert found["next_page_token"] is None


def test_the_snippet_is_the_stored_text_not_markup(work: TestClient) -> None:
    _add(work, "<img src=x onerror=alert(1)> **Stichwort** &amp;")
    hit = _find(work, "Stichwort")["items"][0]
    assert _plain(hit) == "<img src=x onerror=alert(1)> **Stichwort** &amp;"


@pytest.mark.usefixtures("reach")
def test_parts_of_names_and_numbers(work: TestClient) -> None:
    cid = _add(
        work,
        "Frau Müllermann-Özdemir meldet RE-2026-00817, Version 12.5 von C++ liegt in C:\\ablage.",
        title="Ablage",
    ).id
    for query in (
        "llerma",
        "MÜLLER",
        "özd",
        "2026-008",
        "00817",
        "12.5",
        "C++",
        "c:\\abl",
        "ü",
    ):
        assert _ids(_find(work, query)) == [cid], query
    # What a pattern would read as a wildcard is a character here.
    for query in ("12_5", "Mü%mann", "2026%817", "12%", "\\\\"):
        assert _ids(_find(work, query)) == [], query


@pytest.mark.usefixtures("reach")
def test_every_term_has_to_occur_in_the_conversation(work: TestClient) -> None:
    both = _add(work, "Der Kranich steht.", "Der Pelikan fliegt.", minutes=1).id
    by_title = _add(work, "Der Pelikan fliegt.", title="Kranich-Zählung", minutes=2).id
    _add(work, "Der Kranich steht.", minutes=3)

    found = _find(work, "kranich pelikan")

    assert _ids(found) == [by_title, both]
    # The first message with the most terms; a term of the title alone has no place in it.
    assert found["items"][1]["message_id"] is not None
    assert _marked(found["items"][0]) == ["Pelikan"]


@pytest.mark.usefixtures("reach")
def test_a_match_in_the_title_alone_has_no_place(work: TestClient) -> None:
    cid = _add(work, "Hallo", title="Reisekosten März").id
    hit = _find(work, "reisekost")["items"][0]
    assert (hit["id"], hit["message_id"], hit["role"], hit["snippet"]) == (cid, None, None, [])


@pytest.mark.usefixtures("reach")
def test_only_the_own_conversations_are_found(work: TestClient) -> None:
    own = _add(work, "Der Kranich steht.").id
    _add(work, "Der Kranich steht.", title="Kranich", owner="sub-other", minutes=1)
    assert _ids(_find(work, "Kranich")) == [own]


@pytest.mark.usefixtures("reach")
def test_a_deleted_conversation_is_no_longer_found(work: TestClient) -> None:
    cid = _add(work, "Der Kranich steht.", title="Kranich").id
    assert _ids(_find(work, "Kranich")) == [cid]
    assert work.delete(f"/api/v1/conversations/{cid}").status_code == 204
    assert _ids(_find(work, "Kranich")) == []


@pytest.mark.usefixtures("reach")
def test_edited_and_removed_messages_are_no_longer_found(work: TestClient) -> None:
    cid = work.post("/api/v1/conversations", json={}).json()["id"]
    for content in ("Frage zum Kranich", "Frage zum Pelikan"):
        response = work.post(f"/api/v1/conversations/{cid}/messages", json={"content": content})
        assert [name for name, _ in read_events(response)][-1] == "turn.finished"
    assert _ids(_find(work, "Kranich")) == [cid]
    assert _ids(_find(work, "Pelikan")) == [cid]

    messages = work.get(f"/api/v1/conversations/{cid}").json()["messages"]
    response = work.post(
        f"/api/v1/conversations/{cid}/messages/{messages[0]['id']}/edit",
        json={"content": "Frage zum Storch", "last_message_id": messages[-1]["id"]},
    )
    assert [name for name, _ in read_events(response)][-1] == "turn.finished"

    assert _ids(_find(work, "Kranich")) == []
    assert _ids(_find(work, "Pelikan")) == []
    assert _ids(_find(work, "Storch")) == [cid]


@pytest.mark.usefixtures("reach")
def test_conversations_of_analyses_and_mailboxes_are_left_out(work: TestClient) -> None:
    own = _add(work, "Der Kranich steht.").id
    analysis = _add(work, "Der Kranich in Zahlen.", title="Kranich", minutes=1)
    mailbox = _add(work, "Der Kranich in der Post.", title="Kranich", minutes=2)
    account = MailAccount(
        owner=ME,
        kind="imap",
        label="Büro",
        address="anna@example.org",
        sender_name="Anna",
        settings={},
        secrets="",
    )
    _store(
        work,
        Analysis(
            owner=ME,
            title="Zählung",
            conversation_id=analysis.id,
            source_kind="upload",
            source_name="zahlen.csv",
            source_size=1,
            source_info={},
            columns=[],
            row_count=0,
            rows=[],
            view={},
        ),
        account,
    )
    _store(work, MailConversation(account_id=account.id, conversation_id=mailbox.id, owner=ME))

    assert _ids(_find(work, "Kranich")) == [own]
    listed = work.get("/api/v1/conversations").json()["items"]
    assert [item["id"] for item in listed] == [own]


def test_a_nul_in_a_query_separates_its_terms(work: TestClient) -> None:
    own = _add(work, "Kranich und Pelikan")

    assert _ids(_find(work, "Kranich\x00Pelikan")) == [own.id]


def test_a_query_without_a_term_finds_nothing(work: TestClient) -> None:
    _add(work, "Der Kranich steht.")
    for query in ("", "   ", "?!"):
        assert _find(work, query) == {"items": [], "next_page_token": None}


@pytest.mark.usefixtures("reach")
def test_the_results_come_page_by_page_newest_first(work: TestClient) -> None:
    # Two changed at the same moment: the id orders them.
    matching = [_add(work, f"Kranich Nummer {n}", minutes=n // 2) for n in range(7)]
    _add(work, "Pelikan", minutes=9)
    expected = [c.id for c in sorted(matching, key=lambda c: (c.updated_at, c.id), reverse=True)]

    seen: list[str] = []
    token = None
    for _ in range(4):
        found = _find(work, "Kranich", limit=2, page_token=token)
        seen += _ids(found)
        token = found["next_page_token"]
        if token is None:
            break

    assert seen == expected
    assert token is None


@pytest.mark.usefixtures("reach")
def test_word_forms_in_german_and_english(postgres: TestClient) -> None:
    german = _add(postgres, "Wir besichtigten alle Häuser am Fluss.", minutes=1)
    english = _add(postgres, "The meetings were moved.", title="Kalender", minutes=2)
    titled = _add(postgres, "Hallo", title="Rechnungen 2026", minutes=3)

    found = _find(postgres, "Haus")
    assert _ids(found) == [german.id]
    assert _marked(found["items"][0]) == ["Häuser"]

    assert _ids(_find(postgres, "meeting")) == [english.id]
    assert _marked(_find(postgres, "moving")["items"][0]) == ["moved"]
    assert _ids(_find(postgres, "Rechnung")) == [titled.id]
    # "die" is no word form of anything; it is still found as written.
    assert _ids(_find(postgres, "die")) == []
    assert _ids(_find(postgres, "were")) == [english.id]


@pytest.mark.usefixtures("reach")
def test_a_word_form_late_in_a_long_message_is_shown(postgres: TestClient) -> None:
    content = "Wort " * 12_000 + "Alle Häuser stehen leer."
    assert len(content) > 2 * search.HEADLINE_CHARS
    _add(postgres, content)
    hit = _find(postgres, "Haus")["items"][0]
    assert _marked(hit) == ["Häuser"]


def test_a_long_message_of_distinct_words_is_stored_and_found(postgres: TestClient) -> None:
    # Four bytes a letter, every word different and hyphenated: the largest word index a
    # message of the person's length yields, and still within PostgreSQL's limit.
    letters = [chr(0x20000 + n) for n in range(400)]
    words = (f"{a}-{b}" for a in letters for b in letters)
    content = " ".join(next(words) for _ in range(25_000))
    assert len(content) > 99_000
    cid = _add(postgres, f"{content} Kranich").id
    assert _ids(_find(postgres, "Kranich")) == [cid]


def test_the_search_needs_a_session_and_the_csrf_token(client: TestClient) -> None:
    body = {"query": "Kranich"}
    assert client.post("/api/v1/conversations/search", json=body).status_code == 401
    _sign_in(client)
    del client.headers["X-CSRF-Token"]
    response = client.post("/api/v1/conversations/search", json=body)
    assert_envelope(response, "WORK-AUTH-001", 409)


@pytest.mark.parametrize(
    "body",
    [
        {"query": "x" * (search.QUERY_MAX_CHARS + 1)},
        {"query": "x", "limit": 0},
        {"query": "x", "limit": 51},
        {"query": "x", "page_token": "nonsense"},
        {},
    ],
)
def test_bad_search_requests_are_refused(signed_in: TestClient, body: dict[str, Any]) -> None:
    assert signed_in.post("/api/v1/conversations/search", json=body).status_code == 422


def test_search_terms_reach_no_log_and_no_metric(
    work: TestClient, engine: str, caplog: pytest.LogCaptureFixture
) -> None:
    term = "Zwiebelkuchen9274"
    _add(work, f"Das Rezept für {term}.", title="Rezept")
    caplog.set_level(logging.DEBUG)

    assert len(_find(work, term)["items"]) == 1
    _find(work, f"{term} fehlt")
    for body in ({"query": term * 20}, {"query": [term]}, {"query": term, "limit": term}):
        assert work.post("/api/v1/conversations/search", json=body).status_code == 422

    # A statement that fails: the error names the statement and must not carry its values.
    async def damage() -> None:
        async with _state(work).db.engine.begin() as conn:
            await conn.execute(text("ALTER TABLE messages RENAME TO messages_gone"))

    work.portal.call(damage)
    post = partial(work.post, "/api/v1/conversations/search", json={"query": term})
    if engine == "sqlite":
        # The test client raises what the server would answer with 500, and logged it before.
        with pytest.raises(Exception, match="no such table") as raised:
            post()
        assert term.casefold() not in str(raised.value).casefold()
    else:
        response = post()
        assert response.status_code == 500
        assert term.casefold() not in response.text.casefold()

    assert "failed unexpectedly" in caplog.text
    assert term.casefold() not in caplog.text.casefold()
    assert term.casefold() not in work.get("/metrics").text.casefold()


def _walk(client: TestClient, **params: Any) -> list[dict[str, Any]]:
    """Every conversation of the list, page by page."""
    items: list[dict[str, Any]] = []
    token = None
    for _ in range(20):
        query = {**params, **({"page_token": token} if token else {})}
        response = client.get("/api/v1/conversations", params=query)
        assert response.status_code == 200, response.text
        items += response.json()["items"]
        token = response.json()["next_page_token"]
        if token is None:
            return items
    raise AssertionError("the list does not end")


@pytest.mark.parametrize("sort", ["updated", "title"])
@pytest.mark.parametrize("order", ["asc", "desc"])
def test_every_conversation_is_reached_page_by_page(
    work: TestClient, engine: str, sort: str, order: str
) -> None:
    # Equal titles and equal times, so that pages end inside a run of equals.
    titles = ["Zucker", "Apfel", "Apfel", "Äpfel", "birne", "", "Zucker", "Dattel"]
    own = [_add(work, "x", title=title, minutes=n // 3) for n, title in enumerate(titles)]
    _add(work, "x", title="Fremd", owner="sub-other")

    items = _walk(work, sort=sort, order=order, limit=3)

    ids = [item["id"] for item in items]
    assert sorted(ids) == sorted(c.id for c in own)
    if sort == "updated":
        expected = sorted(own, key=lambda c: (c.updated_at, c.id), reverse=order == "desc")
        assert ids == [c.id for c in expected]
    else:
        names = [item["title"] for item in items]
        ascending = names if order == "asc" else names[::-1]
        assert ascending[0] == "" and ascending[-1] != ""
        if engine == "postgresql":
            assert ascending == [
                "",
                "Apfel",
                "Apfel",
                "Äpfel",
                "birne",
                "Dattel",
                "Zucker",
                "Zucker",
            ]


def test_the_default_list_is_the_newest_page(work: TestClient) -> None:
    own = [_add(work, "x", minutes=n).id for n in range(3)]
    body = work.get("/api/v1/conversations").json()
    assert [item["id"] for item in body["items"]] == own[::-1]
    assert body["next_page_token"] is None
    assert work.get("/api/v1/conversations", params={"limit": 2}).json()["next_page_token"]


def test_a_page_token_names_no_title(work: TestClient) -> None:
    for n in range(3):
        _add(work, "x", title=f"Kündigung Müller {n}")
    params = {"sort": "title", "limit": 1}
    token = work.get("/api/v1/conversations", params=params).json()["next_page_token"]
    decoded = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode()
    assert "ller" not in decoded.casefold()


def _token(*values: Any) -> str:
    return base64.urlsafe_b64encode(json.dumps(values).encode()).decode().rstrip("=")


def test_a_page_token_that_was_not_made_here_is_refused(work: TestClient) -> None:
    for n in range(3):
        _add(work, "x", minutes=n)
    by_time = work.get("/api/v1/conversations", params={"limit": 1}).json()["next_page_token"]
    at, ident = MOMENT.isoformat(), "0b9c7a3e-93c5-4d0e-9a57-1d7e0f4b9c11"
    bad = [
        "nonsense",
        _token("updated:desc", at, "\ud800"),
        _token("updated:desc", at, "a\x00"),
        _token("updated:desc", at, 7),
        _token("updated:desc", "gestern", ident),
        _token("updated:desc", "\ud800", ident),
        _token("updated:desc", None, ident),
        _token("updated:desc", at, ident, "more"),
    ]
    for token in bad:
        response = work.get("/api/v1/conversations", params={"page_token": token})
        assert response.status_code == 422, token
    # A page token of one order says nothing about another.
    other = work.get("/api/v1/conversations", params={"page_token": by_time, "order": "asc"})
    assert other.status_code == 422


def test_a_title_order_whose_last_row_is_gone_starts_over(work: TestClient) -> None:
    for title in ("Apfel", "Birne", "Dattel"):
        _add(work, "x", title=title)
    params: dict[str, Any] = {"sort": "title", "order": "asc", "limit": 1}
    first = work.get("/api/v1/conversations", params=params).json()
    assert work.delete(f"/api/v1/conversations/{first['items'][0]['id']}").status_code == 204
    response = work.get(
        "/api/v1/conversations", params={**params, "page_token": first["next_page_token"]}
    )
    assert response.status_code == 422
    assert [item["title"] for item in _walk(work, **params)] == ["Birne", "Dattel"]


def test_a_title_order_whose_last_row_was_renamed_starts_over(work: TestClient) -> None:
    for title in ("Apfel", "Birne", "Dattel"):
        _add(work, "x", title=title)
    params: dict[str, Any] = {"sort": "title", "order": "asc", "limit": 1}
    first = work.get("/api/v1/conversations", params=params).json()
    renamed = work.patch(
        f"/api/v1/conversations/{first['items'][0]['id']}", json={"title": "Zitrone"}
    )
    assert renamed.status_code == 200
    # Going on after the new name would end the list and leave "Birne" and "Dattel" out.
    response = work.get(
        "/api/v1/conversations", params={**params, "page_token": first["next_page_token"]}
    )
    assert response.status_code == 422
    assert [item["title"] for item in _walk(work, **params)] == ["Birne", "Dattel", "Zitrone"]


def test_the_list_keeps_the_ids_of_the_messages_it_searches(work: TestClient) -> None:
    """The place a hit names is a message the conversation returns, so the page can show it."""
    cid = _add(work, "Frage", "Der Kranich steht.").id
    hit = _find(work, "Kranich")["items"][0]
    messages = work.get(f"/api/v1/conversations/{cid}").json()["messages"]
    assert hit["message_id"] in [m["id"] for m in messages]


def test_a_message_of_a_wide_script_is_stored_and_found(postgres: TestClient) -> None:
    # Word forms that pass the limit of a tsvector would refuse the message itself.
    text = _wide_text()
    cid = _add(postgres, f"Stichwort {text}").id

    assert _ids(_find(postgres, "Stichwort")) == [cid]
    # A part of a word from its end, beyond what the word forms cover.
    assert _ids(_find(postgres, text.rsplit(" ", 1)[1])) == [cid]


async def test_the_search_migration_takes_a_message_of_a_wide_script(postgres_url: str) -> None:
    db = Database(postgres_url)
    try:
        before = MIGRATIONS.index(m0003_add_conversation_search.MIGRATION)
        await db.migrate(MIGRATIONS[:before])
        async with db.sessionmaker() as session:
            # Into the tables: the models have columns the database does not have at this revision.
            cid, now = new_id(), utcnow()
            conversation = {"id": cid, "owner": ME, "title": "", "created_at": now}
            await session.execute(
                insert(Conversation.__table__).values(updated_at=now, **conversation)
            )
            row = {"conversation_id": cid, "position": 0, "role": "user"}
            await session.execute(insert(Message.__table__).values(content=_wide_text(), **row))
            await session.commit()

        assert await db.migrate() == [m.revision for m in MIGRATIONS[before:]]
    finally:
        await db.dispose()
