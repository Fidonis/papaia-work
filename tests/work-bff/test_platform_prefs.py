"""Language, appearance and time zone from the core service prefs (WORK_PREFS_URL): reading
before a page, the cookie pk_ui, writing from the frame's forms, the audit row, the fallback to
work-db and the answers when prefs or the identity provider refuse."""

from __future__ import annotations

import itertools
import json
import threading
from collections.abc import Callable, Mapping
from functools import partial
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import jwt
import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from pydantic import ValidationError

from conftest import SECRET, assert_envelope, audit_rows
from mcpfakes import FakeIssuer
from test_mcp import exchange_settings, sign_in
from work_bff.auth.sessions import Principal
from work_bff.config import Settings
from work_bff.frame import platform_prefs
from work_bff.frame.platform_prefs import PlatformPreferences
from work_bff.frame.preferences import FramePreferences, LocalPreferences, preference_source
from work_bff.state import AppState

PREFS_URL = "http://prefs:8080"
DOMAIN = "papaia.test"


class FakePrefs:
    """The core service prefs as papaia-kit's client reaches it (`JsonTransport`): one record of
    the person, `GET` and `PUT /api/v1/preferences/me` with `If-Match`."""

    def __init__(self) -> None:
        self.record: dict[str, Any] = {
            "sub": "dev-user",
            "locale": "en",
            "appearance": "dark",
            "time_zone": "Pacific/Auckland",
            "welcome_seen": {},
            "etag": "e1",
        }
        self.calls: list[tuple[str, dict[str, str], dict[str, Any] | None]] = []
        # The status every call gets instead of an answer; `down`: no connection at all.
        self.status: int | None = None
        self.down = False
        # The status a `PUT` gets: prefs refuses the client's write (no write pairing).
        self.refuse_writes: int | None = None
        self._etags = itertools.count(2)
        self._lock = threading.Lock()

    def change_elsewhere(self, **values: str) -> str:
        """Another module changes the record; returns the new etag."""
        self.record.update(values)
        self.record["etag"] = f"e{next(self._etags)}"
        return str(self.record["etag"])

    def methods(self) -> list[str]:
        return [method for method, _, _ in self.calls]

    def send(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout: float,
    ) -> tuple[int, bytes]:
        with self._lock:
            assert url == f"{PREFS_URL}/api/v1/preferences/me"
            change = json.loads(body) if body else None
            self.calls.append((method, dict(headers), change))
            if self.down:
                raise OSError("connection refused")
            if self.status is not None:
                return self.status, b"{}"
            claims = jwt.decode(headers["Authorization"][7:], options={"verify_signature": False})
            if claims["aud"] != "papaia-prefs":
                return 401, b"{}"
            if method == "PUT":
                if self.refuse_writes is not None:
                    return self.refuse_writes, b"{}"
                if headers.get("If-Match") != f'"{self.record["etag"]}"':
                    return 412, b"{}"
                assert change is not None
                self.change_elsewhere(**change)
            return 200, json.dumps(self.record).encode()


@pytest.fixture
def issuer() -> FakeIssuer:
    return FakeIssuer()


@pytest.fixture
def prefs() -> FakePrefs:
    return FakePrefs()


@pytest.fixture
def prefs_client(
    make_client: Callable[..., TestClient], issuer: FakeIssuer, prefs: FakePrefs
) -> Callable[..., TestClient]:
    def factory(**overrides: Any) -> TestClient:
        values: dict[str, Any] = {
            "prefs_url": PREFS_URL,
            "prefs_cookie_domain": DOMAIN,
            **exchange_settings(issuer),
        }
        values.update(overrides)
        client = make_client(prefs_transport=prefs, **values)
        sign_in(client)
        return client

    return factory


def _state(client: TestClient) -> AppState:
    state: AppState = client.app.state.work  # type: ignore[attr-defined]
    return state


def _current(
    client: TestClient, accept_language: str | None = None, cookie: str | None = None
) -> FramePreferences:
    """What the frame's next page renders with, for the request's `Cookie` header `cookie`."""
    state = _state(client)
    principal: Principal | None = client.portal.call(  # type: ignore[union-attr]
        state.sessions.resolve, client.cookies[state.settings.session_cookie_name]
    )
    assert principal is not None
    headers = [(b"cookie", cookie.encode())] if cookie else []
    source = preference_source(Request({"type": "http", "headers": headers}), state)
    found: FramePreferences = client.portal.call(  # type: ignore[union-attr]
        partial(source.current, principal, accept_language=accept_language)
    )
    return found


