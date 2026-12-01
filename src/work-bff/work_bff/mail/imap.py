"""IMAP mailbox (RFC 3501) with sending through SMTP.

imaplib blocks, so every operation runs in a worker thread with a connection of its own:
connect, sign in, work, log out. Nothing is cached between requests.
"""

from __future__ import annotations

import base64
import contextlib
import imaplib
import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, TypeVar

import anyio

from work_bff.mail import smtp, text
from work_bff.mail.model import (
    ROLE_ORDER,
    AttachmentData,
    Capabilities,
    Folder,
    FolderRole,
    MailError,
    MessageDetail,
    MessagePage,
    MessageSummary,
    Outgoing,
)
from work_bff.mail.net import NetPolicy, PinnedIMAP4, PinnedIMAP4SSL, translate
from work_bff.mail.settings import ServerSettings

T = TypeVar("T")

_HEADER_FIELDS = "FROM TO CC SUBJECT DATE MESSAGE-ID CONTENT-TYPE"
# STATUS is one round trip per folder; deeper trees show counts for the first folders only.
_STATUS_LIMIT = 40

_SPECIAL_USE: dict[str, FolderRole] = {
    "\\sent": "sent",
    "\\drafts": "drafts",
    "\\trash": "trash",
    "\\junk": "junk",
    "\\archive": "archive",
}
# Servers without SPECIAL-USE (RFC 6154): the usual names, last path segment.
_ROLE_NAMES: dict[str, FolderRole] = {
    "sent": "sent", "sent items": "sent", "sent messages": "sent", "sent mail": "sent",
    "gesendet": "sent", "gesendete objekte": "sent", "gesendete elemente": "sent",
    "drafts": "drafts", "draft": "drafts", "entwürfe": "drafts",
    "trash": "trash", "deleted items": "trash", "deleted messages": "trash",
    "papierkorb": "trash", "gelöschte elemente": "trash", "gelöschte objekte": "trash",
    "junk": "junk", "spam": "junk", "junk e-mail": "junk", "junk-e-mail": "junk",
    "archive": "archive", "archiv": "archive",
}  # fmt: skip


# --- protocol helpers -----------------------------------------------------------------------


def quote(value: str) -> str:
    if any(c in value for c in "\r\n\x00"):
        raise MailError("not_found", status=404)
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def decode_mutf7(name: str) -> str:
    """Folder names are modified UTF-7 (RFC 3501 §5.1.3): "Entw&APw-rfe" is "Entwürfe"."""
    out: list[str] = []
    i = 0
    while i < len(name):
        char = name[i]
        if char != "&":
            out.append(char)
            i += 1
            continue
        end = name.find("-", i)
        if end == -1:
            out.append(name[i:])
            break
        if end == i + 1:
            out.append("&")
        else:
            chunk = name[i + 1 : end].replace(",", "/")
            chunk += "=" * (-len(chunk) % 4)
            try:
                out.append(base64.b64decode(chunk).decode("utf-16-be"))
            except (ValueError, UnicodeDecodeError):
                out.append(name[i : end + 1])
        i = end + 1
    return "".join(out)


_LIST_LINE = re.compile(r'^\((?P<flags>[^)]*)\) (?P<delim>"(?:[^"\\]|\\.)*"|NIL) (?P<name>.*)$')


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] == '"':
        return re.sub(r"\\(.)", r"\1", value[1:-1])
    return value


@dataclass(slots=True)
class ListEntry:
    name: str
    delimiter: str | None
    flags: frozenset[str]


def parse_list(data: list[Any]) -> list[ListEntry]:
    entries: list[ListEntry] = []
    for item in data:
        if item is None:
            continue
        if isinstance(item, tuple):
            # The name came as a literal: (b'(\\HasNoChildren) "/" {11}', b'Folder name').
            line = bytes(item[0]).decode("utf-8", "replace")
            literal_name: str | None = bytes(item[1]).decode("utf-8", "replace")
        elif isinstance(item, bytes):
            if not item.strip():
                continue
            line = item.decode("utf-8", "replace")
            literal_name = None
        else:
            continue
        match = _LIST_LINE.match(line)
        if not match:
            continue
        name = literal_name if literal_name is not None else _unquote(match["name"])
        delimiter = None if match["delim"] == "NIL" else _unquote(match["delim"])
        flags = frozenset(f.lower() for f in match["flags"].split())
        entries.append(ListEntry(name=name, delimiter=delimiter or None, flags=flags))
    return entries


