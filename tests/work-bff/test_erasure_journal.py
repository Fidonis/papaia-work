"""The erasure journal of the workplace on the kit's `papaia_kit.erasure`: deletions through
papaia Me and in the workplace write their line, a restored database is refused until the
journal is replayed, the replay deletes again, the erasure of a person is journaled, receipts of
0.1.0 move into the journal, and `POST /internal/lifecycle` answers the core over mTLS.

The kit locks the journal with fcntl: these tests run on Linux only.
"""

from __future__ import annotations

import asyncio
import http.client
import json
import os
import secrets
import shutil
import socket
import sqlite3
import ssl
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select

# Skipped only where the kit cannot lock the journal (fcntl); on Linux, as in CI, a missing
# piece fails the run instead of skipping it.
if sys.platform == "win32":
    pytest.skip("the erasure journal needs fcntl (Linux)", allow_module_level=True)

from fastapi.testclient import TestClient
from papaia_kit.erasure import ErasureKey, StartGate

from conftest import FakeLiteLLM, assert_envelope, audit_rows
from erasurefakes import ANNA, BEN, add_person, add_server, rows_naming
from mefakes import BASE, DATA, PERSON, bearer, me_settings, new_key, realm, run
from retentionfakes import add_analysis, add_conversation, days_ago
from tlsfakes import FakeCA
from work_bff import cli, retention
from work_bff.config import Settings
from work_bff.db import (
    Analysis,
    Conversation,
    Database,
    MailAccount,
    Preset,
    PresetVersion,
    WebSession,
    utcnow,
)
from work_bff.main import create_app
from work_bff.state import AppState

MODULE = "papaia-work"
CORRELATION_ID = "5d7e4c2a-9b1f-4e3d-8c6a-1f2e3d4c5b6a"


@pytest.fixture
def journal(tmp_path: Path, settings: Settings) -> Settings:
    """Settings with the erasure journal on: the key, the backup target and the local copy."""
    key = tmp_path / "erasure-hmac"
    key.write_text(secrets.token_hex(32) + "\n", encoding="ascii")
    target = tmp_path / "backup" / "erasure-journal"
    local = tmp_path / "erasure-local"
    target.mkdir(parents=True)
    local.mkdir()
    return settings.model_copy(
        update={
            "erasure_key_file": str(key),
            "erasure_target_dir": str(target),
            "erasure_local_dir": str(local),
            **me_settings(tmp_path),
        }
    )


@contextmanager
def _app(settings: Settings, fake_llm: FakeLiteLLM) -> Iterator[TestClient]:
    app = create_app(
        settings, llm_transport=httpx.MockTransport(fake_llm.handler), me_keys=realm().keys
    )
    with TestClient(app) as client:
        yield client


def _state(client: TestClient) -> AppState:
    state: AppState = client.app.state.work  # type: ignore[attr-defined]
    return state


def _database(settings: Settings) -> Path:
    return Path(settings.database_url.split("///", 1)[1])


def _lines(settings: Settings) -> list[dict[str, Any]]:
    path = Path(settings.erasure_target_dir) / f"{MODULE}.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _key(settings: Settings) -> ErasureKey:
    return ErasureKey.from_file(Path(settings.erasure_key_file))


def _fill(client: TestClient) -> str:
    """Two conversations and a mailbox of the dev person; the mailbox's id."""

    async def add() -> str:
        async with _state(client).db.sessionmaker() as db, db.begin():
            db.add_all([Conversation(owner=PERSON), Conversation(owner=PERSON)])
            account = MailAccount(owner=PERSON, kind="imap", address="a@example.org", secrets="x")
            db.add(account)
            await db.flush()
            return account.id

    account_id: str = run(client, add)
    return account_id


def _count(client: TestClient, model: Any) -> int:
    async def count() -> int:
        async with _state(client).db.sessionmaker() as db:
            return len(list(await db.scalars(model.__table__.select())))

    found: int = run(client, count)
    return found


def _applied(client: TestClient) -> int:
    erasure = _state(client).erasure
    assert erasure is not None
    seq: int = run(client, erasure.applied_seq)
    return seq


