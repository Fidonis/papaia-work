"""outlook.com: the sign-in at Microsoft and the mailbox through Graph, both simulated."""

from __future__ import annotations

import base64
import json
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import assert_envelope, assert_redirect_failure
from mailfakes import MAIL_KEY
from work_bff.mail.graph import GraphMailbox
from work_bff.mail.model import MailError, Outgoing

GRAPH = "https://graph.microsoft.com/v1.0"


def ref(value: str) -> str:
    return base64.urlsafe_b64encode(value.encode()).decode().rstrip("=")


class FakeMicrosoft:
    """login.microsoftonline.com and graph.microsoft.com in one handler."""

    def __init__(self) -> None:
        self.tokens = 0
        self.refreshes = 0
        self.token_error: str | None = None
        self.expires_in = 3600
        self.valid_token = "access-1"
        self.requests: list[httpx.Request] = []
        self.read_marks: list[bool] = []
        self.sent: list[dict[str, Any]] = []
        self.replies: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = request.url
        if url.host == "login.microsoftonline.com":
            assert url.path == "/consumers/oauth2/v2.0/token"
            form = parse_qs(request.content.decode())
            assert form["client_secret"] == ["ms-secret"]
            if self.token_error:
                return httpx.Response(400, json={"error": self.token_error})
            if form["grant_type"] == ["refresh_token"]:
                self.refreshes += 1
                assert form["refresh_token"] == [f"refresh-{self.tokens}"]
            else:
                assert form["code"] == ["the-code"]
                assert form["code_verifier"][0]
            self.tokens += 1
            self.valid_token = f"access-{self.tokens}"
            return httpx.Response(
                200,
                json={
                    "access_token": self.valid_token,
                    "refresh_token": f"refresh-{self.tokens}",
                    "expires_in": self.expires_in,
                },
            )
        assert url.host == "graph.microsoft.com"
        if request.headers.get("authorization") != f"Bearer {self.valid_token}":
            return httpx.Response(401, json={"error": {"code": "InvalidAuthenticationToken"}})
        path = url.path.removeprefix("/v1.0")
        if path == "/me":
            return httpx.Response(
                200,
                json={
                    "displayName": "Lena Vogt",
                    "mail": None,
                    "userPrincipalName": "lena@outlook.example",
                },
            )
        if path == "/me/mailFolders":
            return httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "id": "AQ/rchiv=",
                            "displayName": "Archiv",
                            "unreadItemCount": 0,
                            "totalItemCount": 4,
                        },
                        {
                            "id": "AQ-inbox",
                            "displayName": "Posteingang",
                            "unreadItemCount": 2,
                            "totalItemCount": 9,
                        },
                        {
                            "id": "AQ-sent",
                            "displayName": "Gesendete Elemente",
                            "unreadItemCount": 0,
                            "totalItemCount": 1,
                        },
                    ]
                },
            )
        if path.startswith("/me/mailFolders/") and path.count("/") == 3:
            name = path.rsplit("/", 1)[1]
            ids = {"inbox": "AQ-inbox", "sentitems": "AQ-sent", "AQ-inbox": "AQ-inbox"}
            if name not in ids:
                return httpx.Response(404, json={"error": {"code": "ErrorFolderNotFound"}})
            return httpx.Response(
                200, json={"id": ids[name], "totalItemCount": 9, "unreadItemCount": 2}
            )
        if path == "/me/mailFolders/AQ-inbox/messages":
            assert url.params["$orderby"] == "receivedDateTime desc"
            return httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "id": "MSG/1=",
                            "subject": "Angebot",
                            "from": {
                                "emailAddress": {
                                    "name": "Marc Weber",
                                    "address": "m.weber@kunde.example",
                                }
                            },
                            "toRecipients": [],
                            "receivedDateTime": "2026-11-20T08:00:00Z",
                            "isRead": False,
                            "hasAttachments": True,
                            "bodyPreview": "Guten Morgen,\r\n anbei das Angebot.",
                        }
                    ],
                    "@odata.nextLink": "https://graph.microsoft.com/v1.0/next",
                },
            )
        if path == "/me/messages/MSG/1=":  # httpx gives the path decoded
            if request.method == "PATCH":
                self.read_marks.append(json.loads(request.content)["isRead"])
                return httpx.Response(200, json={})
            assert request.headers["prefer"] == 'outlook.body-content-type="text"'
            return httpx.Response(
                200,
                json={
                    "id": "MSG/1=",
                    "subject": "Angebot",
                    "from": {
                        "emailAddress": {"name": "Marc Weber", "address": "m.weber@kunde.example"}
                    },
                    "toRecipients": [
                        {"emailAddress": {"name": "Lena", "address": "lena@outlook.example"}}
                    ],
                    "ccRecipients": [],
                    "receivedDateTime": "2026-11-20T08:00:00Z",
                    "isRead": False,
                    "hasAttachments": True,
                    "body": {
                        "contentType": "text",
                        "content": "Guten Morgen,\r\n\r\nanbei das Angebot.",
                    },
                },
            )
        if path.endswith("/attachments") and request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "id": "ATT1",
                            "name": "Angebot.pdf",
                            "contentType": "application/pdf",
                            "size": 4,
                        }
                    ]
                },
            )
        if path.endswith("/attachments/ATT1"):
            return httpx.Response(
                200,
                json={
                    "id": "ATT1",
                    "name": "Angebot.pdf",
                    "contentType": "application/pdf",
                    "size": 4,
                },
            )
        if path.endswith("/attachments/ATT1/$value"):
            return httpx.Response(200, content=b"%PDF")
        if path == "/me/sendMail":
            self.sent.append(json.loads(request.content))
            return httpx.Response(202)
        if path.endswith("/createReply"):
            return httpx.Response(201, json={"id": "DRAFT/1"})
        if path == "/me/messages/DRAFT/1" and request.method == "PATCH":
            self.replies.append(json.loads(request.content)["body"]["content"])
            return httpx.Response(200, json={})
        if path == "/me/messages/DRAFT/1/send":
            return httpx.Response(202)
        return httpx.Response(404, json={"error": {"code": "NotFound", "path": path}})


