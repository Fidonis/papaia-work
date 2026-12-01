"""IMAP, POP3 and SMTP mailboxes against fake connections that answer like the libraries do."""

from __future__ import annotations

import socket
from typing import Any

import pytest

from mailfakes import FakeIMAP, FakePOP3, FakeSMTP, ImapMessage, sample_message
from work_bff.mail import imap, pop3, smtp
from work_bff.mail.imap import ImapMailbox, decode_mutf7, folders_from_list, parse_list
from work_bff.mail.model import MailError, Outgoing
from work_bff.mail.net import NetPolicy, translate
from work_bff.mail.pop3 import Pop3Mailbox
from work_bff.mail.settings import ServerSettings

PORTS = frozenset({110, 143, 465, 587, 993, 995})
SERVER = ServerSettings(host="mail.muster.example", port=993, security="ssl", username="lena")
SMTP_SERVER = ServerSettings(host="mail.muster.example", port=465, security="ssl", username="lena")


def outgoing(**kwargs: Any) -> Outgoing:
    values: dict[str, Any] = {
        "from_name": "Lena Vogt",
        "from_address": "lena.vogt@muster.example",
        "to": ["bernd.brandt@lieferant.example"],
        "cc": [],
        "bcc": [],
        "subject": "AW: Lieferverzug",
        "body": "Einverstanden.",
    }
    return Outgoing(**(values | kwargs))


# --- protocol helpers -----------------------------------------------------------------------


def test_modified_utf7_folder_names() -> None:
    assert decode_mutf7("Entw&APw-rfe") == "Entwürfe"
    assert decode_mutf7("Gel&APY-schte Elemente") == "Gelöschte Elemente"
    assert decode_mutf7("A&-B") == "A&B"
    assert decode_mutf7("&Jjo-!") == "☺!"
    assert decode_mutf7("broken&") == "broken&"


def test_list_with_special_use_literals_and_names() -> None:
    data: list[Any] = [
        b'(\\HasNoChildren) "/" "INBOX"',
        b'(\\HasNoChildren \\Sent) "/" "Gesendete Elemente"',
        b'(\\HasNoChildren) "/" "Entw&APw-rfe"',
        (b'(\\HasNoChildren) "/" {14}', b'Kunde "A" / X'),
        b'(\\Noselect \\HasChildren) "/" Projekte',
        b'(\\HasNoChildren) "/" "Projekte/Neubau"',
        b'(\\NonExistent) "/" "Weg"',
        b"",
        None,
    ]
    folders = folders_from_list(parse_list(data))
    assert [(f.name, f.role, f.depth, f.selectable) for f in folders] == [
        ("INBOX", "inbox", 0, True),
        ("Entwürfe", "drafts", 0, True),
        ("Gesendete Elemente", "sent", 0, True),
        # A name holding the delimiter is a path: "X" below 'Kunde "A" '.
        ("X", None, 1, True),
        ("Projekte", None, 0, False),
        ("Neubau", None, 1, True),
    ]
    assert folders[3].id == 'Kunde "A" / X'


# --- IMAP -----------------------------------------------------------------------------------


@pytest.fixture
def imap_server(monkeypatch: pytest.MonkeyPatch) -> FakeIMAP:
    server = FakeIMAP(
        {
            "INBOX": {
                3: ImapMessage(sample_message(subject="Alt"), {"\\Seen"}),
                9: ImapMessage(
                    sample_message(subject="Neu", attachment=("Plan.pdf", b"%PDF")),
                ),
            },
            "Sent": {},
            "Kunden Archiv": {},
        }
    )
    monkeypatch.setattr(imap, "connect", lambda *_args: server)
    return server


@pytest.fixture
def smtp_server(monkeypatch: pytest.MonkeyPatch) -> FakeSMTP:
    server = FakeSMTP()
    monkeypatch.setattr(smtp, "connect", lambda *_args: server)
    return server


def imap_box(*, outgoing_server: ServerSettings | None = SMTP_SERVER) -> ImapMailbox:
    return ImapMailbox(
        incoming=SERVER,
        password="secret",
        outgoing=outgoing_server,
        outgoing_password="secret",
        save_sent=True,
        policy=NetPolicy(ports=PORTS),
        max_message_bytes=1_000_000,
    )


async def test_imap_folders_with_counts(imap_server: FakeIMAP) -> None:
    folders = await imap_box().folders()
    assert [(f.id, f.role, f.unread, f.total) for f in folders] == [
        ("INBOX", "inbox", 1, 2),
        ("Sent", "sent", 0, 0),
        ("Kunden Archiv", None, 0, 0),
        ("Projekte", None, None, None),
    ]
    assert imap_server.logged_out


@pytest.mark.parametrize("flags_after", [False, True])
async def test_imap_messages_newest_first(imap_server: FakeIMAP, flags_after: bool) -> None:
    imap_server.flags_after = flags_after
    page = await imap_box().messages("INBOX", page=0, page_size=50, unread_only=False, query="")
    assert [(m.id, m.subject, m.unread) for m in page.items] == [
        ("9", "Neu", True),
        ("3", "Alt", False),
    ]
    assert page.items[0].has_attachments
    assert page.items[0].sender is not None
    assert page.items[0].sender.email == "bernd.brandt@lieferant.example"
    assert (page.total, page.has_more) == (2, False)
    assert imap_server.readonly  # listing never changes read marks