def _erase_through_me(client: TestClient, account_id: str) -> list[str]:
    """Erase the conversations and delete the mailbox through papaia Me; the receipt ids."""
    erased = client.post(
        f"{DATA}/conversations/erase", json={}, headers=bearer(**{"Idempotency-Key": new_key()})
    )
    assert erased.status_code == 200, erased.text
    item = client.get(f"{BASE}/mail_accounts/items", headers=bearer()).json()["items"][0]
    deleted = client.post(
        f"{BASE}/mail_accounts/items/{account_id}/delete",
        headers=bearer(**{"If-Match": item["etag"], "Idempotency-Key": new_key()}),
    )
    assert deleted.status_code == 200, deleted.text
    return [erased.json()["receipt_id"], deleted.json()["receipt_id"]]


# --- deletions write their line ----------------------------------------------------------------


def test_me_deletions_are_journaled_with_their_receipt(
    journal: Settings, fake_llm: FakeLiteLLM
) -> None:
    with _app(journal, fake_llm) as client:
        assert client.get("/healthz").json() == {"status": "ok"}
        account_id = _fill(client)
        receipts = _erase_through_me(client, account_id)

        lines = _lines(journal)
        assert [line["seq"] for line in lines] == [1, 2]
        assert {line["kind"] for line in lines} == {"erase"}
        assert lines[0]["object_ref"].startswith("category:conversations:")
        assert lines[0]["object_ref"].endswith(":" + receipts[0])
        assert lines[1]["object_ref"] == f"mail_account:{account_id}:{receipts[1]}"
        assert {line["subject_ref"] for line in lines} == {_key(journal).subject_ref(PERSON)}
        # References only: the subject never stands in the journal.
        assert PERSON not in json.dumps(lines)
        # The receipts are in the journal, not in work-db; work-db has applied both lines.
        assert rows_naming(_database(journal), "rcpt-", skip=("me_requests",)) == []
        assert _applied(client) == 2
        events = [r["event"] for r in audit_rows(client)]
        assert events.count("erasure_journaled") == 2


def test_the_workplaces_own_deletions_are_journaled(
    journal: Settings, fake_llm: FakeLiteLLM
) -> None:
    with _app(journal, fake_llm) as client:
        assert client.get("/auth/login", follow_redirects=False).status_code == 303
        client.headers["X-CSRF-Token"] = client.get("/api/v1/me").json()["csrf_token"]
        first = client.post("/api/v1/conversations", json={}).json()["id"]
        client.post("/api/v1/conversations", json={})
        assert client.delete(f"/api/v1/conversations/{first}").status_code == 204
        assert client.delete("/api/v1/conversations").json() == {"deleted": 1}
        # Nothing left: no line for an empty deletion.
        assert client.delete("/api/v1/conversations").json() == {"deleted": 0}
        assert client.delete("/api/v1/conversations/unknown").status_code == 404

        refs = [line["object_ref"] for line in _lines(journal)]
        assert refs[0] == f"conversation:{first}"
        assert refs[1].startswith("category:conversations:")
        assert len(refs) == 2
        assert _applied(client) == 2


def _signed_in(client: TestClient) -> None:
    assert client.get("/auth/login", follow_redirects=False).status_code == 303
    client.headers["X-CSRF-Token"] = client.get("/api/v1/me").json()["csrf_token"]


def _asked(client: TestClient) -> tuple[str, list[dict[str, Any]]]:
    """A conversation with one question and its answer."""
    cid = client.post("/api/v1/conversations", json={}).json()["id"]
    client.post(f"/api/v1/conversations/{cid}/messages", json={"content": "Alte Frage"})
    return cid, client.get(f"/api/v1/conversations/{cid}").json()["messages"]


def _edit(client: TestClient, cid: str, messages: list[dict[str, Any]]) -> httpx.Response:
    return client.post(
        f"/api/v1/conversations/{cid}/messages/{messages[0]['id']}/edit",
        json={"content": "Neue Frage", "last_message_id": messages[-1]["id"]},
    )


