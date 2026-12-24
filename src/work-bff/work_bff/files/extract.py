"""The text of a document or picture, from the extraction service of the core (`papaia-extract`,
contract: docs/extraction.md of the core).

work-bff never parses a foreign file itself: it hands over the bytes, without a name, and gets
the text back, with the type the service detected from the content. While the service is not
there (no `WORK_EXTRACT_URL`, no connection, or 503) only text files are read: decoding text is
not parsing a document.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx

from work_bff.correlation import add_correlation_header

logger = logging.getLogger(__name__)

# The service asks its callers to allow at least 250 seconds for one request.
TIMEOUT = 260.0
# The files the service works on at once; a further one it refuses with 429.
PARALLEL = 2
BUSY_ATTEMPTS = 6
MAX_BUSY_WAIT = 10.0
# How long an answer of `GET /v1/limits`, also a failed one, stands before it is asked again,
# and how long the page that shows the limits waits for it.
LIMITS_FOR = 60.0
LIMITS_TIMEOUT = 2.0
# Refusals of the service that are about the file and reach the person under their own name.
_REFUSALS = frozenset(
    {
        "file_too_large",
        "too_many_pages",
        "too_many_scanned_pages",
        "image_too_large",
        "content_too_large",
        "unsupported_type",
        "encrypted",
        "unreadable",
        "timeout",
    }
)
# The types of Office documents are long: PowerPoint's has 73 characters.
_MEDIA_TYPE = re.compile(r"[A-Za-z0-9!#$&^_.+-]+/[A-Za-z0-9!#$&^_.+-]+")
# What `message_files.media_type` holds.
MEDIA_TYPE_MAX = 128
# The most text the service answers with; a text file read here is cut at the same length.
MAX_TEXT_CHARS = 2_000_000
# PostgreSQL takes no NUL in text; the other control characters have no meaning for a model.
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0e-\x1f]")
_NOT_TEXT = re.compile(r"[\x00-\x08\x0b\x0e-\x1a\x1c-\x1f]")


class FileRefused(Exception):
    """A file the workplace does not take; `code` names why (`work_bff.errors`, `Source.FILE`)."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


@dataclass(frozen=True, slots=True)
class Content:
    media_type: str
    text: str
    pages: int | None = None
    # The text does not hold all of the file.
    truncated: bool = False
    # Where each page starts in `text`; None where the service does not say (an earlier core,
    # or a file without pages).
    page_offsets: list[int] | None = None