async def test_imap_unread_filter_paging_and_search(imap_server: FakeIMAP) -> None:
    box = imap_box()
    unread = await box.messages("INBOX", page=0, page_size=50, unread_only=True, query="")
    assert [m.id for m in unread.items] == ["9"]
    first = await box.messages("INBOX", page=0, page_size=1, unread_only=False, query="")
    assert ([m.id for m in first.items], first.has_more) == (["9"], True)
    found = await box.messages("INBOX", page=0, page_size=50, unread_only=False, query="Alt")
    assert [m.id for m in found.items] == ["3"]
    await box.messages("INBOX", page=0, page_size=50, unread_only=False, query="Grüße")
    search = [c for c in imap_server.commands if c[0] == "SEARCH"][-1]
    assert search[1:3] == ("CHARSET", "UTF-8")


async def test_imap_message_marks_read_and_serves_attachments(imap_server: FakeIMAP) -> None:
    box = imap_box()
    peek = await box.message("INBOX", "9", mark_read=False)
    assert peek.unread and "\\Seen" not in imap_server.folders["INBOX"][9].flags
    detail = await box.message("INBOX", "9", mark_read=True)
    assert detail.subject == "Neu" and not detail.unread
    assert "\\Seen" in imap_server.folders["INBOX"][9].flags
    assert [a.name for a in detail.attachments] == ["Plan.pdf"]
    data = await box.attachment("INBOX", "9", "0")
    assert data.data == b"%PDF"
    await box.set_unread("INBOX", "9", True)
    assert "\\Seen" not in imap_server.folders["INBOX"][9].flags


async def test_imap_unknown_message_and_folder(imap_server: FakeIMAP) -> None:
    box = imap_box()
    with pytest.raises(MailError) as missing:
        await box.message("INBOX", "77", mark_read=True)
    assert missing.value.status == 404
    with pytest.raises(MailError) as folder:
        await box.messages("Nirgends", page=0, page_size=50, unread_only=False, query="")
    assert folder.value.code == "not_found"
    with pytest.raises(MailError):
        await box.message("INBOX", "1 OR 2", mark_read=True)


async def test_imap_large_message_shows_headers_only(imap_server: FakeIMAP) -> None:
    box = imap_box()
    box._max_bytes = 10
    detail = await box.message("INBOX", "9", mark_read=True)
    assert detail.too_large and detail.body == "" and detail.subject == "Neu"
    with pytest.raises(MailError) as exc:
        await box.attachment("INBOX", "9", "0")
    assert exc.value.code == "too_large"


async def test_imap_reply_is_threaded_filed_and_marked(
    imap_server: FakeIMAP, smtp_server: FakeSMTP
) -> None:
    refused = await imap_box().send(outgoing(bcc=["archiv@muster.example"]), ("INBOX", "9"))
    assert refused == []
    mime, sender, recipients = smtp_server.sent[0]
    assert sender == "lena.vogt@muster.example"
    assert recipients == ["bernd.brandt@lieferant.example", "archiv@muster.example"]
    assert mime["In-Reply-To"] == "<a1@lieferant.example>"
    assert imap_server.appended and imap_server.appended[0][0] == '"Sent"'
    assert b"archiv@muster.example" not in imap_server.appended[0][1]
    assert "\\Answered" in imap_server.folders["INBOX"][9].flags


async def test_imap_without_smtp_cannot_send(imap_server: FakeIMAP) -> None:
    box = imap_box(outgoing_server=None)
    assert not box.capabilities.send
    with pytest.raises(MailError) as exc:
        await box.send(outgoing(), None)
    assert exc.value.code == "send_not_configured"


# --- POP3 -----------------------------------------------------------------------------------


class Flags:
    def __init__(self) -> None:
        self.marks: set[str] = set()

    async def seen(self) -> set[str]:
        return set(self.marks)

    async def mark(self, uids: list[str], seen: bool) -> None:
        if seen:
            self.marks.update(uids)
        else:
            self.marks.difference_update(uids)

    async def forget_except(self, present: set[str]) -> None:
        self.marks &= present