def test_an_edit_is_journaled_and_applies_again_after_a_restore(
    journal: Settings, fake_llm: FakeLiteLLM, tmp_path: Path
) -> None:
    database = _database(journal)
    backup = tmp_path / "backup.db"
    with _app(journal, fake_llm) as client:
        _signed_in(client)
        cid, messages = _asked(client)
    shutil.copyfile(database, backup)
    with _app(journal, fake_llm) as client:
        _signed_in(client)
        assert _edit(client, cid, messages).status_code == 200
        (line,) = _lines(journal)
        assert line["kind"] == "erase"
        assert line["object_ref"].startswith(f"message:{messages[0]['id']}:")
        assert "Frage" not in json.dumps(line)
        assert _applied(client) == 1
    # The backup comes back with the removed text.
    shutil.copyfile(backup, database)

    with _app(journal, fake_llm) as client:
        assert client.get("/healthz").status_code == 503
        status, body = _replay_lifecycle(client)
        assert status == 200, body
        assert (body["applied"], body["ready"]) == (1, True)
        _signed_in(client)
        assert client.get(f"/api/v1/conversations/{cid}").json()["messages"] == []
        assert "Alte Frage" not in client.get("/api/v1/me/export").text


def test_without_the_journal_an_edit_removes_nothing(
    journal: Settings, fake_llm: FakeLiteLLM
) -> None:
    with _app(journal, fake_llm) as client:
        _signed_in(client)
        cid, messages = _asked(client)
        shutil.rmtree(journal.erasure_local_dir)

        assert_envelope(_edit(client, cid, messages), "PK-UPSTREAM-001", 503)

        kept = client.get(f"/api/v1/conversations/{cid}").json()["messages"]
        assert [m["id"] for m in kept] == [m["id"] for m in messages]


def test_without_the_journals_local_copy_nothing_is_deleted(
    journal: Settings, fake_llm: FakeLiteLLM
) -> None:
    with _app(journal, fake_llm) as client:
        _fill(client)
        shutil.rmtree(journal.erasure_local_dir)
        refused = client.post(
            f"{DATA}/conversations/erase",
            json={},
            headers=bearer(**{"Idempotency-Key": new_key()}),
        )
        assert refused.status_code == 503, refused.text
        assert refused.json()["code"] == "maintenance"
        assert _count(client, Conversation) == 2
        assert _lines(journal) == []


# --- restore and replay --------------------------------------------------------------------------


def test_a_deleted_own_preset_stays_deleted_after_a_restore(
    journal: Settings, fake_llm: FakeLiteLLM, tmp_path: Path
) -> None:
    database = _database(journal)
    backup = tmp_path / "backup.db"
    body = {"title": "Angebot", "instructions": "Schreibe im Auftrag von Nordwind."}
    with _app(journal, fake_llm) as client:
        _signed_in(client)
        preset_id = client.post("/api/v1/own-presets", json=body).json()["id"]
        kept_id = client.post("/api/v1/own-presets", json=body).json()["id"]
    shutil.copyfile(database, backup)
    with _app(journal, fake_llm) as client:
        _signed_in(client)
        assert client.delete(f"/api/v1/own-presets/{preset_id}").status_code == 204
        (line,) = _lines(journal)
        assert (line["kind"], line["object_ref"]) == ("erase", f"preset:{preset_id}")
        assert "Nordwind" not in json.dumps(line)
    # The backup comes back with the deleted preset.
    shutil.copyfile(backup, database)

    with _app(journal, fake_llm) as client:
        assert _count(client, Preset) == 2
        status, body_ = _replay_lifecycle(client)
        assert status == 200, body_
        assert (body_["applied"], body_["ready"]) == (1, True)
        _signed_in(client)
        items = client.get("/api/v1/own-presets").json()["items"]
        assert [p["id"] for p in items] == [kept_id]
        assert _count(client, PresetVersion) == 1


def _replay_lifecycle(client: TestClient) -> tuple[int, dict[str, Any]]:
    erasure = _state(client).erasure
    assert erasure is not None
    status, body, _headers = erasure.handle_lifecycle(
        b'{"action": "erasure-replay"}', caller="papaia-lifecycle", correlation_id=CORRELATION_ID
    )
    return status, body