def _role(entry: ListEntry) -> FolderRole | None:
    if entry.name.upper() == "INBOX":
        return "inbox"
    for flag, role in _SPECIAL_USE.items():
        if flag in entry.flags:
            return role
    last = entry.name.rsplit(entry.delimiter, 1)[-1] if entry.delimiter else entry.name
    return _ROLE_NAMES.get(decode_mutf7(last).strip().lower())


def folders_from_list(entries: list[ListEntry]) -> list[Folder]:
    result: list[Folder] = []
    taken: set[str] = set()
    for entry in entries:
        if "\\nonexistent" in entry.flags:
            continue
        role = _role(entry)
        # One folder per role: the first one the server names (SPECIAL-USE wins by order below).
        if role in taken:
            role = None
        if role:
            taken.add(role)
        parts = entry.name.split(entry.delimiter) if entry.delimiter else [entry.name]
        result.append(
            Folder(
                id=entry.name,
                name=decode_mutf7(parts[-1]).strip() or entry.name,
                role=role,
                depth=len(parts) - 1,
                selectable="\\noselect" not in entry.flags,
            )
        )

    def order(folder: Folder) -> tuple[int, str]:
        if folder.role:
            return ROLE_ORDER.index(folder.role), ""
        return len(ROLE_ORDER), decode_mutf7(folder.id).lower()

    result.sort(key=order)
    for folder in result:
        if folder.role:
            folder.depth = 0
    return result


@dataclass(slots=True)
class FetchItem:
    meta: bytes
    literal: bytes | None = None
    uid: int | None = None
    flags: frozenset[str] = field(default_factory=frozenset)
    size: int | None = None
    internal_date: datetime | None = None


_UID = re.compile(rb"UID (\d+)")
_FLAGS = re.compile(rb"FLAGS \(([^)]*)\)")
_SIZE = re.compile(rb"RFC822\.SIZE (\d+)")
_INTERNALDATE = re.compile(rb'INTERNALDATE "([^"]+)"')
_STATUS_ITEM = re.compile(rb"(MESSAGES|UNSEEN) (\d+)")


def parse_fetch(data: list[Any]) -> list[FetchItem]:
    """FETCH responses: tuples carry a literal, plain bytes continue or stand on their own."""
    items: list[FetchItem] = []
    current: FetchItem | None = None
    for entry in data:
        if isinstance(entry, tuple):
            meta = bytes(entry[0])
            if current is not None and meta.startswith(b" "):
                current.meta += meta  # a second literal of the same message
                continue
            current = FetchItem(meta=meta, literal=bytes(entry[1]))
            items.append(current)
        elif isinstance(entry, bytes):
            if current is not None and entry.startswith((b")", b" ")):
                current.meta += entry
            elif entry.strip():
                items.append(FetchItem(meta=entry))
                current = None
    for item in items:
        if match := _UID.search(item.meta):
            item.uid = int(match.group(1))
        if match := _FLAGS.search(item.meta):
            item.flags = frozenset(f.lower() for f in match.group(1).decode().split())
        if match := _SIZE.search(item.meta):
            item.size = int(match.group(1))
        if match := _INTERNALDATE.search(item.meta):
            with contextlib.suppress(ValueError):
                item.internal_date = datetime.strptime(
                    match.group(1).decode().strip(), "%d-%b-%Y %H:%M:%S %z"
                )
    return [item for item in items if item.uid is not None]


def _ok(result: tuple[str, list[Any]], code: str = "protocol_error", status: int = 502) -> Any:
    typ, data = result
    if typ != "OK":
        raise MailError(code, " ".join(_as_text(d) for d in data if d), status=status)
    return data