@pytest.fixture
def microsoft() -> FakeMicrosoft:
    return FakeMicrosoft()


@pytest.fixture
def outlook_client(make_client: Callable[..., TestClient], microsoft: FakeMicrosoft) -> TestClient:
    client = make_client(
        mail_transport=httpx.MockTransport(microsoft.handler),
        mail_credentials_key=MAIL_KEY,
        mail_microsoft_client_id="ms-client",
        mail_microsoft_client_secret="ms-secret",
    )
    client.get("/auth/login")
    client.headers["X-CSRF-Token"] = client.get("/api/v1/me").json()["csrf_token"]
    return client


def connect(client: TestClient) -> str:
    start = client.post("/api/v1/mail/oauth/microsoft")
    assert start.status_code == 200
    url = urlparse(start.json()["url"])
    query = parse_qs(url.query)
    assert url.netloc == "login.microsoftonline.com"
    assert url.path == "/consumers/oauth2/v2.0/authorize"
    assert query["redirect_uri"] == ["http://testserver/api/v1/mail/oauth/microsoft/callback"]
    assert query["code_challenge_method"] == ["S256"]
    assert "Mail.Send" in query["scope"][0] and "Files" not in query["scope"][0]
    response = client.get(
        "/api/v1/mail/oauth/microsoft/callback",
        params={"code": "the-code", "state": query["state"][0]},
        follow_redirects=False,
    )
    assert response.status_code == 303
    return str(response.headers["location"])


def test_outlook_needs_the_mail_module(signed_in: TestClient) -> None:
    assert signed_in.post("/api/v1/mail/oauth/microsoft").status_code == 404


