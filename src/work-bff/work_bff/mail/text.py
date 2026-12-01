"""Reading RFC 5322 messages into what the reading pane shows, and building outgoing ones.

The reading pane shows text only. HTML mail is converted to text here: no markup, no styles,
no remote images (which would tell the sender that the mail was opened), links written out with
their address so the person sees where they lead.
"""

from __future__ import annotations

import email
import email.policy
import email.utils
import mimetypes
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from email.headerregistry import Address as HeaderAddress
from email.message import EmailMessage, Message
from html.parser import HTMLParser
from typing import Any

from work_bff.mail.model import Address, AttachmentData, AttachmentInfo, MessageDetail, Outgoing

_POLICY = email.policy.default
BODY_MAX_CHARS = 200_000
PREVIEW_CHARS = 160


# --- headers --------------------------------------------------------------------------------


def parse_headers(raw: bytes) -> EmailMessage:
    message = email.message_from_bytes(raw, policy=_POLICY)
    assert isinstance(message, EmailMessage)  # noqa: S101 - guaranteed by policy.default
    return message


def parse(raw: bytes) -> EmailMessage:
    return parse_headers(raw)


def header_text(message: Message, name: str) -> str:
    try:
        value = message.get(name)
    except Exception:  # malformed header: fall back to the raw value
        value = message.get_all(name, failobj=[""])[0] if message.get_all(name) else ""
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def addresses(message: Message, name: str) -> list[Address]:
    try:
        header: Any = message.get(name)
    except Exception:
        header = None
    result: list[Address] = []
    if header is not None and hasattr(header, "addresses"):
        try:
            for item in header.addresses:
                if item.addr_spec or item.display_name:
                    result.append(Address(name=item.display_name or "", email=item.addr_spec or ""))
            return result
        except Exception:
            result = []
    raw = [str(v) for v in message.get_all(name, failobj=[])]
    for display, addr in email.utils.getaddresses(raw):
        if addr or display:
            result.append(Address(name=display, email=addr))
    return result


def first_address(message: Message, name: str) -> Address | None:
    found = addresses(message, name)
    return found[0] if found else None


def header_date(message: Message) -> datetime | None:
    raw = header_text(message, "Date")
    if not raw:
        return None
    try:
        value = email.utils.parsedate_to_datetime(raw)
    except (TypeError, ValueError, IndexError):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def has_attachments_hint(message: Message) -> bool:
    """From the headers alone: multipart/mixed (or a single non-text part) usually has files."""
    content_type = header_text(message, "Content-Type").lower()
    if not content_type:
        return False
    main = content_type.split(";", 1)[0].strip()
    return main == "multipart/mixed" or main.startswith(("application/", "image/", "audio/"))


def reply_headers(message: Message) -> tuple[str | None, str | None]:
    """In-Reply-To and References for an answer to `message` (RFC 5322 §3.6.4)."""
    message_id = header_text(message, "Message-ID") or None
    references = header_text(message, "References")
    if message_id:
        references = f"{references} {message_id}".strip()
    return message_id, references or None


# --- body -----------------------------------------------------------------------------------


def _decoded(part: Message) -> str:
    try:
        content = part.get_content()  # type: ignore[attr-defined]
        if isinstance(content, str):
            return content
    except (LookupError, UnicodeError, KeyError, ValueError, AssertionError):
        pass
    payload = part.get_payload(decode=True)
    if not isinstance(payload, bytes):
        return ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, "replace")
    except LookupError:
        return payload.decode("utf-8", "replace")


def _unflow(text: str, delsp: bool) -> str:
    """format=flowed (RFC 3676): a line ending in a space continues on the next line."""
    out: list[str] = []
    buffer = ""
    buffer_quote = ""
    for line in text.split("\n"):
        line = line.rstrip("\r")
        quote = re.match(r"^>+", line)
        depth = quote.group(0) if quote else ""
        content = line[len(depth) :]
        if content.startswith(" "):
            content = content[1:]  # space stuffing
        if buffer and depth != buffer_quote:
            out.append(buffer_quote + (" " if buffer_quote else "") + buffer)
            buffer = ""
        buffer_quote = depth
        if content.endswith(" ") and content != "-- ":
            buffer += content[:-1] if delsp else content
            continue
        buffer += content
        out.append(depth + (" " if depth else "") + buffer)
        buffer = ""
    if buffer:
        out.append(buffer_quote + (" " if buffer_quote else "") + buffer)
    return "\n".join(out)


