"""outlook.com mailbox through Microsoft Graph (delegated rights of the person)."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any
from urllib.parse import quote

import httpx

from work_bff.mail import text
from work_bff.mail.microsoft import GRAPH_BASE
from work_bff.mail.model import (
    ROLE_ORDER,
    Address,
    AttachmentData,
    AttachmentInfo,
    Capabilities,
    Folder,
    FolderRole,
    MailError,
    MessageDetail,
    MessagePage,
    MessageSummary,
    Outgoing,
)

# Called with True after a 401 to force a refresh.
TokenProvider = Callable[[bool], Awaitable[str]]

_WELL_KNOWN: dict[str, FolderRole] = {
    "inbox": "inbox",
    "drafts": "drafts",
    "sentitems": "sent",
    "archive": "archive",
    "junkemail": "junk",
    "deleteditems": "trash",
}
_SUMMARY_FIELDS = (
    "id,subject,from,toRecipients,receivedDateTime,isRead,flag,hasAttachments,bodyPreview"
)
_DETAIL_FIELDS = _SUMMARY_FIELDS + ",ccRecipients,replyTo,body"


def _segment(value: str) -> str:
    return quote(value, safe="")


def _address(value: Any) -> Address | None:
    if not isinstance(value, dict):
        return None
    inner = value.get("emailAddress") or {}
    return Address(name=str(inner.get("name") or ""), email=str(inner.get("address") or ""))


def _addresses(values: Any) -> list[Address]:
    found = [_address(v) for v in values or []]
    return [a for a in found if a is not None]


def _date(value: Any) -> datetime | None:
    if not value:
        return None
    with contextlib.suppress(ValueError):
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return None


def _summary(item: dict[str, Any]) -> MessageSummary:
    flag = item.get("flag") or {}
    return MessageSummary(
        id=str(item["id"]),
        subject=str(item.get("subject") or ""),
        sender=_address(item.get("from")),
        to=_addresses(item.get("toRecipients")),
        date=_date(item.get("receivedDateTime")),
        unread=not item.get("isRead", True),
        flagged=flag.get("flagStatus") == "flagged",
        has_attachments=bool(item.get("hasAttachments")),
        preview=text.preview(str(item.get("bodyPreview") or "")),
    )


def _recipients(addresses: list[str]) -> list[dict[str, Any]]:
    return [{"emailAddress": {"address": a}} for a in addresses]


class GraphMailbox:
    capabilities = Capabilities(folders=True, search=True, server_flags=True, send=True)

    def __init__(
        self, *, http: httpx.AsyncClient, token: TokenProvider, max_message_bytes: int
    ) -> None:
        self._http = http
        self._token = token
        self._max_bytes = max_message_bytes

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        json: Any = None,
        headers: dict[str, str] | None = None,
        expect: tuple[int, ...] = (200,),
    ) -> httpx.Response:
        response: httpx.Response | None = None
        for attempt in (0, 1):
            token = await self._token(attempt == 1)
            try:
                response = await self._http.request(
                    method,
                    f"{GRAPH_BASE}{path}",
                    params=params,
                    json=json,
                    headers={"Authorization": f"Bearer {token}", **(headers or {})},
                )
            except httpx.TimeoutException as exc:
                raise MailError("timeout", status=504) from exc
            except httpx.HTTPError as exc:
                raise MailError("connect_failed", "graph.microsoft.com", status=502) from exc
            if response.status_code != 401:
                break
        assert response is not None  # noqa: S101 - the loop runs at least once
        if response.status_code in expect:
            return response
        if response.status_code == 401:
            raise MailError("reauth_required", status=409)
        if response.status_code == 404:
            raise MailError("not_found", status=404)
        if response.status_code in (429, 503, 504):
            raise MailError("busy", status=503)
        raise MailError("protocol_error", _graph_error(response), status=502)

    async def _json(self, path: str, **kwargs: Any) -> dict[str, Any]:
        response = await self._request("GET", path, **kwargs)
        body = response.json()
        if not isinstance(body, dict):
            raise MailError("protocol_error", "unexpected response", status=502)
        return body

    async def check(self) -> None:
        await self._json("/me/mailFolders/inbox", params={"$select": "id"})

    async def folders(self) -> list[Folder]:
        listing, *known = await asyncio.gather(
            self._json(
                "/me/mailFolders",
                params={
                    "$top": "250",
                    "$select": "id,displayName,unreadItemCount,totalItemCount",
                },
            ),
            *(
                self._json(f"/me/mailFolders/{name}", params={"$select": "id"})
                for name in _WELL_KNOWN
            ),
            return_exceptions=True,
        )
        if isinstance(listing, BaseException):
            raise listing
        roles: dict[str, FolderRole] = {}
        for name, found in zip(_WELL_KNOWN, known, strict=True):
            if isinstance(found, dict) and found.get("id"):
                roles[str(found["id"])] = _WELL_KNOWN[name]
        folders = [
            Folder(
                id=str(item["id"]),
                name=str(item.get("displayName") or ""),
                role=roles.get(str(item["id"])),
                unread=item.get("unreadItemCount"),
                total=item.get("totalItemCount"),
            )
            for item in listing.get("value", [])
        ]

        def order(folder: Folder) -> tuple[int, str]:
            if folder.role:
                return ROLE_ORDER.index(folder.role), ""
            return len(ROLE_ORDER), folder.name.lower()

        return sorted(folders, key=order)

    async def messages(
        self, folder: str, *, page: int, page_size: int, unread_only: bool, query: str
    ) -> MessagePage:
        path = f"/me/mailFolders/{_segment(folder)}/messages"
        params = {"$select": _SUMMARY_FIELDS, "$top": str(page_size)}
        if query:
            # $search sorts by date itself and allows neither $orderby nor $skip: first page only.
            # $search cannot be combined with $filter either; unread is filtered here.
            params["$search"] = '"' + query.replace('"', " ") + '"'
            body = await self._json(path, params=params)
            items = [_summary(i) for i in body.get("value", [])]
            if unread_only:
                items = [i for i in items if i.unread]
            return MessagePage(items=items, total=None, page=0, page_size=page_size, has_more=False)
        params["$orderby"] = "receivedDateTime desc"
        params["$skip"] = str(page * page_size)
        if unread_only:
            # Graph wants the $orderby property in $filter first, else the query is "too complex".
            params["$filter"] = "receivedDateTime ge 1900-01-01T00:00:00Z and isRead eq false"
        body, counts = await asyncio.gather(
            self._json(path, params=params),
            self._json(
                f"/me/mailFolders/{_segment(folder)}",
                params={"$select": "totalItemCount,unreadItemCount"},
            ),
        )
        items = [_summary(i) for i in body.get("value", [])]
        total = counts.get("unreadItemCount" if unread_only else "totalItemCount")
        total = int(total) if isinstance(total, int) else None
        has_more = "@odata.nextLink" in body
        return MessagePage(
            items=items, total=total, page=page, page_size=page_size, has_more=has_more
        )

    async def message(self, folder: str, message_id: str, *, mark_read: bool) -> MessageDetail:
        path = f"/me/messages/{_segment(message_id)}"
        item = await self._json(
            path,
            params={"$select": _DETAIL_FIELDS},
            # Graph converts HTML bodies to text itself.
            headers={"Prefer": 'outlook.body-content-type="text"'},
        )
        summary = _summary(item)
        body = item.get("body") or {}
        content = text.normalize_text(str(body.get("content") or ""))
        files: list[AttachmentInfo] = []
        if item.get("hasAttachments"):
            listing = await self._json(
                f"{path}/attachments",
                params={"$select": "id,name,contentType,size,isInline"},
            )
            files = [
                AttachmentInfo(
                    id=str(a["id"]),
                    name=str(a.get("name") or "attachment"),
                    content_type=str(a.get("contentType") or "application/octet-stream"),
                    size=a.get("size"),
                    inline=bool(a.get("isInline")),
                )
                for a in listing.get("value", [])
            ]
        detail = MessageDetail(
            **summary.model_dump(exclude={"has_attachments"}),
            has_attachments=bool(files) or summary.has_attachments,
            cc=_addresses(item.get("ccRecipients")),
            reply_to=_addresses(item.get("replyTo")),
            body=content[: text.BODY_MAX_CHARS],
            body_source="text" if content else "none",
            truncated=len(content) > text.BODY_MAX_CHARS,
            attachments=files,
        )
        if mark_read and detail.unread:
            await self._request("PATCH", path, json={"isRead": True})
            detail.unread = False
        return detail

    async def set_unread(self, folder: str, message_id: str, unread: bool) -> None:
        await self._request(
            "PATCH", f"/me/messages/{_segment(message_id)}", json={"isRead": not unread}
        )

    async def attachment(self, folder: str, message_id: str, attachment_id: str) -> AttachmentData:
        path = f"/me/messages/{_segment(message_id)}/attachments/{_segment(attachment_id)}"
        meta = await self._json(path, params={"$select": "id,name,contentType,size"})
        if int(meta.get("size") or 0) > self._max_bytes:
            raise MailError("too_large", status=413)
        response = await self._request("GET", f"{path}/$value")
        return AttachmentData(
            name=str(meta.get("name") or "attachment"),
            content_type=str(meta.get("contentType") or "application/octet-stream"),
            data=response.content,
        )

    async def send(self, message: Outgoing, reply_to: tuple[str, str] | None) -> list[str]:
        content = {
            "subject": message.subject,
            "body": {"contentType": "Text", "content": message.body},
            "toRecipients": _recipients(message.to),
            "ccRecipients": _recipients(message.cc),
            "bccRecipients": _recipients(message.bcc),
        }
        if reply_to is None:
            await self._request(
                "POST",
                "/me/sendMail",
                json={"message": content, "saveToSentItems": True},
                expect=(202,),
            )
            return []
        # A draft made by createReply keeps the conversation and the threading headers; its
        # quoted HTML body is replaced by the text the person wrote.
        draft = await self._request(
            "POST", f"/me/messages/{_segment(reply_to[1])}/createReply", expect=(201,)
        )
        draft_id = _segment(str(draft.json()["id"]))
        try:
            await self._request("PATCH", f"/me/messages/{draft_id}", json=content)
            await self._request("POST", f"/me/messages/{draft_id}/send", expect=(202,))
        except MailError:
            with contextlib.suppress(MailError):
                await self._request("DELETE", f"/me/messages/{draft_id}", expect=(204,))
            raise
        return []


def _graph_error(response: httpx.Response) -> str:
    try:
        error = response.json().get("error") or {}
        return str(error.get("code") or response.status_code)
    except (ValueError, AttributeError):
        return str(response.status_code)
