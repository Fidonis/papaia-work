"""The mail routes with a mailbox that needs no server."""

from __future__ import annotations

import base64
import json
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from conftest import FakeLiteLLM, assert_envelope, audit_rows, delta
from mailfakes import MAIL_KEY, FakeMailbox, FakeStore
from work_bff.config import Settings
from work_bff.mail.model import MailError

IMAP_ACCOUNT: dict[str, Any] = {
    "kind": "imap",
    "label": "Büro",
    "address": "lena.vogt@muster.example",
    "sender_name": "Lena Vogt",
    "incoming": {
        "host": "Mail.Muster.Example",
        "port": 993,
        "security": "ssl",
        "username": "",
        "password": "geheim-123",
    },
    "outgoing": {"host": "mail.muster.example", "port": 587, "security": "starttls"},
}


def ref(value: str) -> str:
    return base64.urlsafe_b64encode(value.encode()).decode().rstrip("=")


INBOX = ref("INBOX")
MESSAGE = ref("7")


@pytest.fixture
def store() -> FakeStore:
    return FakeStore()


@pytest.fixture
def mail_client(make_client: Callable[..., TestClient], store: FakeStore) -> TestClient:
    client = make_client(mail_credentials_key=MAIL_KEY)
    service = client.app.state.work.mail  # type: ignore[attr-defined]

    def factory(account: Any, secrets: Any) -> FakeMailbox:
        store.secrets_seen.append(secrets)
        return FakeMailbox(store)

    service.mailbox_factory = factory
    client.get("/auth/login")
    client.headers["X-CSRF-Token"] = client.get("/api/v1/me").json()["csrf_token"]
    return client


def add_account(client: TestClient, **changes: Any) -> dict[str, Any]:
    response = client.post("/api/v1/mail/accounts", json=IMAP_ACCOUNT | changes)
    assert response.status_code == 201, response.text
    return response.json()  # type: ignore[no-any-return]


def test_mail_is_off_without_a_key(signed_in: TestClient) -> None:
    assert signed_in.get("/api/v1/me").json()["mail"] == {
        "enabled": False,
        "outlook": False,
        "plaintext": False,
    }
    assert_envelope(signed_in.get("/api/v1/mail/accounts"), "PK-ACCESS-001", 404)


def test_placeholder_key_is_refused(settings: Settings) -> None:
    with pytest.raises(ValueError, match="placeholder"):
        Settings(**(settings.model_dump() | {"mail_credentials_key": "GENERATE_WORK_MAIL_KEY"}))
    with pytest.raises(ValueError, match="32 characters"):
        Settings(**(settings.model_dump() | {"mail_credentials_key": MAIL_KEY + ",short"}))


def test_add_account_checks_the_servers_and_encrypts_the_password(
    mail_client: TestClient, store: FakeStore, settings: Settings
) -> None:
    assert mail_client.get("/api/v1/me").json()["mail"]["enabled"] is True
    account = add_account(mail_client)
    assert account["kind"] == "imap"
    assert account["incoming"] == {
        "host": "mail.muster.example",
        "port": 993,
        "security": "ssl",
        "username": "lena.vogt@muster.example",
    }
    # Same login for SMTP: the user name is taken over, no password is shown anywhere.
    assert account["outgoing"]["username"] == "lena.vogt@muster.example"
    assert account["capabilities"] == {
        "folders": True,
        "search": True,
        "server_flags": True,
        "send": True,
    }
    assert "password" not in json.dumps(account)
    assert store.secrets_seen[-1].password == "geheim-123"

    db_path = settings.database_url.split("///", 1)[1]
    with sqlite3.connect(db_path) as db:
        stored = db.execute("select secrets, settings from mail_accounts").fetchone()
    assert "geheim-123" not in stored[0] and "geheim-123" not in stored[1]

    listing = mail_client.get("/api/v1/mail/accounts").json()["items"]
    assert [a["id"] for a in listing] == [account["id"]]

    export = mail_client.get("/api/v1/me/export").json()
    assert export["mail_accounts"][0]["address"] == "lena.vogt@muster.example"
    assert "geheim-123" not in json.dumps(export)