def _post(client: TestClient, path: str, field: str, value: str) -> httpx.Response:
    token = client.get("/api/v1/me").json()["csrf_token"]
    return client.post(path, data={"pk_csrf": token, field: value}, follow_redirects=False)


def _personal(client: TestClient) -> dict[str, Any]:
    settings: dict[str, Any] = client.get("/api/v1/me/settings").json()
    return settings


def _prefs_rows(client: TestClient) -> list[dict[str, Any]]:
    return [row for row in audit_rows(client) if row.get("catalog_id") == "prefs"]


# --- reading --------------------------------------------------------------------------------


def test_the_frame_takes_language_appearance_and_zone_from_prefs(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs, issuer: FakeIssuer
) -> None:
    client = prefs_client()
    assert isinstance(_state(client).prefs, PlatformPreferences)
    current = _current(client, "de-DE")
    assert current.shell_fields() == {"locale": "en", "language_setting": "en", "theme": "dark"}
    assert current.time_zone == ZoneInfo("Pacific/Auckland")
    # With the person's token, exchanged for the audience of prefs alone.
    assert prefs.methods() == ["GET"]
    assert [form["audience"] for form in issuer.exchanges] == [["papaia-prefs"]]
    frame = client.get("/api/v1/frame").json()
    assert (frame["lang"], frame["time_zone"]) == ("en", "Pacific/Auckland")


