"""POP3 mailbox (RFC 1939) with sending through SMTP.

POP3 knows one folder and no read marks. work-bff keeps the marks per account (`mail_seen`),
and it never deletes a message on the server. Messages are identified by their UIDL.
"""

from __future__ import annotations

import contextlib
import poplib
from collections.abc import Callable, Iterator
from typing import Any, Protocol, TypeVar

import anyio

from work_bff.mail import smtp, text
from work_bff.mail.model import (
    AttachmentData,
    Capabilities,
    Folder,
    MailError,
    MessageDetail,
    MessagePage,
    MessageSummary,
    Outgoing,
)
from work_bff.mail.net import NetPolicy, PinnedPOP3, PinnedPOP3SSL, translate
from work_bff.mail.settings import ServerSettings

T = TypeVar("T")
INBOX = "INBOX"


class LocalFlags(Protocol):
    """Read marks kept by work-bff for one account."""

    async def seen(self) -> set[str]: ...

    async def mark(self, uids: list[str], seen: bool) -> None: ...

    async def forget_except(self, present: set[str]) -> None:
        """Drop marks of messages no longer on the server."""


def connect(server: ServerSettings, password: str, policy: NetPolicy) -> poplib.POP3:
    address = policy.resolve(server.host, server.port, server.security)
    conn: poplib.POP3
    if server.security == "ssl":
        conn = PinnedPOP3SSL(
            server.host,
            server.port,
            address=address,
            context=policy.ssl_context(),
            timeout=policy.timeout,
        )
    else:
        conn = PinnedPOP3(server.host, server.port, address=address, timeout=policy.timeout)
        if server.security == "starttls":
            try:
                conn.stls(context=policy.ssl_context())
            except poplib.error_proto as exc:
                with contextlib.suppress(Exception):
                    conn.close()
                raise MailError("starttls_unsupported", str(exc), status=422) from exc
    try:
        conn.user(server.username)
        conn.pass_(password)
    except poplib.error_proto as exc:
        with contextlib.suppress(Exception):
            conn.close()
        raise MailError("auth_failed", _text(exc.args), status=422) from exc
    return conn


def _text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    if isinstance(value, list | tuple):
        return " ".join(_text(v) for v in value)
    return str(value)


def parse_uidl(lines: list[bytes]) -> list[tuple[int, str]]:
    """`UIDL` lines "1 abc" as (message number, uid), in the server's order (oldest first)."""
    result: list[tuple[int, str]] = []
    for line in lines:
        parts = line.decode("utf-8", "replace").split()
        if len(parts) >= 2 and parts[0].isdigit():
            result.append((int(parts[0]), parts[1]))
    return result


def parse_sizes(lines: list[bytes]) -> dict[int, int]:
    sizes: dict[int, int] = {}
    for line in lines:
        parts = line.split()
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            sizes[int(parts[0])] = int(parts[1])
    return sizes


