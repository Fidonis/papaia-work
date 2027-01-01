"""Debug for everybody in the workplace (`work_bff.trace_central`): who asks for it, who releases it
and when it ends. The clock is set by hand."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

import test_trace_debug_own
import test_traces
from conftest import FakeLiteLLM, audit_rows
from mcpfakes import FakeIssuer
from test_mcp import CATALOGUE, _new_conversation, _say, write_catalogue
from test_trace_debug_own import QUALITY, Clock, halt_platform, on, one, released, sent
from test_traces import ANSWERS, DELETES, MARKER, Receiver, _decide, _started, flush
from work_bff import trace_central, trace_debug, tracing
from work_bff.config import Settings
from work_bff.db import TraceDebugCentral
from work_bff.erasure.person import erase_person
from work_bff.migrations.model import schema_version

issuer, qdrant, router = test_traces.issuer, test_traces.qdrant, test_traces.router
services_file, mcp_client = test_traces.services_file, test_traces.mcp_client
receiver, papaia_chat = test_traces.receiver, test_traces.papaia_chat
traced, clock = test_traces.traced, test_trace_debug_own.clock

PATH = "/api/v1/admin/telemetry/debug"
PAGE = "/admin/telemetry"
DAY = 24 * 3600
WEEK = 7 * DAY - 60  # less the reserve for clocks
REASON = "Antworten brechen bei vielen ab"
ADMIN = ("work-user", "work-admin")
CONFIRM = ("work-user", "papaia-confirm")


@pytest.fixture(autouse=True)
def _notice(monkeypatch: pytest.MonkeyPatch) -> None:
    """As once the workplace shows everybody the notice."""
    monkeypatch.setattr(trace_central, "NOTICE_SHOWN", True)
    monkeypatch.setattr(trace_debug, "NOTICE_SHOWN", True)


def as_(client: TestClient, sub: str, roles: tuple[str, ...] = ADMIN) -> None:
    state = client.app.state.work  # type: ignore[attr-defined]
    tokens = {"access_token": FakeIssuer().person_token(), "access_expires_at": time.time() + 300}

    async def session() -> str:
        cookie: str = await state.sessions.create(
            sub=sub, name=f"Name {sub}", email="", roles=list(roles), tokens=tokens
        )
        return cookie

    client.cookies.clear()
    client.cookies.set(state.settings.session_cookie_name, client.portal.call(session))  # type: ignore[union-attr]
    client.headers["X-CSRF-Token"] = client.get("/api/v1/me").json()["csrf_token"]


def four_eyes(client: TestClient, value: str, profile: str = "standard") -> None:
    """The setting of the platform, as the core publishes it, read by the workplace."""
    path = Path(client.app.state.work.settings.mcp_directory_file)  # type: ignore[attr-defined]
    document = {**CATALOGUE, "security_profile": profile, "approvals": {"four_eyes": value}}
    write_catalogue(path, document)
    _look(client)


def _look(client: TestClient) -> None:
    client.app.state.work.catalog.refresh()  # type: ignore[attr-defined]


def switch(client: TestClient, mode: str) -> None:
    response = client.put("/api/v1/admin/telemetry", json={"mode": mode})
    assert response.json()["mode"] == mode


def installed(client: TestClient, moment: int) -> None:
    """Sets when work-db was made."""

    async def write() -> None:
        async with client.app.state.work.db.sessionmaker() as db, db.begin():  # type: ignore[attr-defined]
            when = datetime.fromtimestamp(moment, UTC)
            await db.execute(update(schema_version).values(applied_at=when))

    client.portal.call(write)  # type: ignore[union-attr]


@pytest.fixture
def ready(
    traced: Callable[..., TestClient], fake_llm: FakeLiteLLM, clock: Clock
) -> Callable[..., TestClient]:
    """An installation that has been running for a while, seen by the administrator erika."""

    def factory(setting: str = "off", **overrides: Any) -> TestClient:
        fake_llm.answer = ANSWERS
        client = traced(**overrides)
        four_eyes(client, setting)
        installed(client, clock.now - 30 * DAY)
        as_(client, "erika")
        return client

    return factory


def ask(client: TestClient) -> dict[str, Any]:
    response = client.post(PATH, json={"reason": REASON})
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()["latest"]
    return found


def release(client: TestClient, request_id: str) -> Any:
    return client.post(f"{PATH}/{request_id}/approve")


def latest(client: TestClient) -> dict[str, Any]:
    found: dict[str, Any] = client.get(PATH).json()["latest"]
    return found


def answer(client: TestClient, receiver: Receiver) -> list[dict[str, Any]]:
    _say(client, _new_conversation(client))
    return sent(client, receiver)


def central(expires_at: int) -> dict[str, Any]:
    return {
        "papaia.mode": "debug",
        "papaia.debug.scope": "central",
        "papaia.debug.expires_at": expires_at,
        "papaia.debug.max_class": "internal",
    }


def audited(client: TestClient) -> list[tuple[Any, ...]]:
    return [
        (r["operation"], r["sub"], r["result"], r.get("error_code"), r.get("detail"))
        for r in audit_rows(client)
        if "central_debug" in r["operation"]
    ]


# --- who releases it -------------------------------------------------------------------------


@pytest.mark.parametrize("profile", ["standard", "kritis"])
def test_tel_05_tel_15_with_four_eyes_nobody_starts_it_alone(
    ready: Callable[..., TestClient], receiver: Receiver, clock: Clock, profile: str
) -> None:
    client = ready()
    four_eyes(client, "on", profile)
    # Also with both roles.
    as_(client, "erika", (*ADMIN, "papaia-confirm"))
    request = ask(client)
    assert (request["state"], request["expires_at"]) == ("open", None)
    refused = release(client, request["id"])
    assert (refused.status_code, refused.json()["code"]) == (403, "PK-REVIEW-SELF")
    assert answer(client, receiver) == [QUALITY] * 2

    as_(client, "max", CONFIRM)
    clock.now += 60
    response = release(client, request["id"])
    assert response.status_code == 200, response.text
    found = response.json()["latest"]
    assert (found["state"], found["self_approved"]) == ("active", False)
    assert (found["requested_by"], found["approved_by"]) == ("Name erika", "Name max")
    assert answer(client, receiver) == [central(clock.now + WEEK)] * 2
    assert audited(client) == [
        ("request_central_debug", "erika", "allowed", None, None),
        ("approve_central_debug", "erika", "denied", "PK-REVIEW-SELF", None),
        ("approve_central_debug", "max", "allowed", None, None),
    ]
    assert REASON not in str(audit_rows(client))


def test_tel_05_tel_15_without_four_eyes_the_administrator_alone_is_marked(
    ready: Callable[..., TestClient], receiver: Receiver, clock: Clock
) -> None:
    client = ready("off")
    found = ask(client)
    assert (found["state"], found["self_approved"], found["reason"]) == ("active", True, REASON)
    assert answer(client, receiver) == [central(clock.now + WEEK)] * 2
    assert audited(client) == [
        ("request_central_debug", "erika", "allowed", None, None),
        ("approve_central_debug", "erika", "allowed", None, {"selbstfreigabe": True}),
    ]


@pytest.mark.parametrize("broken", ["missing", "no json", "unknown value", "kritis"])
def test_tel_15_a_setting_that_cannot_be_read_needs_a_second_person(
    ready: Callable[..., TestClient], services_file: Path, broken: str
) -> None:
    """Also when it was `off` before, which the reader still holds."""
    client = ready("off")
    if broken == "missing":
        services_file.unlink()
    elif broken == "no json":
        services_file.write_text("{", encoding="utf-8")
    else:
        # In the profile `kritis` the setting cannot be off.
        profile, value = ("kritis", "off") if broken == "kritis" else ("standard", "Off")
        document = {
            **CATALOGUE,
            "security_profile": profile,
            "approvals": {"four_eyes": value},
        }
        services_file.write_text(json.dumps(document), encoding="utf-8")
    request = ask(client)
    assert request["state"] == "open"
    assert client.get(PATH).json()["four_eyes"] is True
    assert release(client, request["id"]).status_code == 403


def test_tel_15_without_a_catalogue_it_needs_a_second_person(
    ready: Callable[..., TestClient], traced: Callable[..., TestClient]
) -> None:
    client = traced(mcp_directory_file="")
    as_(client, "erika")
    assert ask(client)["state"] == "open"


def test_tel_15_the_second_person_needs_the_role_of_its_own(
    ready: Callable[..., TestClient], receiver: Receiver
) -> None:
    client = ready("on")
    request = ask(client)
    for sub, roles in (("anna", ("work-user",)), ("otto", ADMIN)):
        as_(client, sub, roles)
        assert release(client, request["id"]).status_code == 403
    as_(client, "anna", ("work-user",))
    for response in (
        client.get(PATH),
        client.post(PATH, json={"reason": REASON}),
        client.delete(PATH),
    ):
        assert response.status_code == 403
    as_(client, "max", CONFIRM)
    # Releases, does not ask for it and does not change the mode.
    assert client.post(PATH, json={"reason": REASON}).status_code == 403
    assert client.get("/api/v1/admin/telemetry").status_code == 403
    state = client.get(PATH).json()
    assert (state["may_request"], state["may_approve"]) == (False, True)
    assert client.get(PAGE).status_code == 200
    assert client.get("/api/v1/me").json()["telemetry"] is True
    assert client.get("/admin/integrations").status_code == 404
    as_(client, "erika")
    state = client.get(PATH).json()
    assert (state["may_request"], state["may_approve"]) == (True, False)


@pytest.mark.parametrize("role", ["work-admin", "work-user", " "])
def test_tel_15_without_a_role_of_its_own_there_is_no_central_debug(
    ready: Callable[..., TestClient],
    receiver: Receiver,
    caplog: pytest.LogCaptureFixture,
    role: str,
) -> None:
    """The workplace starts all the same, and says so."""
    client = ready("off", confirm_role=role)
    assert "WORK_CONFIRM_ROLE must be a role of its own" in caplog.text
    assert client.get("/api/v1/admin/telemetry").json()["central_debug"] == "no_role"
    for response in (client.get(PATH), client.post(PATH, json={"reason": REASON})):
        assert response.status_code == 404
    assert answer(client, receiver) == [QUALITY] * 2


def test_tel_15_without_a_receiver_the_role_does_not_matter(
    settings: Settings, mcp_client: Callable[..., TestClient], caplog: pytest.LogCaptureFixture
) -> None:
    for same in ("work-admin", "work-user", ""):
        assert Settings(**{**settings.model_dump(), "confirm_role": same}).confirm_role == same
    _hidden(mcp_client(confirm_role=""))
    assert "WORK_CONFIRM_ROLE" not in caplog.text


def test_tel_15_four_eyes_switched_on_ends_what_one_person_released(
    ready: Callable[..., TestClient], fake_llm: FakeLiteLLM, receiver: Receiver, clock: Clock
) -> None:
    client = ready("off")
    cid = _started(client)
    ask(client)
    fake_llm.queue = [DELETES, ANSWERS]
    events = _say(client, cid)
    assert sent(client, receiver) == [central(clock.now + WEEK)]
    four_eyes(client, "on")
    # Also for the answer that waits.
    _decide(client, cid, events, "confirm")
    assert sent(client, receiver) == [QUALITY] * 3
    # Switched off again, it does not come back.
    four_eyes(client, "off")
    assert answer(client, receiver) == [QUALITY] * 2
    found = latest(client)
    assert (found["state"], found["ended"]) == ("ended", "four_eyes")
    assert audited(client)[-1] == (
        "end_central_debug_four_eyes",
        "papaia-work",
        "allowed",
        None,
        None,
    )
    # A second person's release stays.
    four_eyes(client, "on")
    request = ask(client)
    as_(client, "max", CONFIRM)
    assert release(client, request["id"]).status_code == 200
    four_eyes(client, "off")
    four_eyes(client, "on")
    assert latest(client)["state"] == "active"


@pytest.mark.parametrize("readable_again", [False, True])
def test_tel_15_a_setting_that_becomes_unreadable_ends_it_and_says_so(
    ready: Callable[..., TestClient],
    services_file: Path,
    receiver: Receiver,
    readable_again: bool,
) -> None:
    client = ready("off")
    ask(client)
    services_file.write_text("{", encoding="utf-8")
    _look(client)
    assert answer(client, receiver) == [QUALITY] * 2
    if readable_again:
        four_eyes(client, "off")
    assert latest(client)["ended"] == "unreadable"
    assert audited(client)[-1][0] == "end_central_debug_unreadable"


# --- when it ends ----------------------------------------------------------------------------


@pytest.mark.parametrize(("age", "days"), [(0, 3), (3 * DAY - 1, 3), (3 * DAY, 7), (90 * DAY, 7)])
def test_tel_05_it_ends_after_7_days_and_3_after_the_installation(
    ready: Callable[..., TestClient], receiver: Receiver, clock: Clock, age: int, days: int
) -> None:
    client = ready("off")
    installed(client, clock.now - age)
    ask(client)
    end = clock.now + days * DAY - 60
    clock.now = end - 1
    # A second request neither prolongs nor replaces it.
    assert client.post(PATH, json={"reason": REASON}).status_code == 409
    assert answer(client, receiver) == [central(end)] * 2
    clock.now = end
    assert answer(client, receiver) == [QUALITY] * 2
    found = latest(client)
    assert (found["state"], found["ended"]) == ("ended", "expired")
    assert audited(client)[-1][:2] == ("end_central_debug_expired", "papaia-work")
    assert ask(client)["state"] == "active"


def test_tel_05_it_ends_by_hand_at_once(
    ready: Callable[..., TestClient], fake_llm: FakeLiteLLM, receiver: Receiver, clock: Clock
) -> None:
    client = ready("off")
    cid = _started(client)
    ask(client)
    fake_llm.queue = [DELETES, ANSWERS]
    events = _say(client, cid)
    sent(client, receiver)
    as_(client, "max", CONFIRM)
    assert client.delete(PATH).json()["latest"]["ended"] == "hand"
    assert client.delete(PATH).status_code == 200
    as_(client, "erika")
    _decide(client, cid, events, "confirm")
    assert sent(client, receiver) == [QUALITY] * 3
    assert [row[0] for row in audited(client)][2:] == ["end_central_debug"]


def test_tel_05_it_can_be_ended_but_not_begun_while_the_platform_is_halted(
    ready: Callable[..., TestClient], receiver: Receiver, tmp_path: Path
) -> None:
    client = ready("off")
    ask(client)
    halt_platform(client, tmp_path)
    assert client.delete(PATH).json()["latest"]["ended"] == "hand"
    assert client.post(PATH, json={"reason": REASON}).json()["code"] == "PK-HALT-001"
    assert latest(client)["ended"] == "hand"
    assert audited(client)[2][:3] == ("end_central_debug", "erika", "allowed")

    client = ready("on")
    request = ask(client)
    halt_platform(client, tmp_path)
    as_(client, "max", CONFIRM)
    assert release(client, request["id"]).json()["code"] == "PK-HALT-001"
    assert latest(client)["state"] == "open"


@pytest.mark.parametrize("restart", [False, True])
def test_tel_05_what_has_ended_does_not_come_back_with_the_clock(
    ready: Callable[..., TestClient],
    receiver: Receiver,
    clock: Clock,
    tmp_path: Path,
    restart: bool,
) -> None:
    database = f"sqlite+aiosqlite:///{tmp_path / 'clock.db'}"
    client = ready("off", database_url=database)
    ask(client)
    clock.now += 7 * DAY
    if restart:
        client = ready("off", database_url=database)
    else:
        client.portal.call(trace_central.tidy, client.app.state.work)  # type: ignore[attr-defined,union-attr]
    clock.now -= 7 * DAY
    client = ready("off", database_url=database)
    assert answer(client, receiver) == [QUALITY] * 2
    assert latest(client)["ended"] == "expired"


@pytest.mark.parametrize("who", ["erika", "max"])
def test_tel_15_a_request_is_declined_or_taken_back(
    ready: Callable[..., TestClient], receiver: Receiver, who: str
) -> None:
    client = ready("on")
    request = ask(client)
    assert client.post(PATH, json={"reason": REASON}).status_code == 409
    as_(client, who, ADMIN if who == "erika" else CONFIRM)
    assert client.delete(PATH).json()["latest"]["state"] == "declined"
    as_(client, "max", CONFIRM)
    assert release(client, request["id"]).status_code == 409
    assert answer(client, receiver) == [QUALITY] * 2
    assert audited(client)[-1][:2] == ("decline_central_debug", who)


def test_tel_15_a_request_nobody_decides_on_lapses(
    ready: Callable[..., TestClient], clock: Clock
) -> None:
    client = ready("on")
    request = ask(client)
    clock.now += 7 * DAY - 1
    assert latest(client)["state"] == "open"
    clock.now += 1
    as_(client, "max", CONFIRM)
    assert release(client, request["id"]).status_code == 409
    found = latest(client)
    assert (found["state"], found["ended"]) == ("ended", "lapsed")
    assert audited(client)[-1][:2] == ("lapse_central_debug", "papaia-work")


def test_tel_15_a_request_lapses_with_the_mode(ready: Callable[..., TestClient]) -> None:
    client = ready("on")
    request = ask(client)
    switch(client, "off")
    switch(client, "quality")
    as_(client, "max", CONFIRM)
    assert release(client, request["id"]).status_code == 409
    assert latest(client)["ended"] == "mode"


@pytest.mark.parametrize("receiver_there", [True, False])
def test_tel_15_the_reason_is_forgotten_90_days_after_the_end(
    ready: Callable[..., TestClient], clock: Clock, tmp_path: Path, receiver_there: bool
) -> None:
    """Also once the installation has no receiver any more."""
    database = f"sqlite+aiosqlite:///{tmp_path / 'reason.db'}"
    client = ready("off", database_url=database)
    ask(client)
    client.delete(PATH)
    if not receiver_there:
        client = ready("off", database_url=database, traces_url="")

    def reason() -> str | None:
        state = client.app.state.work  # type: ignore[attr-defined]
        client.portal.call(trace_debug.tidy, state)  # type: ignore[union-attr]
        found = client.portal.call(trace_central.latest, state)  # type: ignore[union-attr]
        assert found.requested_by == "erika"
        return found.reason  # type: ignore[no-any-return]

    clock.now += 90 * DAY - 1
    assert reason() == REASON
    clock.now += 1
    assert reason() is None


@pytest.mark.parametrize("released", [False, True])
def test_tel_15_what_is_open_ends_also_without_a_receiver(
    ready: Callable[..., TestClient], clock: Clock, tmp_path: Path, released: bool
) -> None:
    """A request or a release, left when the receiver was taken away: it ends at its time, its
    reason is forgotten 90 days later, and only then the check ends."""
    database = f"sqlite+aiosqlite:///{tmp_path / 'open.db'}"
    client = ready("off" if released else "on", database_url=database)
    ask(client)
    client = ready("on", database_url=database, traces_url="")
    state = client.app.state.work  # type: ignore[attr-defined]

    def found() -> tuple[str | None, str | None, bool]:
        client.portal.call(trace_debug.tidy, state)  # type: ignore[union-attr]

        async def read() -> tuple[str | None, str | None, bool]:
            async with state.db.sessionmaker() as db:
                row = await db.scalar(select(TraceDebugCentral))
                return row.ended, row.reason, await trace_central.keeps_reasons(db)

        return client.portal.call(read)  # type: ignore[union-attr,no-any-return]

    assert found() == (None, REASON, True)
    clock.now += 7 * DAY + 1
    ended = "expired" if released else "lapsed"
    assert found() == (ended, REASON, True)
    clock.now += 90 * DAY
    assert found() == (ended, None, False)


def test_tel_05_off_goes_before_central_debug(
    ready: Callable[..., TestClient], receiver: Receiver
) -> None:
    client = ready("off")
    ask(client)
    switch(client, "off")
    assert client.post(PATH, json={"reason": REASON}).status_code == 409
    _say(client, _new_conversation(client))
    flush(client)
    assert receiver.requests == []
    switch(client, "quality")
    assert answer(client, receiver) == [QUALITY] * 2
    assert latest(client)["ended"] == "mode"

    four_eyes(client, "on")
    request = ask(client)
    switch(client, "off")
    as_(client, "max", CONFIRM)
    assert release(client, request["id"]).status_code == 409


def test_tel_05_it_outlives_a_restart_with_the_same_end(
    ready: Callable[..., TestClient], receiver: Receiver, clock: Clock, tmp_path: Path
) -> None:
    database = f"sqlite+aiosqlite:///{tmp_path / 'central.db'}"
    client = ready("off", database_url=database)
    ask(client)
    end = clock.now + WEEK
    clock.now += DAY
    client = ready("off", database_url=database)
    assert answer(client, receiver) == [central(end)] * 2
    # Switched on while the workplace was down.
    four_eyes(client, "on")
    client = ready("on", database_url=database)
    assert answer(client, receiver) == [QUALITY] * 2
    assert latest(client)["ended"] == "four_eyes"


# --- what is sent ----------------------------------------------------------------------------


def test_tel_05_tel_06_only_answers_from_the_release_on_and_no_person(
    ready: Callable[..., TestClient], fake_llm: FakeLiteLLM, receiver: Receiver, clock: Clock
) -> None:
    client = ready("off")
    cid = _started(client)
    fake_llm.queue = [DELETES, ANSWERS, ANSWERS]
    events = _say(client, cid)
    ask(client)
    _decide(client, cid, events, "confirm")
    assert sent(client, receiver) == [QUALITY] * 4
    _say(client, cid)
    flush(client)
    assert [s["attributes"]["papaia.mode"] for s in receiver.spans()] == ["debug"] * 2
    # The marker stands in the tool call from before.
    for word in (MARKER, REASON, "erika"):
        assert word.lower() not in receiver.text().lower()


def test_tel_05_debug_of_ones_own_goes_first(
    ready: Callable[..., TestClient], receiver: Receiver, clock: Clock
) -> None:
    """The person passes on its number, which the trace then has to hold."""
    client = ready("off")
    ask(client)
    cid = _new_conversation(client)
    own = on(client, one(cid))
    _say(client, cid)
    assert sent(client, receiver) == [released(own["number"])] * 2
    client.delete(one(cid))
    _say(client, cid)
    assert sent(client, receiver) == [central(clock.now + WEEK)] * 2


# --- while it is not there -------------------------------------------------------------------


def _hidden(client: TestClient) -> None:
    as_(client, "erika")
    for response in (
        client.get(PATH),
        client.post(PATH, json={"reason": REASON}),
        client.delete(PATH),
        release(client, "x"),
    ):
        assert response.status_code == 404
    as_(client, "max", CONFIRM)
    assert client.get(PAGE).status_code == 404
    assert client.get("/api/v1/me").json()["telemetry"] is False


def test_tel_05_without_a_receiver_there_is_no_central_debug(
    mcp_client: Callable[..., TestClient],
) -> None:
    _hidden(mcp_client())


def test_tel_05_without_the_notice_for_everybody_it_cannot_be_used(
    ready: Callable[..., TestClient], receiver: Receiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = ready("off")
    assert client.get("/api/v1/admin/telemetry").json()["central_debug"] == "on"
    ask(client)
    monkeypatch.undo()  # as the workplace is delivered
    assert trace_central.NOTICE_SHOWN is False
    database = client.app.state.work.settings.database_url  # type: ignore[attr-defined]
    client = ready("off", database_url=database)
    _hidden(client)
    as_(client, "erika")
    assert client.get("/api/v1/admin/telemetry").json() == {"mode": "quality"}
    assert answer(client, receiver) == [QUALITY] * 2


@pytest.mark.parametrize("reason", ["", "  ", "x" * 501, None])
def test_tel_15_a_request_needs_a_reason(
    ready: Callable[..., TestClient], reason: str | None
) -> None:
    client = ready("off")
    assert client.post(PATH, json={"reason": reason}).status_code == 422
    assert latest(client) is None


def test_tel_15_a_request_whose_person_is_erased_cannot_be_released(
    ready: Callable[..., TestClient],
) -> None:
    client = ready("on")
    request = ask(client)

    async def erase() -> None:
        async with client.app.state.work.db.sessionmaker() as db, db.begin():  # type: ignore[attr-defined]
            await erase_person(db, "erika")

    client.portal.call(erase)  # type: ignore[union-attr]
    as_(client, "max", CONFIRM)
    found = latest(client)
    assert (found["requested_by"], found["reason"]) == (None, None)
    assert release(client, request["id"]).status_code == 409


def test_tel_05_the_longest_release_is_that_of_the_contract() -> None:
    contract = json.loads(
        (Path(__file__).parent / "fixtures/trace-contract/content.json").read_text("utf-8")
    )
    longest = contract["scopes"]["central"]["max_seconds"]
    assert trace_central.LASTS == timedelta(seconds=longest)
    assert tracing.clock() > 0