async def test_pop3_lists_reads_and_keeps_marks_locally(
    monkeypatch: pytest.MonkeyPatch, smtp_server: FakeSMTP
) -> None:
    server = FakePOP3(
        [
            ("uid-a", sample_message(subject="Erste")),
            ("uid-b", sample_message(subject="Zweite", attachment=("Plan.pdf", b"%PDF"))),
        ]
    )
    monkeypatch.setattr(pop3, "connect", lambda *_args: server)
    flags = Flags()
    flags.marks = {"uid-a", "gone"}
    box = Pop3Mailbox(
        incoming=ServerSettings(host="pop.muster.example", port=995, username="lena"),
        password="secret",
        outgoing=SMTP_SERVER,
        outgoing_password="secret",
        policy=NetPolicy(ports=PORTS),
        max_message_bytes=1_000_000,
        flags=flags,
    )
    assert not box.capabilities.folders and not box.capabilities.search

    folders = await box.folders()
    assert [(f.id, f.role, f.total, f.unread) for f in folders] == [("INBOX", "inbox", 2, 1)]
    page = await box.messages("INBOX", page=0, page_size=50, unread_only=False, query="")
    assert [(m.id, m.subject, m.unread) for m in page.items] == [
        ("uid-b", "Zweite", True),
        ("uid-a", "Erste", False),
    ]
    assert flags.marks == {"uid-a"}  # marks of deleted messages are dropped

    detail = await box.message("INBOX", "uid-b", mark_read=True)
    assert detail.subject == "Zweite" and not detail.unread
    assert flags.marks == {"uid-a", "uid-b"}
    assert (await box.attachment("INBOX", "uid-b", "0")).data == b"%PDF"
    unread = await box.messages("INBOX", page=0, page_size=50, unread_only=True, query="")
    assert unread.items == []
    await box.set_unread("INBOX", "uid-a", True)
    assert flags.marks == {"uid-b"}

    with pytest.raises(MailError) as search:
        await box.messages("INBOX", page=0, page_size=50, unread_only=False, query="x")
    assert search.value.code == "search_not_supported"
    with pytest.raises(MailError):
        await box.messages("Archiv", page=0, page_size=50, unread_only=False, query="")

    await box.send(outgoing(), ("INBOX", "uid-b"))
    assert smtp_server.sent[0][0]["In-Reply-To"] == "<a1@lieferant.example>"


def test_smtp_reports_partly_refused_recipients(monkeypatch: pytest.MonkeyPatch) -> None:
    server = FakeSMTP(refused={"weg@lieferant.example": (550, b"no such user")})
    monkeypatch.setattr(smtp, "connect", lambda *_args: server)
    refused = smtp._send(
        SMTP_SERVER,
        "secret",
        NetPolicy(ports=PORTS),
        __import__("email.message").message.EmailMessage(),
        outgoing(to=["bernd.brandt@lieferant.example", "weg@lieferant.example"]),
    )
    assert refused == ["weg@lieferant.example"]


# --- network policy -------------------------------------------------------------------------


def _resolving(monkeypatch: pytest.MonkeyPatch, *addresses: str) -> None:
    def fake(host: str, port: int, *args: Any, **kwargs: Any) -> list[Any]:
        if host == "unknown.example":
            raise socket.gaierror("not found")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)) for a in addresses]

    monkeypatch.setattr(socket, "getaddrinfo", fake)


def test_policy_refuses_private_addresses_ports_and_plain_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    policy = NetPolicy(ports=PORTS)
    _resolving(monkeypatch, "203.0.113.5")
    # 203.0.113.0/24 is documentation space, not global.
    with pytest.raises(MailError) as private:
        policy.resolve("mail.example", 993, "ssl")
    assert private.value.code == "host_not_allowed"

    _resolving(monkeypatch, "8.8.8.8", "10.0.0.5")
    with pytest.raises(MailError):
        policy.resolve("mixed.example", 993, "ssl")
    _resolving(monkeypatch, "::ffff:127.0.0.1")
    with pytest.raises(MailError):
        policy.resolve("mapped.example", 993, "ssl")

    _resolving(monkeypatch, "8.8.8.8")
    assert policy.resolve("mail.example", 993, "ssl") == "8.8.8.8"
    with pytest.raises(MailError) as port:
        policy.resolve("mail.example", 5432, "ssl")
    assert port.value.code == "port_not_allowed"
    with pytest.raises(MailError) as plain:
        policy.resolve("mail.example", 143, "none")
    assert plain.value.code == "plaintext_not_allowed"
    with pytest.raises(MailError) as unknown:
        policy.resolve("unknown.example", 993, "ssl")
    assert unknown.value.code == "host_unknown"

    internal = NetPolicy(ports=PORTS, allow_private=True, allow_plaintext=True)
    _resolving(monkeypatch, "10.0.0.5")
    assert internal.resolve("mail.intern.example", 143, "none") == "10.0.0.5"


def test_policy_host_allowlist() -> None:
    policy = NetPolicy(ports=PORTS, hosts=("mail.muster.example", ".partner.example"))
    assert policy.host_allowed("MAIL.muster.example")
    assert policy.host_allowed("imap.partner.example")
    assert policy.host_allowed("partner.example")
    assert not policy.host_allowed("evilpartner.example")
    assert not policy.host_allowed("muster.example")


def test_errors_are_translated() -> None:
    import imaplib
    import ssl

    assert translate(socket.gaierror()).code == "host_unknown"
    assert translate(TimeoutError()).code == "timeout"
    assert translate(ConnectionRefusedError(111, "refused")).code == "connect_failed"
    assert translate(ssl.SSLCertVerificationError("bad")).code == "tls_certificate"
    assert translate(imaplib.IMAP4.error("BAD")).code == "protocol_error"
    assert translate(RuntimeError()).code == "protocol_error"