class Extractor:
    def __init__(self, url: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._http = (
            httpx.AsyncClient(
                base_url=url,
                timeout=httpx.Timeout(TIMEOUT, connect=5.0),
                transport=transport,
                event_hooks={"request": [add_correlation_header]},
            )
            if url
            else None
        )
        self._slots = asyncio.Semaphore(PARALLEL)
        # The service's `max_bytes` as last read, and when to read it again.
        self._service_bytes: int | None = None
        self._limits_due = 0.0

    @property
    def configured(self) -> bool:
        return self._http is not None

    async def aclose(self) -> None:
        if self._http is not None:
            await self._http.aclose()

    async def max_bytes(self, own: int) -> int:
        """The largest file to take: `own`, or less where the service takes less. While it does
        not say, what it said last, else `own`; it refuses what is above its limit itself."""
        if self._http is not None and time.monotonic() >= self._limits_due:
            try:
                response = await self._http.get("/v1/limits", timeout=LIMITS_TIMEOUT)
                response.raise_for_status()
                value = response.json()["max_bytes"]
                if type(value) is not int or value < 1:
                    raise ValueError("max_bytes is not a size")
                self._service_bytes = value
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                logger.warning("limits of the text extraction not read: %s", exc)
            self._limits_due = time.monotonic() + LIMITS_FOR
        return own if self._service_bytes is None else min(own, self._service_bytes)

    async def read(self, data: bytes) -> Content:
        """The text of the file, or FileRefused."""
        if self._http is not None:
            content = await self._extract(self._http, data)
            if content is not None:
                return content
        text = plain_text(data)
        if text is None:
            raise FileRefused("extraction_off" if self._http is None else "extraction_unavailable")
        text = _clean(text)
        return Content("text/plain", text[:MAX_TEXT_CHARS], truncated=len(text) > MAX_TEXT_CHARS)

    async def _extract(self, http: httpx.AsyncClient, data: bytes) -> Content | None:
        """None: the service is not there."""
        async with self._slots:
            for attempt in range(BUSY_ATTEMPTS):
                try:
                    response = await http.post(
                        "/v1/extract",
                        content=data,
                        headers={"Content-Type": "application/octet-stream"},
                    )
                except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                    logger.warning("text extraction not reachable: %s", exc)
                    return None
                except httpx.TimeoutException as exc:
                    raise FileRefused("timeout", str(exc)) from exc
                except httpx.HTTPError as exc:
                    raise FileRefused("extraction_failed", str(exc)) from exc
                if response.status_code == 200:
                    return _content(response)
                if response.status_code == 503:
                    return None
                if response.status_code != 429:
                    break
                if attempt + 1 < BUSY_ATTEMPTS:
                    await asyncio.sleep(_retry_after(response))
        if response.status_code == 429:
            raise FileRefused("busy")
        code = _error_code(response)
        if code in _REFUSALS:
            raise FileRefused(code)
        raise FileRefused("extraction_failed", f"{response.status_code} {code}")


def plain_text(data: bytes) -> str | None:
    """`data` as text (UTF-8, UTF-16 with a byte order mark, else Windows-1252) without
    control characters; None for anything else, also a PDF or RTF file, which can pass as
    text."""
    if data.startswith((b"%PDF", b"{\\rtf")):
        return None
    encodings = (
        ("utf-16",) if data.startswith((b"\xff\xfe", b"\xfe\xff")) else ("utf-8-sig", "cp1252")
    )
    for encoding in encodings:
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        return None if _NOT_TEXT.search(text) else text
    return None


def _clean(text: str) -> str:
    """Text that work-db can store: no control characters, no lone surrogates."""
    return _scrub(text).strip()


def _scrub(text: str) -> str:
    text = _CONTROL.sub("", text.replace("\r\n", "\n").replace("\x0c", "\n"))
    return text.encode("utf-8", "replace").decode("utf-8")


def _paged(text: str, offsets: object, pages: int | None) -> tuple[str, list[int] | None]:
    """`text` cleaned, with where its pages lie in the cleaned text: the start of each and, last,
    the end of the last one. Offsets that do not fit the text and the number of pages are dropped;
    the file is taken without them."""
    if not (
        isinstance(offsets, list)
        and pages is not None
        and 0 < pages == len(offsets) - 1
        and all(type(n) is int for n in offsets)
        and all(a <= b for a, b in itertools.pairwise([0, *offsets, len(text)]))
    ):
        return _clean(text), None
    parts = [_scrub(text[a:b]) for a, b in itertools.pairwise([0, *offsets, len(text)])]
    whole = "".join(parts)
    cleaned = whole.strip()
    # What the strip took at the start moves every page.
    cut = len(whole) - len(whole.lstrip())
    moved = itertools.accumulate(len(part) for part in parts[:-1])
    return cleaned, [min(max(at - cut, 0), len(cleaned)) for at in moved]


def _content(response: httpx.Response) -> Content:
    try:
        body: Any = response.json()
        media_type, text, pages = body["media_type"], body["text"], body["pages"]
        truncated = body["truncated"]
    except (ValueError, KeyError, TypeError) as exc:
        raise FileRefused("extraction_failed", f"unexpected answer: {exc}") from exc
    if not (
        isinstance(media_type, str)
        and len(media_type) <= MEDIA_TYPE_MAX
        and _MEDIA_TYPE.fullmatch(media_type)
        and isinstance(text, str)
        and (pages is None or isinstance(pages, int))
    ):
        raise FileRefused("extraction_failed", "unexpected answer")
    text, page_offsets = _paged(text, body.get("page_offsets"), pages)
    return Content(media_type.lower(), text, pages, bool(truncated), page_offsets)


def _error_code(response: httpx.Response) -> str:
    try:
        return str(response.json()["error"]["code"])
    except (ValueError, KeyError, TypeError):
        return ""


def _retry_after(response: httpx.Response) -> float:
    try:
        return min(max(float(response.headers.get("retry-after", "")), 0.0), MAX_BUSY_WAIT)
    except ValueError:
        return MAX_BUSY_WAIT / 2