def body_text(message: EmailMessage) -> tuple[str, str, EmailMessage | None]:
    """The text to show, where it came from (text, html, none) and the part it came from."""
    try:
        part = message.get_body(preferencelist=("plain", "html"))
    except Exception:
        part = None
    if part is None:
        if message.get_content_maintype() == "text" and not message.is_multipart():
            part = message
        else:
            return "", "none", None
    assert isinstance(part, EmailMessage)  # noqa: S101 - parts follow the message's policy
    content = _decoded(part)
    if part.get_content_subtype() == "html":
        return html_to_text(content), "html", part
    if (part.get_param("format") or "").lower() == "flowed":  # type: ignore[union-attr]
        delsp = str(part.get_param("delsp") or "").lower() == "yes"
        content = _unflow(content, delsp)
    return normalize_text(content), "text", part


def normalize_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[^\S\n]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip("\n")


def preview(text: str) -> str:
    flat = re.sub(r"\s+", " ", text).strip()
    return flat[:PREVIEW_CHARS]


# --- attachments ----------------------------------------------------------------------------


def _walk(part: Message) -> Iterator[Message]:
    # A forwarded message is one attachment, not a set of parts of its own.
    if part.get_content_type() == "message/rfc822":
        yield part
        return
    if part.is_multipart():
        for sub in part.get_payload():
            if isinstance(sub, Message):
                yield from _walk(sub)
        return
    yield part


def attachment_parts(message: EmailMessage, body: Message | None) -> list[Message]:
    parts: list[Message] = []
    for part in _walk(message):
        if part is body or part is message:
            continue
        content_type = part.get_content_type()
        disposition = part.get_content_disposition()
        if disposition == "attachment" or part.get_filename():
            parts.append(part)
        elif content_type in ("text/plain", "text/html"):
            # The other alternative of the body (HTML beside plain text) is not a file.
            continue
        elif not content_type.startswith("multipart/"):
            parts.append(part)
    return parts


def _attachment_bytes(part: Message) -> bytes:
    if part.get_content_type() == "message/rfc822":
        inner = part.get_payload()
        if isinstance(inner, list) and inner and isinstance(inner[0], Message):
            return inner[0].as_bytes(policy=_POLICY)
        return b""
    payload = part.get_payload(decode=True)
    return payload if isinstance(payload, bytes) else b""


def _attachment_name(part: Message, index: int) -> str:
    name = ""
    try:
        name = part.get_filename() or ""
    except Exception:
        name = ""
    if not name and part.get_content_type() == "message/rfc822":
        inner = part.get_payload()
        if isinstance(inner, list) and inner and isinstance(inner[0], Message):
            name = (header_text(inner[0], "Subject") or "message") + ".eml"
    name = re.sub(r"[\x00-\x1f\x7f/\\]+", "_", name).strip(" .")
    if not name:
        extension = mimetypes.guess_extension(part.get_content_type()) or ".bin"
        name = f"attachment-{index + 1}{extension}"
    return name[:200]


def attachments(message: EmailMessage, body: Message | None) -> list[AttachmentInfo]:
    result = []
    for index, part in enumerate(attachment_parts(message, body)):
        result.append(
            AttachmentInfo(
                id=str(index),
                name=_attachment_name(part, index),
                content_type=part.get_content_type(),
                size=len(_attachment_bytes(part)),
                inline=part.get_content_disposition() == "inline",
            )
        )
    return result


def attachment(raw: bytes, attachment_id: str) -> AttachmentData | None:
    message = parse(raw)
    _, _, body = body_text(message)
    parts = attachment_parts(message, body)
    if not attachment_id.isdigit() or int(attachment_id) >= len(parts):
        return None
    index = int(attachment_id)
    part = parts[index]
    return AttachmentData(
        name=_attachment_name(part, index),
        content_type=part.get_content_type(),
        data=_attachment_bytes(part),
    )


# --- whole message --------------------------------------------------------------------------


def detail(
    raw: bytes,
    *,
    message_id: str,
    unread: bool = False,
    flagged: bool = False,
    answered: bool = False,
    size: int | None = None,
    fallback_date: datetime | None = None,
) -> MessageDetail:
    message = parse(raw)
    text, source, body = body_text(message)
    truncated = len(text) > BODY_MAX_CHARS
    files = attachments(message, body)
    return MessageDetail(
        id=message_id,
        subject=header_text(message, "Subject"),
        sender=first_address(message, "From"),
        to=addresses(message, "To"),
        cc=addresses(message, "Cc"),
        reply_to=addresses(message, "Reply-To"),
        date=header_date(message) or fallback_date,
        unread=unread,
        flagged=flagged,
        answered=answered,
        has_attachments=bool(files),
        size=size if size is not None else len(raw),
        preview=preview(text),
        body=text[:BODY_MAX_CHARS],
        body_source=source,  # type: ignore[arg-type]
        truncated=truncated,
        attachments=files,
    )