class Pop3Mailbox:
    def __init__(
        self,
        *,
        incoming: ServerSettings,
        password: str,
        outgoing: ServerSettings | None,
        outgoing_password: str,
        policy: NetPolicy,
        max_message_bytes: int,
        flags: LocalFlags,
    ) -> None:
        self._server = incoming
        self._password = password
        self._outgoing = outgoing
        self._outgoing_password = outgoing_password
        self._policy = policy
        self._max_bytes = max_message_bytes
        self._flags = flags
        self.capabilities = Capabilities(
            folders=False, search=False, server_flags=False, send=outgoing is not None
        )

    async def _run(self, func: Callable[..., T], *args: Any) -> T:
        def call() -> T:
            try:
                return func(*args)
            except Exception as exc:
                raise translate(exc) from exc

        return await anyio.to_thread.run_sync(call)

    @contextlib.contextmanager
    def _open(self) -> Iterator[poplib.POP3]:
        conn = connect(self._server, self._password, self._policy)
        try:
            yield conn
        finally:
            with contextlib.suppress(Exception):
                conn.quit()

    @staticmethod
    def _folder(folder: str) -> None:
        if folder != INBOX:
            raise MailError("not_found", status=404)

    @staticmethod
    def _index(conn: poplib.POP3) -> tuple[list[tuple[int, str]], dict[int, int]]:
        _, uidl, _ = conn.uidl()
        _, sizes, _ = conn.list()
        return parse_uidl(uidl), parse_sizes(sizes)

    @staticmethod
    def _number(index: list[tuple[int, str]], uid: str) -> int:
        for number, found in index:
            if found == uid:
                return number
        raise MailError("not_found", status=404)

    async def check(self) -> None:
        await self._run(self._check)
        if self._outgoing is not None:
            await smtp.check(self._outgoing, self._outgoing_password, self._policy)

    def _check(self) -> None:
        with self._open() as conn:
            conn.stat()

    async def folders(self) -> list[Folder]:
        seen = await self._flags.seen()
        index, _ = await self._run(self._listing)
        uids = {uid for _, uid in index}
        return [
            Folder(
                id=INBOX,
                name="INBOX",
                role="inbox",
                total=len(uids),
                unread=len(uids - seen),
            )
        ]

    def _listing(self) -> tuple[list[tuple[int, str]], dict[int, int]]:
        with self._open() as conn:
            return self._index(conn)

    async def messages(
        self, folder: str, *, page: int, page_size: int, unread_only: bool, query: str
    ) -> MessagePage:
        self._folder(folder)
        if query:
            raise MailError("search_not_supported", status=400)
        seen = await self._flags.seen()
        page_data, total, present = await self._run(
            self._messages, page, page_size, unread_only, seen
        )
        await self._flags.forget_except(present)
        return MessagePage(
            items=page_data,
            total=total,
            page=page,
            page_size=page_size,
            has_more=(page + 1) * page_size < total,
        )

    def _messages(
        self, page: int, page_size: int, unread_only: bool, seen: set[str]
    ) -> tuple[list[MessageSummary], int, set[str]]:
        with self._open() as conn:
            index, sizes = self._index(conn)
            present = {uid for _, uid in index}
            newest_first = list(reversed(index))
            if unread_only:
                newest_first = [(n, uid) for n, uid in newest_first if uid not in seen]
            chunk = newest_first[page * page_size : (page + 1) * page_size]
            items: list[MessageSummary] = []
            for number, uid in chunk:
                _, lines, _ = conn.top(number, 0)
                headers = text.parse_headers(b"\r\n".join(lines) + b"\r\n")
                items.append(
                    MessageSummary(
                        id=uid,
                        subject=text.header_text(headers, "Subject"),
                        sender=text.first_address(headers, "From"),
                        to=text.addresses(headers, "To"),
                        date=text.header_date(headers),
                        unread=uid not in seen,
                        has_attachments=text.has_attachments_hint(headers),
                        size=sizes.get(number),
                    )
                )
            # Servers number messages in arrival order, oldest first, but RFC 1939 does not
            # promise it (some test servers count the other way): the page is shown by date.
            items.sort(key=lambda m: m.date.timestamp() if m.date else 0.0, reverse=True)
            return items, len(newest_first), present

    async def message(self, folder: str, message_id: str, *, mark_read: bool) -> MessageDetail:
        self._folder(folder)
        seen = await self._flags.seen()
        result = await self._run(self._message, message_id)
        result.unread = message_id not in seen
        if mark_read and result.unread:
            await self._flags.mark([message_id], True)
            result.unread = False
        return result

    def _message(self, uid: str) -> MessageDetail:
        with self._open() as conn:
            index, sizes = self._index(conn)
            number = self._number(index, uid)
            size = sizes.get(number)
            if size is not None and size > self._max_bytes:
                _, lines, _ = conn.top(number, 0)
                return text.headers_only(b"\r\n".join(lines) + b"\r\n", message_id=uid, size=size)
            _, lines, _ = conn.retr(number)
            return text.detail(b"\r\n".join(lines) + b"\r\n", message_id=uid, size=size)

    async def set_unread(self, folder: str, message_id: str, unread: bool) -> None:
        self._folder(folder)
        await self._flags.mark([message_id], not unread)

    async def attachment(self, folder: str, message_id: str, attachment_id: str) -> AttachmentData:
        self._folder(folder)
        return await self._run(self._attachment, message_id, attachment_id)

    def _attachment(self, uid: str, attachment_id: str) -> AttachmentData:
        with self._open() as conn:
            index, sizes = self._index(conn)
            number = self._number(index, uid)
            if sizes.get(number, 0) > self._max_bytes:
                raise MailError("too_large", status=413)
            _, lines, _ = conn.retr(number)
        found = text.attachment(b"\r\n".join(lines) + b"\r\n", attachment_id)
        if found is None:
            raise MailError("not_found", status=404)
        return found

    async def send(self, message: Outgoing, reply_to: tuple[str, str] | None) -> list[str]:
        if self._outgoing is None:
            raise MailError("send_not_configured", status=409)
        in_reply_to = references = None
        if reply_to is not None:
            self._folder(reply_to[0])
            in_reply_to, references = await self._run(self._reply_headers, reply_to[1])
        mime = text.build(message, in_reply_to=in_reply_to, references=references)
        return await smtp.send(self._outgoing, self._outgoing_password, self._policy, mime, message)

    def _reply_headers(self, uid: str) -> tuple[str | None, str | None]:
        with self._open() as conn:
            index, _ = self._index(conn)
            _, lines, _ = conn.top(self._number(index, uid), 0)
        return text.reply_headers(text.parse_headers(b"\r\n".join(lines) + b"\r\n"))