def test_a_restored_database_is_refused_until_the_journal_is_replayed(
    journal: Settings, fake_llm: FakeLiteLLM, tmp_path: Path
) -> None:
    database = _database(journal)
    backup = tmp_path / "backup.db"
    with _app(journal, fake_llm) as client:
        account_id = _fill(client)
    shutil.copyfile(database, backup)
    with _app(journal, fake_llm) as client:
        _erase_through_me(client, account_id)
        assert _count(client, Conversation) == 0
    # The backup comes back: the conversations and the mailbox are there again.
    shutil.copyfile(backup, database)

    with _app(journal, fake_llm) as client:
        assert _count(client, Conversation) == 2
        assert client.get("/healthz").status_code == 503
        assert client.get("/healthz").json() == {"status": "down"}
        # The metrics read nothing of work-db and stay readable for doctor.
        assert client.get("/metrics").status_code == 200
        assert_envelope(client.get("/api/v1/models"), "PK-UPSTREAM-001", 503)
        refused = client.get(f"{DATA}/summary", headers=bearer())
        assert refused.status_code == 503
        assert refused.headers["retry-after"] == "60"
        # The core's start gate replays through /internal/lifecycle.
        status, body = _replay_lifecycle(client)
        assert status == 200, body
        assert (body["applied"], body["applied_seq"], body["ready"]) == (2, 2, True)
        assert body["by_kind"] == {"erase": 2}
        assert _count(client, Conversation) == 0
        assert _count(client, MailAccount) == 0
        assert client.get("/healthz").json() == {"status": "ok"}
        assert client.get(f"{DATA}/summary", headers=bearer()).status_code == 200
        # Again: nothing more to apply.
        assert _replay_lifecycle(client)[1]["applied"] == 0
        events = [r["event"] for r in audit_rows(client)]
        assert "state_epoch_behind" in events
        assert "erasure_replayed" in events

    # The same with the command of papaia-ctl restore.
    shutil.copyfile(backup, database)
    output = _command(journal, "erasure-replay", PAPAIA_ERASURE_TRIGGER="restore")
    (row,) = output
    assert (row["event"], row["result"], row["correlation_id"]) == (
        "erasure_replayed",
        "allowed",
        CORRELATION_ID,
    )
    assert row["detail"]["by_kind"] == {"erase": 2}
    assert row["detail"]["trigger"] == "restore"
    with _app(journal, fake_llm) as client:
        assert _count(client, Conversation) == 0
        assert client.get("/healthz").json() == {"status": "ok"}


def _command(
    settings: Settings, command: str, *, code: int = 0, **env: str
) -> list[dict[str, Any]]:
    """Run a command of the core in a new process, as the core does; its JSON lines."""
    environment = {
        **os.environ,
        "WORK_SECRET_KEY": settings.secret_key,
        "WORK_DATABASE_URL": settings.database_url,
        "WORK_AUTH_MODE": "dev",
        "WORK_ERASURE_KEY_FILE": settings.erasure_key_file,
        "WORK_ERASURE_TARGET_DIR": settings.erasure_target_dir,
        "WORK_ERASURE_LOCAL_DIR": settings.erasure_local_dir,
        "PAPAIA_CORRELATION_ID": CORRELATION_ID,
        **env,
    }
    done = subprocess.run(  # noqa: S603 - the interpreter running the tests
        [sys.executable, "-m", "work_bff", command],
        env=environment,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        # Not the folder of a developer's .env.
        cwd=Path(settings.erasure_local_dir).parent,
    )
    assert done.returncode == code, done.stderr
    return [json.loads(line) for line in done.stdout.splitlines()]


# --- deletions by age ----------------------------------------------------------------------------


def _seed_by_age(client: TestClient) -> tuple[set[str], str, str]:
    """Conversations of two people: the ids idle for 31 days, one of 29 days and one as old as
    the first whose answer is being written."""

    async def add() -> tuple[set[str], str, str]:
        async with _state(client).db.sessionmaker() as db, db.begin():
            idle = {await add_conversation(db, ANNA, idle=31) for _number in range(6)}
            idle.add(await add_analysis(db, ANNA, idle=31, view_idle=31))
            idle.add(await add_conversation(db, BEN, idle=31))
            young = await add_conversation(db, ANNA, idle=29)
            written = await add_conversation(db, ANNA, idle=31, status="streaming")
            return idle, young, written

    found: tuple[set[str], str, str] = run(client, add)
    return found


def _conversations(client: TestClient) -> set[str]:
    async def ids() -> set[str]:
        async with _state(client).db.sessionmaker() as db:
            return set(await db.scalars(select(Conversation.id)))

    found: set[str] = run(client, ids)
    return found