def _as_text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    if isinstance(value, tuple):
        return " ".join(_as_text(v) for v in value)
    return str(value)


def connect(server: ServerSettings, password: str, policy: NetPolicy) -> imaplib.IMAP4:
    address = policy.resolve(server.host, server.port, server.security)
    conn: imaplib.IMAP4
    if server.security == "ssl":
        conn = PinnedIMAP4SSL(
            server.host,
            server.port,
            address=address,
            context=policy.ssl_context(),
            timeout=policy.timeout,
        )
    else:
        conn = PinnedIMAP4(server.host, server.port, address=address, timeout=policy.timeout)
        if server.security == "starttls":
            if "STARTTLS" not in conn.capabilities:
                with contextlib.suppress(Exception):
                    conn.shutdown()
                raise MailError("starttls_unsupported", status=422)
            conn.starttls(ssl_context=policy.ssl_context())
    try:
        credentials = server.username + password
        if not credentials.isascii() and "AUTH=PLAIN" in conn.capabilities:
            # LOGIN quotes ASCII only; AUTHENTICATE PLAIN carries UTF-8.
            token = f"\0{server.username}\0{password}".encode()
            conn.authenticate("PLAIN", lambda _challenge: token)
        else:
            conn.login(server.username, password)
    except (imaplib.IMAP4.error, UnicodeError) as exc:
        with contextlib.suppress(Exception):
            conn.shutdown()
        raise MailError("auth_failed", str(exc), status=422) from exc
    return conn


# --- mailbox --------------------------------------------------------------------------------


