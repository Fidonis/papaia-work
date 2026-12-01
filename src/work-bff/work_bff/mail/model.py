"""What a mailbox returns and accepts, independent of the protocol.

Ids are the protocol's own (IMAP folder name and UID, POP3 UIDL, Graph ids); the API wraps them
into opaque path segments.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol

from pydantic import BaseModel, Field

FolderRole = Literal["inbox", "drafts", "sent", "archive", "junk", "trash"]
ROLE_ORDER: tuple[FolderRole, ...] = ("inbox", "drafts", "sent", "archive", "junk", "trash")


class MailError(Exception):
    """A mail operation failed; `code` goes to the browser, `detail` is the server's text."""

    def __init__(self, code: str, detail: str = "", status: int = 502) -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = clean_detail(detail)
        self.status = status


def clean_detail(text: str) -> str:
    """Server replies are shown to the person: printable, short, no line breaks."""
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text).strip()
    return text[:240]


class Address(BaseModel):
    name: str = ""
    email: str = ""


class Folder(BaseModel):
    id: str
    name: str
    role: FolderRole | None = None
    depth: int = 0
    selectable: bool = True
    unread: int | None = None
    total: int | None = None


class Capabilities(BaseModel):
    # More than one folder (POP3 knows the inbox only).
    folders: bool
    search: bool
    # Read marks kept by the server; POP3's are kept by work-bff.
    server_flags: bool
    send: bool


class MessageSummary(BaseModel):
    id: str
    subject: str = ""
    sender: Address | None = None
    to: list[Address] = Field(default_factory=list)
    date: datetime | None = None
    unread: bool = False
    flagged: bool = False
    answered: bool = False
    has_attachments: bool = False
    size: int | None = None
    preview: str = ""


class AttachmentInfo(BaseModel):
    id: str
    name: str
    content_type: str
    size: int | None = None
    inline: bool = False


class MessageDetail(MessageSummary):
    cc: list[Address] = Field(default_factory=list)
    reply_to: list[Address] = Field(default_factory=list)
    body: str = ""
    # html: the text was converted from HTML; none: the message has no text part.
    body_source: Literal["text", "html", "none"] = "text"
    # The body was cut at the display limit.
    truncated: bool = False
    # The message is larger than the configured limit; only its headers were read.
    too_large: bool = False
    attachments: list[AttachmentInfo] = Field(default_factory=list)


class MessagePage(BaseModel):
    items: list[MessageSummary]
    # None where the server cannot tell (a search on outlook.com).
    total: int | None
    page: int
    page_size: int
    has_more: bool


@dataclass(frozen=True, slots=True)
class AttachmentData:
    name: str
    content_type: str
    data: bytes = field(repr=False)


@dataclass(frozen=True, slots=True)
class Outgoing:
    from_name: str
    from_address: str
    to: list[str]
    cc: list[str]
    bcc: list[str]
    subject: str
    body: str = field(repr=False)

    @property
    def recipients(self) -> list[str]:
        return [*self.to, *self.cc, *self.bcc]


class Mailbox(Protocol):
    """One account, opened for one request."""

    capabilities: Capabilities

    async def check(self) -> None:
        """Sign in to every server of the account; raises MailError when that fails."""

    async def folders(self) -> list[Folder]: ...

    async def messages(
        self, folder: str, *, page: int, page_size: int, unread_only: bool, query: str
    ) -> MessagePage: ...

    async def message(self, folder: str, message_id: str, *, mark_read: bool) -> MessageDetail: ...

    async def set_unread(self, folder: str, message_id: str, unread: bool) -> None: ...

    async def attachment(
        self, folder: str, message_id: str, attachment_id: str
    ) -> AttachmentData: ...

    async def send(self, message: Outgoing, reply_to: tuple[str, str] | None) -> list[str]:
        """Send; `reply_to` (folder, message id) threads the message as an answer.

        Returns the recipients the server refused while it accepted the others.
        """