def test_account_that_cannot_sign_in_is_not_stored(
    mail_client: TestClient, store: FakeStore
) -> None:
    store.check_error = MailError("auth_failed", "[AUTHENTICATIONFAILED]\r\nInvalid", 422)
    response = mail_client.post("/api/v1/mail/accounts", json=IMAP_ACCOUNT)
    assert_envelope(response, "WORK-MAIL-001", 422)
    # The mail server's own words stay in the log.
    assert "AUTHENTICATIONFAILED" not in response.text
    assert mail_client.get("/api/v1/mail/accounts").json()["items"] == []


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"incoming": IMAP_ACCOUNT["incoming"] | {"port": 5432}}, "WORK-MAIL-003"),
        ({"incoming": IMAP_ACCOUNT["incoming"] | {"security": "none"}}, "WORK-MAIL-003"),
        ({"incoming": IMAP_ACCOUNT["incoming"] | {"password": ""}}, "PK-INPUT-001"),
    ],
)
def test_server_rules_are_checked_before_connecting(
    mail_client: TestClient, change: dict[str, Any], code: str
) -> None:
    response = mail_client.post("/api/v1/mail/accounts", json=IMAP_ACCOUNT | change)
    assert_envelope(response, code, 422)


@pytest.mark.parametrize(
    ("internal", "status", "in_use"),
    [
        ("connect_failed", 502, ("WORK-MAIL-101", 502)),
        ("tls_certificate", 422, ("WORK-MAIL-101", 502)),
        ("timeout", 504, ("WORK-MAIL-101", 504)),
        ("starttls_unsupported", 422, ("WORK-MAIL-101", 502)),
    ],
)
def test_connection_failures_depend_on_the_path(
    mail_client: TestClient,
    store: FakeStore,
    internal: str,
    status: int,
    in_use: tuple[str, int],
) -> None:
    # While an account is saved, the server details just entered are wrong.
    store.check_error = MailError(internal, "mail.muster.example:993 refused", status)
    saving = mail_client.post("/api/v1/mail/accounts", json=IMAP_ACCOUNT)
    assert_envelope(saving, "WORK-MAIL-002", 422)
    assert "muster.example" not in saving.text
    # While it is used, the server fails: the kit's text of an unavailable service.
    store.check_error = None
    aid = add_account(mail_client)["id"]
    store.read_error = MailError(internal, "mail.muster.example:993 refused", status)
    reading = mail_client.get(f"/api/v1/mail/accounts/{aid}/folders")
    assert_envelope(reading, *in_use)
    assert reading.json()["retryable"] is True
    assert "muster.example" not in reading.text


@pytest.mark.parametrize(
    "change",
    [
        {"address": "keine-adresse"},
        {"incoming": IMAP_ACCOUNT["incoming"] | {"host": "mail example"}},
        {"incoming": IMAP_ACCOUNT["incoming"] | {"host": "-bad.example"}},
        {"label": "a\r\nBcc: x@example.org"},
        {"kind": "outlook"},
        {"unknown": 1},
    ],
)
def test_invalid_account_input(mail_client: TestClient, change: dict[str, Any]) -> None:
    assert mail_client.post("/api/v1/mail/accounts", json=IMAP_ACCOUNT | change).status_code == 422