def test_connect_outlook_account(outlook_client: TestClient, microsoft: FakeMicrosoft) -> None:
    assert outlook_client.get("/api/v1/me").json()["mail"]["outlook"] is True
    assert connect(outlook_client) == "/connections?mail=connected"
    accounts = outlook_client.get("/api/v1/mail/accounts").json()["items"]
    assert [(a["kind"], a["address"], a["sender_name"]) for a in accounts] == [
        ("outlook", "lena@outlook.example", "Lena Vogt")
    ]
    assert accounts[0]["incoming"] is None and accounts[0]["capabilities"]["send"] is True

    # Connecting the same mailbox again renews its tokens instead of adding a second account.
    assert connect(outlook_client) == "/connections?mail=connected"
    assert len(outlook_client.get("/api/v1/mail/accounts").json()["items"]) == 1


def test_callback_refuses_foreign_or_stale_state(
    outlook_client: TestClient, make_client: Callable[..., TestClient], microsoft: FakeMicrosoft
) -> None:
    start = outlook_client.post("/api/v1/mail/oauth/microsoft").json()["url"]
    state = parse_qs(urlparse(start).query)["state"][0]
    wrong = outlook_client.get(
        "/api/v1/mail/oauth/microsoft/callback",
        params={"code": "the-code", "state": "forged"},
        follow_redirects=False,
    )
    assert_redirect_failure(wrong, "mail", "WORK-AUTH-002")
    cancelled = outlook_client.get(
        "/api/v1/mail/oauth/microsoft/callback",
        params={"error": "access_denied", "state": state},
        follow_redirects=False,
    )
    assert_redirect_failure(cancelled, "mail", "WORK-AUTH-002")
    outlook_client.cookies.delete("work_mail_oauth")
    expired = outlook_client.get(
        "/api/v1/mail/oauth/microsoft/callback",
        params={"code": "the-code", "state": state},
        follow_redirects=False,
    )
    assert_redirect_failure(expired, "mail", "WORK-AUTH-002")
    assert microsoft.tokens == 0


def test_code_from_another_session_is_refused(
    outlook_client: TestClient, microsoft: FakeMicrosoft
) -> None:
    start = outlook_client.post("/api/v1/mail/oauth/microsoft").json()["url"]
    state = parse_qs(urlparse(start).query)["state"][0]
    pending = outlook_client.cookies.get("work_mail_oauth")
    # Same person, another browser session: the pending sign-in is bound to the first one.
    outlook_client.get("/auth/login")
    outlook_client.cookies.set("work_mail_oauth", pending or "")
    response = outlook_client.get(
        "/api/v1/mail/oauth/microsoft/callback",
        params={"code": "the-code", "state": state},
        follow_redirects=False,
    )
    assert_redirect_failure(response, "mail", "WORK-AUTH-002")
    assert microsoft.tokens == 0


def test_read_and_send_through_graph(outlook_client: TestClient, microsoft: FakeMicrosoft) -> None:
    connect(outlook_client)
    aid = outlook_client.get("/api/v1/mail/accounts").json()["items"][0]["id"]
    folders = outlook_client.get(f"/api/v1/mail/accounts/{aid}/folders").json()["items"]
    assert [(f["name"], f["role"], f["unread"]) for f in folders] == [
        ("Posteingang", "inbox", 2),
        ("Gesendete Elemente", "sent", 0),
        ("Archiv", None, 0),
    ]
    inbox = folders[0]["id"]
    page = outlook_client.get(f"/api/v1/mail/accounts/{aid}/folders/{inbox}/messages").json()
    assert (page["total"], page["has_more"]) == (9, True)
    item = page["items"][0]
    assert item["id"] == ref("MSG/1=")
    assert item["preview"] == "Guten Morgen, anbei das Angebot."

    detail = outlook_client.get(
        f"/api/v1/mail/accounts/{aid}/folders/{inbox}/messages/{item['id']}"
    ).json()
    assert detail["body"] == "Guten Morgen,\n\nanbei das Angebot."
    assert not detail["unread"] and microsoft.read_marks == [True]
    attachment = detail["attachments"][0]
    file = outlook_client.get(
        f"/api/v1/mail/accounts/{aid}/folders/{inbox}/messages/{item['id']}/attachments/{attachment['id']}"
    )
    assert file.content == b"%PDF"

    new = outlook_client.post(
        f"/api/v1/mail/accounts/{aid}/send",
        json={"to": ["m.weber@kunde.example"], "subject": "Hallo", "body": "Text"},
    )
    assert new.status_code == 200
    assert microsoft.sent[0]["message"]["toRecipients"] == [
        {"emailAddress": {"address": "m.weber@kunde.example"}}
    ]
    reply = outlook_client.post(
        f"/api/v1/mail/accounts/{aid}/send",
        json={
            "to": ["m.weber@kunde.example"],
            "subject": "AW: Angebot",
            "body": "Danke!",
            "reply_to": {"folder_id": inbox, "message_id": item["id"]},
        },
    )
    assert reply.status_code == 200
    assert microsoft.replies == ["Danke!"]