def _named(lines: list[dict[str, Any]]) -> list[str]:
    assert all(line["object_ref"].startswith("conversations:") for line in lines)
    return [i for line in lines for i in line["object_ref"].split(":")[1].split(".")]


def test_clearing_a_history_is_journaled_and_applies_again_after_a_restore(
    journal: Settings, fake_llm: FakeLiteLLM, tmp_path: Path
) -> None:
    database = _database(journal)
    backup = tmp_path / "backup.db"
    with _app(journal, fake_llm) as client:
        idle, young, written = _seed_by_age(client)
    kept = {young, written}
    shutil.copyfile(database, backup)

    (result,) = _command(
        journal,
        "history-clear",
        PAPAIA_PERSON_SUB=ANNA,
        PAPAIA_HISTORY_BEFORE=days_ago(30).date().isoformat(),
    )
    # Six conversations; the analysis as old as they are stays.
    assert (result["conversations"], result["journaled"]) == (6, True)
    lines = _lines(journal)
    # One line, without the subject or any content.
    assert [len(_named([line])) for line in lines] == [6]
    assert {line["reason"] for line in lines} == {"operator_request"}
    assert {line["subject_ref"] for line in lines} == {_key(journal).subject_ref(ANNA)}
    assert ANNA not in json.dumps(lines)
    cleared = set(_named(lines))
    assert len(cleared) == 6
    assert cleared < idle
    with _app(journal, fake_llm) as client:
        assert _conversations(client) == (idle - cleared) | kept
        assert _count(client, Analysis) == 1
        assert _applied(client) == 1

    # The backup comes back with everything; a clearing now would hide what has to be replayed.
    shutil.copyfile(backup, database)
    assert _command(journal, "history-clear", code=1, PAPAIA_PERSON_SUB=BEN) == []
    assert len(_lines(journal)) == 1
    with _app(journal, fake_llm) as client:
        assert _conversations(client) == idle | kept
        status, body = _replay_lifecycle(client)
        assert status == 200, body
        assert (body["applied"], body["ready"]) == (1, True)
        assert _conversations(client) == (idle - cleared) | kept
        assert _count(client, Analysis) == 1