def headers_only(
    raw_headers: bytes,
    *,
    message_id: str,
    unread: bool = False,
    flagged: bool = False,
    answered: bool = False,
    size: int | None = None,
    fallback_date: datetime | None = None,
) -> MessageDetail:
    message = parse_headers(raw_headers)
    return MessageDetail(
        id=message_id,
        subject=header_text(message, "Subject"),
        sender=first_address(message, "From"),
        to=addresses(message, "To"),
        cc=addresses(message, "Cc"),
        reply_to=addresses(message, "Reply-To"),
        date=header_date(message) or fallback_date,
        unread=unread,
        flagged=flagged,
        answered=answered,
        has_attachments=has_attachments_hint(message),
        size=size,
        body="",
        body_source="none",
        too_large=True,
    )


# --- HTML to text ---------------------------------------------------------------------------

_BLOCK = frozenset(
    {
        "address", "article", "aside", "blockquote", "center", "dd", "div", "dl", "dt",
        "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5",
        "h6", "header", "hr", "li", "main", "nav", "ol", "p", "pre", "section", "table",
        "tbody", "thead", "tfoot", "tr", "ul",
    }
)  # fmt: skip
_SKIP = frozenset({"head", "script", "style", "template", "title", "noscript", "svg"})


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0
        self.pre = 0
        self.links: list[tuple[str, int]] = []
        self.quote = 0

    def _newline(self, count: int = 1) -> None:
        text = "".join(self.out)
        trailing = len(text) - len(text.rstrip("\n"))
        if text and trailing < count:
            self.out.append("\n" * (count - trailing))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP:
            self.skip += 1
            return
        if self.skip:
            return
        if tag == "br":
            self.out.append("\n")
        elif tag in ("p", "h1", "h2", "h3", "h4", "h5", "h6", "table", "blockquote", "ul", "ol"):
            self._newline(2)
        elif tag in _BLOCK:
            self._newline()
        if tag == "li":
            self.out.append("• ")
        elif tag in ("td", "th"):
            self.out.append("  ")
        elif tag == "hr":
            self.out.append("―" * 12)
            self._newline()
        elif tag == "pre":
            self.pre += 1
        elif tag == "blockquote":
            self.quote += 1
        elif tag == "a":
            href = dict(attrs).get("href") or ""
            self.links.append((href.strip(), len("".join(self.out))))

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            return
        if tag == "pre":
            self.pre = max(0, self.pre - 1)
        if tag == "blockquote":
            self.quote = max(0, self.quote - 1)
        if tag == "a" and self.links:
            href, start = self.links.pop()
            label = "".join(self.out)[start:].strip()
            if href.lower().startswith(("http://", "https://")) and href != label:
                self.out.append(f" <{href}>")
            elif href.lower().startswith("mailto:") and href[7:] != label:
                self.out.append(f" <{href[7:]}>")
        if tag in ("p", "h1", "h2", "h3", "h4", "h5", "h6", "table", "blockquote", "ul", "ol"):
            self._newline(2)
        elif tag in _BLOCK:
            self._newline()

    def handle_data(self, data: str) -> None:
        if self.skip:
            return
        if not self.pre:
            data = re.sub(r"\s+", " ", data)
            text = "".join(self.out)
            if not text or text.endswith(("\n", " ")):
                data = data.lstrip(" ")
        if self.quote and data:
            data = data.replace("\n", "\n" + "> " * self.quote)
            text = "".join(self.out)
            if not text or text.endswith("\n"):
                data = "> " * self.quote + data
        self.out.append(data)


def html_to_text(html: str) -> str:
    parser = _TextExtractor()
    try:
        parser.feed(html)
        parser.close()
    except (AssertionError, ValueError):
        pass
    text = "".join(parser.out).replace("\xa0", " ")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n[ \t]+", "\n", text)
    return normalize_text(text)


# --- outgoing -------------------------------------------------------------------------------


def build(
    out: Outgoing,
    *,
    in_reply_to: str | None = None,
    references: str | None = None,
) -> EmailMessage:
    message = EmailMessage(policy=_POLICY)
    domain = out.from_address.rsplit("@", 1)[-1] or "localhost"
    message["From"] = HeaderAddress(display_name=out.from_name, addr_spec=out.from_address)
    message["To"] = ", ".join(out.to)
    if out.cc:
        message["Cc"] = ", ".join(out.cc)
    message["Subject"] = out.subject
    message["Date"] = email.utils.formatdate(localtime=True)
    message["Message-ID"] = email.utils.make_msgid(domain=domain)
    if in_reply_to:
        message["In-Reply-To"] = in_reply_to
    if references:
        message["References"] = references
    # quoted-printable: 7-bit safe for servers without 8BITMIME, still readable as source.
    message.set_content(out.body, cte="quoted-printable")
    return message