def test_browser_follows_the_accept_language(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    prefs.record["locale"] = "browser"
    client = prefs_client()
    assert _current(client, "en-GB,en;q=0.9").lang == "en"
    assert _current(client, "fr").lang == "de"
    assert _current(client).language_setting == "browser"


def test_prefs_is_read_again_only_when_pk_ui_names_another_etag(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    client = prefs_client()
    _current(client)
    _current(client, cookie="pk_ui=dark.en.e1")
    assert prefs.methods() == ["GET"]
    # papaia Me changes the language; its cookie names the new etag.
    etag = prefs.change_elsewhere(locale="de", appearance="light")
    changed = _current(client, cookie=f"other=1; pk_ui=light.de.{etag}")
    assert (changed.lang, changed.theme) == ("de", "light")
    assert prefs.methods() == ["GET", "GET"]
    # The same cookie again is no reason to read, nor is an unreadable one.
    _current(client, cookie=f"pk_ui=light.de.{etag}")
    _current(client, cookie="pk_ui=nonsense")
    assert prefs.methods() == ["GET", "GET"]


def test_a_cookie_that_trails_the_change_does_not_read_on_every_page(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = prefs_client()
    _current(client, cookie="pk_ui=dark.en.e0")
    # A change made where the workplace's cookie never hears of it, read after the minute.
    prefs.change_elsewhere(appearance="light")
    monkeypatch.setattr(platform_prefs, "REREAD_AFTER", 0.0)
    assert _current(client, cookie="pk_ui=dark.en.e0").theme == "light"
    monkeypatch.setattr(platform_prefs, "REREAD_AFTER", 60.0)
    _current(client, cookie="pk_ui=dark.en.e0")
    _current(client, cookie="pk_ui=dark.en.e0")
    assert prefs.methods() == ["GET", "GET"]


def test_the_values_are_read_again_after_a_minute(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = prefs_client()
    _current(client)
    prefs.change_elsewhere(time_zone="Europe/Lisbon")
    # Within the minute the values held count, without any cookie.
    assert _current(client).time_zone == ZoneInfo("Pacific/Auckland")
    monkeypatch.setattr(platform_prefs, "REREAD_AFTER", 0.0)
    assert _current(client).time_zone == ZoneInfo("Europe/Lisbon")


def test_the_values_read_are_kept_in_work_db(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    prefs.record["locale"] = "browser"
    client = prefs_client()
    _current(client)
    personal = _personal(client)
    assert (personal["locale"], personal["theme"]) == ("auto", "dark")


def test_prefs_out_of_reach_falls_back_to_work_db_and_rests(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    prefs.down = True
    client = prefs_client()
    client.patch("/api/v1/me/settings", json={"locale": "en", "theme": "light"})
    current = _current(client)
    assert (current.lang, current.theme) == ("en", "light")
    assert current.time_zone == ZoneInfo("Europe/Berlin")
    # prefs is left alone for the person for a while: no call on every page.
    _current(client)
    assert prefs.methods() == ["GET"]


@pytest.mark.parametrize("status", [401, 403, 500, 503])
def test_prefs_refusing_a_read_keeps_the_values_held(
    prefs_client: Callable[..., TestClient],
    prefs: FakePrefs,
    monkeypatch: pytest.MonkeyPatch,
    status: int,
) -> None:
    client = prefs_client()
    _current(client)
    prefs.status = status
    monkeypatch.setattr(platform_prefs, "REREAD_AFTER", 0.0)
    current = _current(client)
    assert (current.lang, current.theme, current.time_zone) == (
        "en",
        "dark",
        ZoneInfo("Pacific/Auckland"),
    )
    # The page still renders.
    assert client.get("/", follow_redirects=False).status_code == 200


def test_a_refused_exchange_falls_back_without_calling_prefs(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs, issuer: FakeIssuer
) -> None:
    issuer.refuse = "unauthorized_client"
    client = prefs_client()
    client.patch("/api/v1/me/settings", json={"theme": "light"})
    assert _current(client).theme == "light"
    assert prefs.calls == []


def test_signing_out_drops_the_values_held(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    client = prefs_client()
    _current(client)
    service = _state(client).prefs
    assert service is not None
    service.signed_out("dev-user")
    _current(client)
    assert prefs.methods() == ["GET", "GET"]


# --- writing --------------------------------------------------------------------------------


def test_the_appearance_form_writes_to_prefs_and_sets_pk_ui(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    client = prefs_client()
    response = _post(client, "/_kit/appearance", "appearance", "light")
    assert response.status_code == 303, response.text
    put = [call for call in prefs.calls if call[0] == "PUT"]
    assert len(put) == 1
    _, headers, change = put[0]
    assert change == {"appearance": "light"}
    assert headers["If-Match"] == '"e1"'
    assert prefs.record["appearance"] == "light"
    cookie = [c for c in response.headers.get_list("set-cookie") if c.startswith("pk_ui=")]
    assert cookie == [f"pk_ui=light.en.e2; Domain={DOMAIN}; Path=/; Secure; SameSite=Lax"]
    # The next page shows it without reading prefs again.
    calls = len(prefs.calls)
    assert _current(client, cookie="pk_ui=light.en.e2").theme == "light"
    assert len(prefs.calls) == calls
    # Kept in work-db for the time prefs is away.
    assert _personal(client)["theme"] == "light"


def test_the_language_form_writes_browser_as_prefs_says_it(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    client = prefs_client()
    response = _post(client, "/_kit/language", "language", "browser")
    assert response.status_code == 303
    assert prefs.record["locale"] == "browser"
    assert _personal(client)["locale"] == "auto"


def test_a_write_leaves_one_audit_row_with_the_field_name(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    client = prefs_client()
    _post(client, "/_kit/language", "language", "de")
    [row] = _prefs_rows(client)
    assert row["writer"] == "papaia-work"
    assert (row["role"], row["sub"], row["azp"], row["aud"]) == (
        "caller",
        "dev-user",
        "papaia-work",
        "papaia-prefs",
    )
    assert (row["operation"], row["effect"], row["result"]) == ("write_own", "write", "allowed")
    # The field's name, never its value.
    assert row["detail"] == {"objects": ["locale"]}
    assert "de" not in json.dumps(row["detail"])


def test_a_change_made_elsewhere_is_written_after_one_reload(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    client = prefs_client()
    _current(client)
    prefs.change_elsewhere(locale="de")
    response = _post(client, "/_kit/appearance", "appearance", "light")
    assert response.status_code == 303
    assert prefs.methods() == ["GET", "PUT", "GET", "PUT"]
    assert (prefs.record["locale"], prefs.record["appearance"]) == ("de", "light")
    assert len(_prefs_rows(client)) == 1


@pytest.mark.parametrize(
    ("status", "row_code"),
    # A 401 of prefs refuses the exchanged token, not the workplace's session: never a 401,
    # which work-web would read as the end of its own session.
    [(401, "PK-AUTH-001"), (403, "PK-ACCESS-001"), (404, "PK-ACCESS-001")],
)
def test_prefs_refusing_the_write_answers_not_set_up(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs, status: int, row_code: str
) -> None:
    client = prefs_client()
    client.patch("/api/v1/me/settings", json={"theme": "dark"})
    prefs.refuse_writes = status
    response = _post(client, "/_kit/appearance", "appearance", "light")
    assert_envelope(response, "WORK-MCP-003", 403)
    assert "pk_ui=" not in response.headers.get("set-cookie", "")
    # Nothing is kept where only the workplace would see it.
    assert prefs.record["appearance"] == "dark"
    assert _personal(client)["theme"] == "dark"
    [row] = _prefs_rows(client)
    assert (row["result"], row["error_code"]) == ("denied", row_code)


def test_a_refused_exchange_answers_not_set_up(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs, issuer: FakeIssuer
) -> None:
    client = prefs_client()
    issuer.refuse = "unauthorized_client"
    response = _post(client, "/_kit/language", "language", "de")
    assert_envelope(response, "WORK-MCP-003", 403)
    assert prefs.calls == []
    [row] = _prefs_rows(client)
    assert (row["result"], row["error_code"]) == ("denied", "PK-ACCESS-001")


def test_prefs_out_of_reach_on_a_write_answers_unavailable(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    client = prefs_client()
    prefs.down = True
    response = _post(client, "/_kit/appearance", "appearance", "light")
    assert_envelope(response, "PK-UPSTREAM-001", 503)
    [row] = _prefs_rows(client)
    assert (row["result"], row["error_code"]) == ("error", "PK-UPSTREAM-001")
    assert _personal(client)["theme"] == "system"


def test_a_session_without_a_token_cannot_write(
    make_client: Callable[..., TestClient], issuer: FakeIssuer, prefs: FakePrefs
) -> None:
    client = make_client(prefs_transport=prefs, prefs_url=PREFS_URL, **exchange_settings(issuer))
    sign_in(client, token=None)
    response = _post(client, "/_kit/appearance", "appearance", "light")
    assert_envelope(response, "PK-AUTH-001", 401)
    assert prefs.calls == []


def test_without_a_cookie_domain_pk_ui_belongs_to_the_workplace(
    prefs_client: Callable[..., TestClient],
) -> None:
    client = prefs_client(prefs_cookie_domain="")
    response = _post(client, "/_kit/appearance", "appearance", "light")
    cookie = [c for c in response.headers.get_list("set-cookie") if c.startswith("pk_ui=")]
    assert cookie == ["pk_ui=light.en.e2; Path=/; Secure; SameSite=Lax"]


# --- configuration --------------------------------------------------------------------------


def test_without_prefs_url_work_db_stays_the_source(
    make_client: Callable[..., TestClient], issuer: FakeIssuer, prefs: FakePrefs
) -> None:
    client = make_client(prefs_transport=prefs, **exchange_settings(issuer))
    sign_in(client)
    assert _state(client).prefs is None
    assert isinstance(
        preference_source(Request({"type": "http", "headers": []}), _state(client)),
        LocalPreferences,
    )
    assert _post(client, "/_kit/appearance", "appearance", "light").status_code == 303
    assert _personal(client)["theme"] == "light"
    assert prefs.calls == []


def test_the_dev_sign_in_keeps_work_db(
    make_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    client = make_client(prefs_transport=prefs, prefs_url=PREFS_URL)
    client.get("/auth/login")
    assert _state(client).prefs is None


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("prefs_url", "prefs:8080"),
        ("prefs_url", "ftp://prefs"),
        ("prefs_url", "http://user@prefs:8080"),
        ("prefs_url", "http://prefs:8080/?x=1"),
        ("prefs_cookie_domain", "Papaia.Test"),
        ("prefs_cookie_domain", ".papaia.test"),
        ("prefs_cookie_domain", "papaia.test/"),
        ("prefs_cookie_domain", "papaia test"),
    ],
)
def test_prefs_settings_are_checked(field: str, value: str) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, secret_key=SECRET, auth_mode="dev", **{field: value})  # type: ignore[arg-type]


def test_prefs_settings_that_pass() -> None:
    settings = Settings(
        _env_file=None,
        secret_key=SECRET,
        auth_mode="dev",
        prefs_url="http://prefs:8080/",
        prefs_cookie_domain="papaia.example.org",
    )
    assert (settings.prefs_url, settings.prefs_cookie_domain) == (
        "http://prefs:8080",
        "papaia.example.org",
    )