def test_a_history_is_cleared_while_another_deletion_is_about_to_commit(
    journal: Settings, fake_llm: FakeLiteLLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _app(journal, fake_llm) as client:
        _seed_by_age(client)
        erasure = _state(client).erasure
        assert erasure is not None

        async def write_the_line() -> None:
            await erasure.record("conversation:x", BEN, correlation_id=None)

        run(client, write_the_line)

    checked = StartGate.check

    def commit_after_the_first_look(gate: StartGate) -> Any:
        result = checked(gate)
        if not result.ready:
            with sqlite3.connect(_database(journal)) as db:
                db.execute("UPDATE erasure_state SET applied_seq = 1")
        return result

    monkeypatch.setattr(StartGate, "check", commit_after_the_first_look)
    monkeypatch.setattr(cli, "GATE_PAUSE_SECONDS", 0)
    monkeypatch.setenv("PAPAIA_PERSON_SUB", ANNA)
    result = asyncio.run(cli.history_clear(journal))
    # All but the analysis and the answer being written.
    assert (result["conversations"], result["skipped"], result["journaled"]) == (7, 1, True)


def test_the_retention_period_is_journaled_and_waits_for_the_replay(
    journal: Settings, fake_llm: FakeLiteLLM, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = _database(journal)
    backup = tmp_path / "backup.db"
    with _app(journal, fake_llm) as client:
        idle, young, written = _seed_by_age(client)
    shutil.copyfile(database, backup)
    # The start marks the unfinished answer as interrupted: nothing writes it any more.
    gone = idle | {written}
    with _app(journal, fake_llm) as client:
        erasure = _state(client).erasure
        assert erasure is not None
        audit = _state(client).audit
        sessionmaker = _state(client).db.sessionmaker

        async def expire() -> None:
            await retention.expire(sessionmaker, days=30, erasure=erasure, audit=audit)

        run(client, expire)
        assert _conversations(client) == {young}
    lines = _lines(journal)
    assert set(_named(lines)) == gone
    assert sorted(len(_named([line])) for line in lines) == [1, 2, 6]
    assert {line["reason"] for line in lines} == {"retention"}

    # Behind the journal, the service deletes nothing and writes nothing.
    shutil.copyfile(backup, database)
    monkeypatch.setattr(retention, "FIRST_RUN_SECONDS", 0.05)
    with _app(journal.model_copy(update={"retention_days": 30}), fake_llm) as client:
        time.sleep(1.0)
        assert _conversations(client) == gone | {young}
        assert len(_lines(journal)) == len(lines)
        assert _replay_lifecycle(client)[0] == 200
        assert _conversations(client) == {young}


def test_the_erasure_of_a_person_is_journaled_and_replayed(
    journal: Settings, fake_llm: FakeLiteLLM, tmp_path: Path
) -> None:
    database = _database(journal)
    with _app(journal, fake_llm) as client:

        async def fill() -> None:
            async with _state(client).db.sessionmaker() as db, db.begin():
                server_id = await add_server(db, "crm", approved_by=ANNA)
                await add_person(db, ANNA, server_id, decided_by=PERSON)

        run(client, fill)
    backup = tmp_path / "backup.db"
    shutil.copyfile(database, backup)

    (receipt,) = _command(journal, "person-erase", PAPAIA_PERSON_SUB=ANNA)
    (entry,) = receipt["journal"]
    (line,) = _lines(journal)
    assert (line["id"], line["seq"], line["kind"]) == (entry["id"], entry["seq"], "erase_subject")
    assert line["subject_ref"] == _key(journal).subject_ref(ANNA)
    assert line["object_ref"] == f"person:{CORRELATION_ID}"
    assert rows_naming(database, ANNA, skip=("audit_outbox",)) == []

    shutil.copyfile(backup, database)
    assert rows_naming(database, ANNA)
    (row,) = _command(journal, "erasure-replay", PAPAIA_ERASURE_TRIGGER="rollback")
    assert row["detail"]["by_kind"] == {"erase_subject": 1}
    assert rows_naming(database, ANNA, skip=("audit_outbox",)) == []


def test_post_restore_ends_the_sessions_of_the_backup(journal: Settings) -> None:
    async def fill() -> None:
        db = Database(journal.database_url)
        await db.migrate()
        async with db.sessionmaker() as session, session.begin():
            session.add(WebSession(id_hash="h", sub=ANNA, csrf_token="t", expires_at=utcnow()))
        await db.dispose()

    asyncio.run(fill())
    (answer,) = _command(journal, "post-restore")
    assert answer == {"counts": {"sessions": 1}}
    assert rows_naming(_database(journal), ANNA) == []


# --- receipts of 0.1.0 ---------------------------------------------------------------------------


def test_the_erasure_of_a_person_waits_for_the_replay(
    journal: Settings, fake_llm: FakeLiteLLM, tmp_path: Path
) -> None:
    database = _database(journal)
    backup = tmp_path / "backup.db"
    with _app(journal, fake_llm) as client:
        account_id = _fill(client)
    shutil.copyfile(database, backup)
    with _app(journal, fake_llm) as client:
        _erase_through_me(client, account_id)
    shutil.copyfile(backup, database)
    lines = _lines(journal)

    assert _command(journal, "person-erase", code=1, PAPAIA_PERSON_SUB=ANNA) == []
    assert _lines(journal) == lines

    _command(journal, "erasure-replay", PAPAIA_ERASURE_TRIGGER="restore")
    _command(journal, "person-erase", PAPAIA_PERSON_SUB=ANNA)
    assert len(_lines(journal)) == len(lines) + 1


def test_receipts_of_a_restored_database_wait_for_the_replay(
    journal: Settings, fake_llm: FakeLiteLLM, tmp_path: Path
) -> None:
    without = journal.model_copy(update={"erasure_key_file": ""})
    database = _database(journal)
    backup = tmp_path / "backup.db"
    with _app(without, fake_llm) as client:
        receipts = _erase_through_me(client, _fill(client))
    shutil.copyfile(database, backup)
    with _app(journal, fake_llm):
        pass  # The receipts move into the journal.
    lines = _lines(journal)
    shutil.copyfile(backup, database)

    with _app(journal, fake_llm) as client:
        assert client.get("/healthz").status_code == 503
        assert _lines(journal) == lines
        # The stored answers of papaia Me name the receipts too.
        assert rows_naming(database, receipts[0], skip=("me_requests",))
        assert _replay_lifecycle(client)[0] == 200
        assert client.get("/healthz").json() == {"status": "ok"}

    with _app(journal, fake_llm):
        assert rows_naming(database, "rcpt-", skip=("me_requests",)) == []
        assert len(_lines(journal)) == len(lines) + len(receipts)


def test_receipts_kept_in_work_db_move_into_the_journal(
    journal: Settings, fake_llm: FakeLiteLLM
) -> None:
    without = journal.model_copy(update={"erasure_key_file": ""})
    with _app(without, fake_llm) as client:
        account_id = _fill(client)
        receipts = _erase_through_me(client, account_id)
        assert _state(client).erasure is None
    database = _database(journal)
    assert rows_naming(database, receipts[0])

    with _app(journal, fake_llm) as client:
        assert rows_naming(database, "rcpt-", skip=("me_requests",)) == []
        refs = sorted(line["object_ref"] for line in _lines(journal))
        assert refs[0].startswith("category:conversations:")
        assert refs[0].endswith(":" + receipts[0])
        assert refs[1] == f"mail_account:{account_id}:{receipts[1]}"
        assert _applied(client) == 2
        assert client.get("/healthz").json() == {"status": "ok"}


# --- POST /internal/lifecycle --------------------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@pytest.fixture
def pki(tmp_path: Path) -> dict[str, Any]:
    ca = FakeCA()
    return {
        "server": ca.issue(tmp_path / "pki" / "server", "papaia-work-bff", "localhost"),
        "lifecycle": ca.issue(tmp_path / "pki" / "lifecycle", "papaia-lifecycle", client=True),
        "other": ca.issue(tmp_path / "pki" / "other", "papaia-chat", client=True),
    }


def _post(
    port: int, pki: dict[str, Any], who: str | None, body: bytes, path: str = "/internal/lifecycle"
) -> tuple[int, dict[str, Any]]:
    context = ssl.create_default_context(cafile=str(pki["server"].ca))
    context.check_hostname = False
    if who is not None:
        context.load_cert_chain(str(pki[who].cert), str(pki[who].key))
    connection = http.client.HTTPSConnection("127.0.0.1", port, context=context, timeout=30)
    try:
        connection.request(
            "POST",
            path,
            body=body,
            headers={"Content-Type": "application/json", "X-Papaia-Correlation-Id": CORRELATION_ID},
        )
        response = connection.getresponse()
        return response.status, json.loads(response.read() or b"{}")
    finally:
        connection.close()


def test_the_lifecycle_endpoint_serves_the_core_over_mtls(
    journal: Settings,
    fake_llm: FakeLiteLLM,
    pki: dict[str, Any],
) -> None:
    port = _free_port()
    settings = journal.model_copy(
        update={
            "listen_host": "127.0.0.1",
            "tls_cert_file": str(pki["server"].cert),
            "tls_key_file": str(pki["server"].key),
            "lifecycle_port": port,
            "lifecycle_client_ca_file": str(pki["server"].ca),
            # The telemetry add-on is in use; nothing is sent in this test.
            "traces_url": "https://traces.invalid",
        }
    )
    with _app(settings, fake_llm) as client:
        assert _state(client).tracer.mode == "quality"
        status, body = _post(port, pki, "lifecycle", b'{"action": "post-restore"}')
        assert status == 200, body
        assert body == {"action": "post-restore", "module": MODULE, "counts": {"sessions": 0}}
        assert _state(client).tracer.mode == "off"
        status, body = _post(port, pki, "lifecycle", b'{"action": "erasure-replay"}')
        assert (status, body["applied"], body["ready"]) == (200, 0, True)
        # Another service of the platform is not served, nor a body the handler does not know.
        assert _post(port, pki, "other", b'{"action": "post-restore"}')[0] == 403
        assert _post(port, pki, "lifecycle", b'{"action": "restore"}')[0] == 400
        assert _post(port, pki, "lifecycle", b"{}", path="/internal/other")[0] == 404
        # Without a client certificate there is no connection.
        with pytest.raises((ssl.SSLError, ConnectionError, http.client.HTTPException)):
            _post(port, pki, None, b'{"action": "post-restore"}')
        events = [r["event"] for r in audit_rows(client)]
        assert "post_restore_applied" in events
        assert "lifecycle_request_rejected" in events