class ImapMailbox:
    def __init__(
        self,
        *,
        incoming: ServerSettings,
        password: str,
        outgoing: ServerSettings | None,
        outgoing_password: str,
        save_sent: bool,
        policy: NetPolicy,
        max_message_bytes: int,
    ) -> None:
        self._server = incoming
        self._password = password
        self._outgoing = outgoing
        self._outgoing_password = outgoing_password
        self._save_sent = save_sent
        self._policy = policy
        self._max_bytes = max_message_bytes
        self.capabilities = Capabilities(
            folders=True, search=True, server_flags=True, send=outgoing is not None
        )

    async def _run(self, func: Callable[..., T], *args: Any) -> T:
        def call() -> T:
            try:
                return func(*args)
            except Exception as exc:
                raise translate(exc) from exc

        return await anyio.to_thread.run_sync(call)

    @contextlib.contextmanager
    def _open(self) -> Iterator[imaplib.IMAP4]:
        conn = connect(self._server, self._password, self._policy)
        try:
            yield conn
        finally:
            with contextlib.suppress(Exception):
                conn.logout()

    @staticmethod
    def _select(conn: imaplib.IMAP4, folder: str, *, readonly: bool) -> None:
        _ok(conn.select(quote(folder), readonly=readonly), "not_found", 404)

    # --- check ---

    async def check(self) -> None:
        await self._run(self._check)
        if self._outgoing is not None:
            await smtp.check(self._outgoing, self._outgoing_password, self._policy)

    def _check(self) -> None:
        with self._open() as conn:
            _ok(conn.noop())

    # --- folders ---

    async def folders(self) -> list[Folder]:
        return await self._run(self._folders)

    def _list(self, conn: imaplib.IMAP4) -> list[Folder]:
        return folders_from_list(parse_list(_ok(conn.list('""', "*"))))

    def _folders(self) -> list[Folder]:
        with self._open() as conn:
            folders = self._list(conn)
            for folder in [f for f in folders if f.selectable][:_STATUS_LIMIT]:
                with contextlib.suppress(imaplib.IMAP4.error):
                    typ, data = conn.status(quote(folder.id), "(MESSAGES UNSEEN)")
                    if typ != "OK":
                        continue
                    found = dict(_STATUS_ITEM.findall(b" ".join(_flat(data))))
                    if b"MESSAGES" in found:
                        folder.total = int(found[b"MESSAGES"])
                    if b"UNSEEN" in found:
                        folder.unread = int(found[b"UNSEEN"])
            return folders

    # --- messages ---

    async def messages(
        self, folder: str, *, page: int, page_size: int, unread_only: bool, query: str
    ) -> MessagePage:
        return await self._run(self._messages, folder, page, page_size, unread_only, query)

    def _search(self, conn: imaplib.IMAP4, unread_only: bool, query: str) -> list[int]:
        criteria = ["UNSEEN"] if unread_only else []
        if query and query.isascii():
            result = conn.uid("SEARCH", *criteria, "TEXT", quote(query))
        elif query:
            # imaplib sends the literal after the last argument.
            conn.literal = query.encode("utf-8")  # type: ignore[assignment]
            result = conn.uid("SEARCH", "CHARSET", "UTF-8", *criteria, "TEXT")
        else:
            result = conn.uid("SEARCH", *(criteria or ["ALL"]))
        data = _ok(result)
        uids: set[int] = set()
        for line in data:
            if isinstance(line, bytes):
                uids.update(int(n) for n in line.split() if n.isdigit())
        return sorted(uids, reverse=True)

    def _messages(
        self, folder: str, page: int, page_size: int, unread_only: bool, query: str
    ) -> MessagePage:
        with self._open() as conn:
            self._select(conn, folder, readonly=True)
            uids = self._search(conn, unread_only, query)
            chunk = uids[page * page_size : (page + 1) * page_size]
            items: list[MessageSummary] = []
            if chunk:
                data = _ok(
                    conn.uid(
                        "FETCH",
                        ",".join(str(u) for u in chunk),
                        f"(UID FLAGS INTERNALDATE RFC822.SIZE BODY.PEEK[HEADER.FIELDS "
                        f"({_HEADER_FIELDS})])",
                    )
                )
                for item in parse_fetch(data):
                    if item.literal is None or item.uid not in chunk:
                        continue
                    headers = text.parse_headers(item.literal)
                    items.append(
                        MessageSummary(
                            id=str(item.uid),
                            subject=text.header_text(headers, "Subject"),
                            sender=text.first_address(headers, "From"),
                            to=text.addresses(headers, "To"),
                            date=text.header_date(headers) or item.internal_date,
                            unread="\\seen" not in item.flags,
                            flagged="\\flagged" in item.flags,
                            answered="\\answered" in item.flags,
                            has_attachments=text.has_attachments_hint(headers),
                            size=item.size,
                        )
                    )
            items.sort(key=lambda m: int(m.id), reverse=True)
            return MessagePage(
                items=items,
                total=len(uids),
                page=page,
                page_size=page_size,
                has_more=(page + 1) * page_size < len(uids),
            )

    # --- one message ---

    @staticmethod
    def _uid(message_id: str) -> str:
        if not message_id.isdigit():
            raise MailError("not_found", status=404)
        return message_id

    def _meta(self, conn: imaplib.IMAP4, uid: str) -> FetchItem:
        data = _ok(conn.uid("FETCH", uid, "(UID FLAGS RFC822.SIZE INTERNALDATE)"))
        for item in parse_fetch(data):
            if str(item.uid) == uid:
                return item
        raise MailError("not_found", status=404)

    def _fetch_raw(self, conn: imaplib.IMAP4, uid: str, section: str) -> bytes:
        data = _ok(conn.uid("FETCH", uid, f"(UID BODY.PEEK[{section}])"))
        for item in parse_fetch(data):
            if str(item.uid) == uid and item.literal is not None:
                return item.literal
        raise MailError("not_found", status=404)

    async def message(self, folder: str, message_id: str, *, mark_read: bool) -> MessageDetail:
        return await self._run(self._message, folder, self._uid(message_id), mark_read)

    def _message(self, folder: str, uid: str, mark_read: bool) -> MessageDetail:
        with self._open() as conn:
            self._select(conn, folder, readonly=not mark_read)
            meta = self._meta(conn, uid)
            unread = "\\seen" not in meta.flags
            flags = {
                "flagged": "\\flagged" in meta.flags,
                "answered": "\\answered" in meta.flags,
            }
            if meta.size is not None and meta.size > self._max_bytes:
                result = text.headers_only(
                    self._fetch_raw(conn, uid, "HEADER"),
                    message_id=uid,
                    unread=unread,
                    size=meta.size,
                    fallback_date=meta.internal_date,
                    **flags,
                )
            else:
                result = text.detail(
                    self._fetch_raw(conn, uid, ""),
                    message_id=uid,
                    unread=unread,
                    size=meta.size,
                    fallback_date=meta.internal_date,
                    **flags,
                )
            if mark_read and unread:
                _ok(conn.uid("STORE", uid, "+FLAGS.SILENT", "(\\Seen)"))
                result.unread = False
            return result

    async def set_unread(self, folder: str, message_id: str, unread: bool) -> None:
        await self._run(self._store, folder, self._uid(message_id), "\\Seen", not unread)

    def _store(self, folder: str, uid: str, flag: str, on: bool) -> None:
        with self._open() as conn:
            self._select(conn, folder, readonly=False)
            self._meta(conn, uid)
            _ok(conn.uid("STORE", uid, "+FLAGS.SILENT" if on else "-FLAGS.SILENT", f"({flag})"))

    async def attachment(self, folder: str, message_id: str, attachment_id: str) -> AttachmentData:
        return await self._run(self._attachment, folder, self._uid(message_id), attachment_id)

    def _attachment(self, folder: str, uid: str, attachment_id: str) -> AttachmentData:
        with self._open() as conn:
            self._select(conn, folder, readonly=True)
            meta = self._meta(conn, uid)
            if meta.size is not None and meta.size > self._max_bytes:
                raise MailError("too_large", status=413)
            found = text.attachment(self._fetch_raw(conn, uid, ""), attachment_id)
        if found is None:
            raise MailError("not_found", status=404)
        return found

    # --- sending ---

    async def send(self, message: Outgoing, reply_to: tuple[str, str] | None) -> list[str]:
        if self._outgoing is None:
            raise MailError("send_not_configured", status=409)
        in_reply_to = references = None
        if reply_to is not None:
            in_reply_to, references = await self._run(
                self._reply_headers, reply_to[0], self._uid(reply_to[1])
            )
        mime = text.build(message, in_reply_to=in_reply_to, references=references)
        refused = await smtp.send(
            self._outgoing, self._outgoing_password, self._policy, mime, message
        )
        # The mail is out; filing it is a courtesy that must not turn the send into an error.
        with contextlib.suppress(MailError):
            await self._run(self._after_send, mime.as_bytes(), reply_to)
        return refused

    def _reply_headers(self, folder: str, uid: str) -> tuple[str | None, str | None]:
        with self._open() as conn:
            self._select(conn, folder, readonly=True)
            raw = self._fetch_raw(conn, uid, "HEADER.FIELDS (MESSAGE-ID REFERENCES)")
        return text.reply_headers(text.parse_headers(raw))

    def _after_send(self, raw: bytes, reply_to: tuple[str, str] | None) -> None:
        with self._open() as conn:
            if self._save_sent:
                sent = next((f for f in self._list(conn) if f.role == "sent"), None)
                if sent is not None:
                    conn.append(
                        quote(sent.id), "(\\Seen)", imaplib.Time2Internaldate(time.time()), raw
                    )
            if reply_to is not None:
                with contextlib.suppress(MailError, imaplib.IMAP4.error):
                    self._select(conn, reply_to[0], readonly=False)
                    conn.uid("STORE", reply_to[1], "+FLAGS.SILENT", "(\\Answered)")


def _flat(data: list[Any]) -> list[bytes]:
    out: list[bytes] = []
    for item in data:
        if isinstance(item, bytes):
            out.append(item)
        elif isinstance(item, tuple):
            out.extend(bytes(i) for i in item)
    return out