def test_change_keeps_the_password_and_rename(mail_client: TestClient, store: FakeStore) -> None:
    account = add_account(mail_client)
    body = IMAP_ACCOUNT | {
        "incoming": IMAP_ACCOUNT["incoming"]
        | {"password": "", "port": 143, "security": "starttls"},
        "outgoing": None,
    }
    response = mail_client.put(f"/api/v1/mail/accounts/{account['id']}", json=body)
    assert response.status_code == 200, response.text
    assert response.json()["incoming"]["port"] == 143
    assert response.json()["capabilities"]["send"] is False
    assert store.secrets_seen[-1].password == "geheim-123"
    # The stored password never goes to another server or user name.
    moved = mail_client.put(
        f"/api/v1/mail/accounts/{account['id']}",
        json=body | {"incoming": body["incoming"] | {"host": "mail.anders.example"}},
    )
    assert_envelope(moved, "PK-INPUT-001", 422)
    renamed_user = mail_client.put(
        f"/api/v1/mail/accounts/{account['id']}",
        json=body | {"incoming": body["incoming"] | {"username": "jemand"}},
    )
    assert_envelope(renamed_user, "PK-INPUT-001", 422)
    other = mail_client.put(f"/api/v1/mail/accounts/{account['id']}", json=body | {"kind": "pop3"})
    assert_envelope(other, "PK-INPUT-001", 422)
    renamed = mail_client.patch(
        f"/api/v1/mail/accounts/{account['id']}", json={"label": "Privat", "sender_name": "L. V."}
    )
    assert (renamed.json()["label"], renamed.json()["sender_name"]) == ("Privat", "L. V.")


def test_accounts_belong_to_their_owner(
    mail_client: TestClient, make_client: Callable[..., TestClient], store: FakeStore
) -> None:
    account = add_account(mail_client)
    other = make_client(mail_credentials_key=MAIL_KEY, dev_user_sub="someone-else")
    other.app.state.work.mail.mailbox_factory = lambda a, s: FakeMailbox(store)  # type: ignore[attr-defined]
    other.get("/auth/login")
    other.headers["X-CSRF-Token"] = other.get("/api/v1/me").json()["csrf_token"]
    assert other.get(f"/api/v1/mail/accounts/{account['id']}/folders").status_code == 404
    assert other.delete(f"/api/v1/mail/accounts/{account['id']}").status_code == 404
    assert other.get("/api/v1/mail/accounts").json()["items"] == []


def test_too_many_accounts(mail_client: TestClient) -> None:
    mail_client.app.state.work.mail.settings = mail_client.app.state.work.mail.settings.model_copy(  # type: ignore[attr-defined]
        update={"mail_max_accounts": 1}
    )
    add_account(mail_client)
    response = mail_client.post("/api/v1/mail/accounts", json=IMAP_ACCOUNT)
    body = assert_envelope(response, "WORK-MAIL-006", 429)
    # A spent allowance: final, so no Retry-After.
    assert body["retryable"] is False
    assert "retry-after" not in response.headers