def test_expired_token_is_refreshed_and_stored(
    outlook_client: TestClient, microsoft: FakeMicrosoft
) -> None:
    microsoft.expires_in = 30  # inside the refresh margin: every use refreshes
    connect(outlook_client)
    aid = outlook_client.get("/api/v1/mail/accounts").json()["items"][0]["id"]
    microsoft.expires_in = 3600
    assert outlook_client.get(f"/api/v1/mail/accounts/{aid}/folders").status_code == 200
    assert microsoft.refreshes == 1
    assert outlook_client.get(f"/api/v1/mail/accounts/{aid}/folders").status_code == 200
    assert microsoft.refreshes == 1  # the renewed token was stored and reused


def test_revoked_consent_asks_to_connect_again(
    outlook_client: TestClient, microsoft: FakeMicrosoft
) -> None:
    connect(outlook_client)
    aid = outlook_client.get("/api/v1/mail/accounts").json()["items"][0]["id"]
    microsoft.valid_token = "revoked"
    microsoft.token_error = "invalid_grant"
    response = outlook_client.get(f"/api/v1/mail/accounts/{aid}/folders")
    assert_envelope(response, "WORK-MAIL-007", 409)


async def test_graph_search_reads_first_page_and_filters_unread(microsoft: FakeMicrosoft) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "value": [
                    {"id": "1", "subject": "a", "isRead": True},
                    {"id": "2", "subject": "b", "isRead": False},
                ]
            },
        )

    async def token(_force: bool) -> str:
        return "t"

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        box = GraphMailbox(http=http, token=token, max_message_bytes=100)
        page = await box.messages("inbox", page=3, page_size=50, unread_only=True, query='Ang"ebot')
    assert [m.id for m in page.items] == ["2"]
    assert (page.total, page.page, page.has_more) == (None, 0, False)
    params = seen[0].url.params
    assert params["$search"] == '"Ang ebot"'
    assert "$orderby" not in params and "$filter" not in params


async def test_graph_failed_reply_removes_its_draft() -> None:
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.url.path.endswith("/createReply"):
            return httpx.Response(201, json={"id": "D1"})
        if request.method == "PATCH":
            return httpx.Response(400, json={"error": {"code": "ErrorInvalidRecipients"}})
        if request.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(500)

    async def token(_force: bool) -> str:
        return "t"

    out = Outgoing(
        from_name="",
        from_address="a@example.org",
        to=["b@example.org"],
        cc=[],
        bcc=[],
        subject="s",
        body="b",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        box = GraphMailbox(http=http, token=token, max_message_bytes=100)
        with pytest.raises(MailError) as exc:
            await box.send(out, ("inbox", "M1"))
    assert exc.value.detail == "ErrorInvalidRecipients"
    assert ("DELETE", "/v1.0/me/messages/D1") in calls


def test_profile_without_address_fails(
    outlook_client: TestClient, microsoft: FakeMicrosoft
) -> None:
    original = microsoft.handler

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1.0/me":
            return httpx.Response(200, json={"displayName": "X"})
        return original(request)

    microsoft.handler = handler  # type: ignore[method-assign]
    service = outlook_client.app.state.work.mail  # type: ignore[attr-defined]
    service._http._transport = httpx.MockTransport(handler)
    assert connect(outlook_client).startswith("/connections?mail=WORK-MAIL-101&ref=")