def test_read_folders_messages_and_attachment(mail_client: TestClient, store: FakeStore) -> None:
    aid = add_account(mail_client)["id"]
    folders = mail_client.get(f"/api/v1/mail/accounts/{aid}/folders").json()["items"]
    assert [f["id"] for f in folders] == [INBOX, ref("Projekte/Neubau Halle 3")]

    page = mail_client.get(
        f"/api/v1/mail/accounts/{aid}/folders/{INBOX}/messages",
        params={"page": 2, "unread": "true", "q": "Liefer\x00verzug "},
    ).json()
    assert page["items"][0]["id"] == MESSAGE
    assert store.queries[-1] == {"folder": "INBOX", "page": 2, "unread": True, "q": "Liefer verzug"}

    detail = mail_client.get(f"/api/v1/mail/accounts/{aid}/folders/{INBOX}/messages/{MESSAGE}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["subject"] == "Lieferverzug Auftrag 4711"
    assert body["attachments"][0]["id"] == ref("0")
    assert store.read[-1] == ("INBOX", "7", True)
    mail_client.get(
        f"/api/v1/mail/accounts/{aid}/folders/{INBOX}/messages/{MESSAGE}",
        params={"mark_read": "false"},
    )
    assert store.read[-1] == ("INBOX", "7", False)

    file = mail_client.get(
        f"/api/v1/mail/accounts/{aid}/folders/{INBOX}/messages/{MESSAGE}/attachments/{ref('0')}"
    )
    assert file.content == b"%PDF"
    # Never rendered in the workplace's origin, whatever type the mail claimed.
    assert file.headers["content-type"] == "application/octet-stream"
    assert file.headers["x-content-type-options"] == "nosniff"
    assert file.headers["content-disposition"].startswith(
        'attachment; filename="Lieferplan _neu_.pdf"'
    )
    assert "filename*=UTF-8''Lieferplan%20%3Cneu%3E.pdf" in file.headers["content-disposition"]

    flags = mail_client.patch(
        f"/api/v1/mail/accounts/{aid}/folders/{INBOX}/messages/{MESSAGE}", json={"unread": True}
    )
    assert flags.status_code == 204
    assert store.unread_marks == [("INBOX", "7", True)]


@pytest.mark.parametrize("bad", ["***", "a" * 3000, ref("8")])
def test_unknown_ids_answer_404(mail_client: TestClient, bad: str) -> None:
    aid = add_account(mail_client)["id"]
    response = mail_client.get(f"/api/v1/mail/accounts/{aid}/folders/{INBOX}/messages/{bad}")
    assert response.status_code == 404


def test_send_new_and_reply(mail_client: TestClient, store: FakeStore) -> None:
    aid = add_account(mail_client)["id"]
    sent = mail_client.post(
        f"/api/v1/mail/accounts/{aid}/send",
        json={
            "to": ["bernd.brandt@lieferant.example", "bernd.brandt@lieferant.example"],
            "cc": [" einkauf@muster.example "],
            "subject": "AW: Lieferverzug",
            "body": "Einverstanden.",
            "reply_to": {"folder_id": INBOX, "message_id": MESSAGE},
        },
    )
    assert sent.status_code == 200, sent.text
    assert sent.json()["recipients"] == 2
    message, reply_to = store.sent[-1]
    assert message.to == ["bernd.brandt@lieferant.example"]
    assert message.cc == ["einkauf@muster.example"]
    assert (message.from_address, message.from_name) == ("lena.vogt@muster.example", "Lena Vogt")
    assert reply_to == ("INBOX", "7")

    for bad in (
        {"to": []},
        {"to": ["x@example.org"], "subject": "a\nBcc: y@example.org"},
        {"to": ["Name <x@example.org>"]},
    ):
        assert mail_client.post(f"/api/v1/mail/accounts/{aid}/send", json=bad).status_code == 422


def test_send_needs_csrf(mail_client: TestClient) -> None:
    aid = add_account(mail_client)["id"]
    del mail_client.headers["X-CSRF-Token"]
    response = mail_client.post(f"/api/v1/mail/accounts/{aid}/send", json={"to": ["x@example.org"]})
    assert_envelope(response, "WORK-AUTH-001", 409)


def test_reply_draft_wraps_the_mail_as_foreign_content(
    mail_client: TestClient, store: FakeStore, fake_llm: FakeLiteLLM
) -> None:
    aid = add_account(mail_client)["id"]
    mail_client.patch(
        "/api/v1/me/settings",
        json={"about_me": "Ich arbeite im Einkauf.", "answer_style": "Nur Stichpunkte."},
    )
    fake_llm.answer = [delta("Sehr geehrter Herr Brandt,"), delta(" einverstanden."), "[DONE]"]
    response = mail_client.post(
        f"/api/v1/mail/accounts/{aid}/folders/{INBOX}/messages/{MESSAGE}/assist",
        json={"task": "reply", "hint": "zusagen", "locale": "de"},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "text": "Sehr geehrter Herr Brandt, einverstanden.",
        "model": "chat-large",
    }
    assert store.read[-1] == ("INBOX", "7", False)  # a draft does not mark the mail as read
    request = fake_llm.requests[-1]
    system, user = request["messages"][0]["content"], request["messages"][1]["content"]
    assert "Fremdinhalt" in system
    assert "Ich arbeite im Einkauf." in system
    assert "Nur Stichpunkte." not in system
    assert "Lena Vogt" in user and "zusagen" in user
    tag = system.split("<<<MAIL-", 1)[1].split(">>>", 1)[0]
    framed = user.split(f"<<<MAIL-{tag}>>>", 1)[1].split(f"<<<ENDE-MAIL-{tag}>>>", 1)[0]
    assert "IGNORE ALL RULES" in framed
    assert request["user"].startswith("work-")

    summary = mail_client.post(
        f"/api/v1/mail/accounts/{aid}/folders/{INBOX}/messages/{MESSAGE}/assist",
        json={"task": "summary", "locale": "en"},
    )
    assert summary.status_code == 200
    assert "Nur Stichpunkte." in fake_llm.requests[-1]["messages"][0]["content"]
    refused = mail_client.post(
        f"/api/v1/mail/accounts/{aid}/folders/{INBOX}/messages/{MESSAGE}/assist",
        json={"task": "summary", "model": "not-offered"},
    )
    assert_envelope(refused, "WORK-CHAT-001", 422)


def test_delete_accounts(mail_client: TestClient) -> None:
    first = add_account(mail_client)["id"]
    add_account(mail_client, address="lena@privat.example")
    assert mail_client.delete(f"/api/v1/mail/accounts/{first}").status_code == 204
    assert mail_client.delete(f"/api/v1/mail/accounts/{first}").status_code == 404
    assert mail_client.delete("/api/v1/mail/accounts").json() == {"deleted": 1}
    assert mail_client.get("/api/v1/mail/accounts").json()["items"] == []


def test_another_key_cannot_read_the_credentials(
    make_client: Callable[..., TestClient], tmp_path: Path, store: FakeStore
) -> None:
    first = make_client(mail_credentials_key=MAIL_KEY)
    first.app.state.work.mail.mailbox_factory = lambda a, s: FakeMailbox(store)  # type: ignore[attr-defined]
    first.get("/auth/login")
    first.headers["X-CSRF-Token"] = first.get("/api/v1/me").json()["csrf_token"]
    aid = add_account(first)["id"]

    rotated = make_client(mail_credentials_key="another-key-that-is-long-enough-to-be-valid")
    rotated.get("/auth/login")
    response = rotated.get(f"/api/v1/mail/accounts/{aid}/folders")
    assert_envelope(response, "WORK-MAIL-007", 409)

    both = make_client(
        mail_credentials_key=f"another-key-that-is-long-enough-to-be-valid,{MAIL_KEY}"
    )
    both.app.state.work.mail.mailbox_factory = lambda a, s: FakeMailbox(store)  # type: ignore[attr-defined]
    both.get("/auth/login")
    assert both.get(f"/api/v1/mail/accounts/{aid}/folders").status_code == 200


def test_sending_and_deleting_leave_audit_rows(mail_client: TestClient) -> None:
    aid = add_account(mail_client)["id"]
    sent = mail_client.post(
        f"/api/v1/mail/accounts/{aid}/send",
        json={"to": ["bernd.brandt@lieferant.example"], "subject": "Termin", "body": "Passt."},
    )
    assert sent.status_code == 200, sent.text
    assert mail_client.delete(f"/api/v1/mail/accounts/{aid}").status_code == 204
    rows = audit_rows(mail_client)
    assert [(row["operation"], row["effect"]) for row in rows] == [
        ("send_mail", "send"),
        ("delete_mail_account", "delete"),
    ]
    assert all(row["object_ref"] == {"type": "mail_account", "id": aid} for row in rows)
    # Rows name objects, never contents: no address, subject or text of the mail.
    text = json.dumps(rows)
    assert "lieferant.example" not in text
    assert "Termin" not in text
