"""Language, appearance and time zone of the frame from the core service `prefs`: read at sign-in
or with the first document, read again when `pk_ui` names another etag, written by the forms with
`If-Match` and the platform cookie, the fallback to work-db, and the setup gap of the write
pairing."""

from __future__ import annotations

import functools
import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from conftest import SECRET, assert_envelope, audit_rows
from mcpfakes import ISSUER as MCP_ISSUER
from mcpfakes import FakeIssuer
from mefakes import BASE as ME_BASE
from mefakes import allow_list, bearer, new_key, realm
from test_documents import _parse
from test_mcp import exchange_settings, sign_in
from work_bff import preferences
from work_bff.auth.sessions import Principal
from work_bff.config import Settings
from work_bff.frame.platform_prefs import REREAD_AFTER, RETRY_AFTER, PlatformPreferences
from work_bff.frame.preferences import LocalPreferences, preference_source
from work_bff.preferences import PersonalSettings
from work_bff.state import AppState

PREFS_URL = "http://prefs:8080"
ME = f"{PREFS_URL}/api/v1/preferences/me"
DOMAIN = "papaia.example.org"


class FakePrefs:
    """`GET` and `PUT /api/v1/preferences/me` of the core service `prefs` (the kit's transport)."""

    def __init__(self) -> None:
        self.record: dict[str, Any] = {
            "sub": "dev-user",
            "locale": "en",
            "appearance": "dark",
            "time_zone": "Pacific/Auckland",
            "welcome_seen": {},
            "preferred_channel": "mail",
            "etag": "e1",
        }
        self.calls: list[tuple[str, Mapping[str, str], dict[str, Any] | None]] = []
        self._serial = 1
        # A status that refuses every PUT (403: the workplace's client may only read).
        self.put_status: int | None = None
        # True: `prefs` cannot be reached.
        self.down = False

    def send(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout: float,
    ) -> tuple[int, bytes]:
        assert url == ME
        change = json.loads(body) if body else None
        self.calls.append((method, dict(headers), change))
        if self.down:
            raise OSError("connection refused")
        if method == "PUT":
            if self.put_status is not None:
                return self.put_status, b'{"error": "refused"}'
            if headers.get("If-Match") != f'"{self.record["etag"]}"':
                return 412, b"{}"
            self.change(**(change or {}))
        return 200, json.dumps(self.record).encode()

    def change(self, **values: Any) -> str:
        """Another module changes the record: a new etag."""
        self._serial += 1
        self.record.update(values, etag=f"e{self._serial}")
        return str(self.record["etag"])

    def methods(self) -> list[str]:
        return [method for method, _, _ in self.calls]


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
        client = make_client(
            prefs_transport=prefs,
            prefs_url=PREFS_URL,
            **exchange_settings(issuer),
            **overrides,
        )
        sign_in(client, token=issuer.person_token(), admin=False)
        # `sign_in` loads /api/v1/me, which reads prefs: start each test as right after the
        # sign-in, with nothing read yet.
        _forget(client, prefs)
        return client

    return factory


def _forget(client: TestClient, prefs: FakePrefs) -> None:
    state: AppState = client.app.state.work  # type: ignore[attr-defined]
    assert state.prefs is not None
    state.prefs.forget("dev-user")
    prefs.calls.clear()


def _state(client: TestClient) -> AppState:
    state: AppState = client.app.state.work  # type: ignore[attr-defined]
    return state


def _html(client: TestClient, path: str = "/") -> dict[str, str | None]:
    response = client.get(path, headers={"Accept-Language": "de"})
    assert response.status_code == 200, response.text
    (html,) = _parse(response.text).of("html")
    return html


def _stored(client: TestClient) -> PersonalSettings:
    """The personal settings as work-db holds them (not as the answers show them)."""
    load = functools.partial(preferences.load, _state(client).db.sessionmaker, "dev-user")
    stored: PersonalSettings = client.portal.call(load)  # type: ignore[union-attr]
    return stored


def _work_db(client: TestClient) -> tuple[str, str]:
    stored = _stored(client)
    return stored.locale, stored.theme


def _seed(client: TestClient, **values: Any) -> None:
    """Personal settings in work-db, as an earlier version of the workplace left them."""
    state = _state(client)
    seeded = _stored(client).model_copy(update=values)
    save = functools.partial(preferences.save, state.db.sessionmaker, "dev-user", seeded)
    client.portal.call(save)  # type: ignore[union-attr]


def _form(client: TestClient, path: str, field: str, value: str) -> httpx.Response:
    token = client.get("/api/v1/me").json()["csrf_token"]
    return client.post(path, data={"pk_csrf": token, field: value}, follow_redirects=False)


def _set_cookie(response: httpx.Response, name: str) -> str:
    found = [c for c in response.headers.get_list("set-cookie") if c.startswith(f"{name}=")]
    assert len(found) == 1, response.headers.get_list("set-cookie")
    return found[0]


def _shared_cookie(response: httpx.Response, name: str) -> str:
    """The cookie `name` for the platform domain; the host-only one of an earlier release is
    removed in the same answer, ahead of it."""
    removal, cookie = (
        c for c in response.headers.get_list("set-cookie") if c.startswith(f"{name}=")
    )
    assert "Max-Age=0" in removal and "Path=/" in removal and "Domain" not in removal
    return cookie


def _principal(client: TestClient) -> Principal:
    state = _state(client)
    cookie = client.cookies[state.settings.session_cookie_name]
    principal = client.portal.call(state.sessions.resolve, cookie)  # type: ignore[union-attr]
    assert principal is not None
    return principal


def _clock(client: TestClient) -> Callable[[float], None]:
    """Give the preference source a clock of the test; returns what moves it on."""
    state = _state(client)
    assert state.prefs is not None
    now = [1000.0]
    state.prefs._clock = lambda: now[0]

    def advance(seconds: float) -> None:
        now[0] += seconds

    return advance


# --- reading ---------------------------------------------------------------------------------


def test_the_first_document_reads_prefs_with_the_exchanged_token(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs, issuer: FakeIssuer
) -> None:
    client = prefs_client()
    assert _html(client) == {"lang": "en", "data-theme": "dark"}
    assert prefs.methods() == ["GET"]
    _, headers, _ = prefs.calls[0]
    claims = jwt.decode(
        headers["Authorization"].removeprefix("Bearer "), options={"verify_signature": False}
    )
    # The person's own token, exchanged for prefs alone.
    assert (claims["sub"], claims["aud"], claims["azp"]) == (
        "dev-user",
        "papaia-prefs",
        "papaia-work",
    )
    assert issuer.exchanges[-1]["audience"] == ["papaia-prefs"]
    # The next document renders from the session's values: no call, no exchange.
    exchanges = len(issuer.exchanges)
    assert _html(client, "/c") == {"lang": "en", "data-theme": "dark"}
    assert prefs.methods() == ["GET"]
    assert len(issuer.exchanges) == exchanges


def test_the_frame_api_carries_the_persons_time_zone(
    prefs_client: Callable[..., TestClient],
) -> None:
    client = prefs_client()
    frame = client.get("/api/v1/frame").json()
    assert (frame["lang"], frame["time_zone"]) == ("en", "Pacific/Auckland")


def test_the_values_are_read_at_sign_in(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    client = prefs_client()
    state = _state(client)
    assert state.prefs is not None
    client.portal.call(state.prefs.load, _principal(client))  # type: ignore[union-attr]
    assert prefs.methods() == ["GET"]
    assert _html(client) == {"lang": "en", "data-theme": "dark"}
    assert prefs.methods() == ["GET"]


def test_a_new_etag_in_pk_ui_reads_prefs_again(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    client = prefs_client()
    _html(client)
    # The same etag: nothing to read.
    client.cookies.set("pk_ui", "dark.en.e1")
    _html(client)
    assert prefs.methods() == ["GET"]
    # Mein Bereich changed the language and appearance and set pk_ui with the new etag.
    etag = prefs.change(locale="de", appearance="light")
    client.cookies.set("pk_ui", f"light.de.{etag}")
    assert _html(client) == {"lang": "de", "data-theme": "light"}
    assert prefs.methods() == ["GET", "GET"]
    _html(client)
    assert prefs.methods() == ["GET", "GET"]


def test_a_change_elsewhere_shows_after_a_minute_without_a_shared_cookie(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    client = prefs_client()
    advance = _clock(client)
    assert _html(client) == {"lang": "en", "data-theme": "dark"}
    # papaia Me changed the values and set pk_ui for its own host only: the workplace sees no
    # cookie, so it reads again once the values are a minute old.
    prefs.change(locale="de", appearance="light")
    advance(REREAD_AFTER - 1)
    assert _html(client) == {"lang": "en", "data-theme": "dark"}
    assert prefs.methods() == ["GET"]
    advance(1)
    assert _html(client) == {"lang": "de", "data-theme": "light"}
    assert prefs.methods() == ["GET", "GET"]
    _html(client)
    assert prefs.methods() == ["GET", "GET"]


def test_the_own_older_pk_ui_is_no_reason_to_read_on_every_page(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    client = prefs_client()
    advance = _clock(client)
    assert _form(client, "/_kit/appearance", "appearance", "light").status_code == 303
    # The workplace's own cookie names the etag of its write.
    client.cookies.set("pk_ui", f"light.en.{prefs.record['etag']}")
    prefs.change(locale="de")
    advance(REREAD_AFTER)
    assert _html(client) == {"lang": "de", "data-theme": "light"}
    calls = len(prefs.calls)
    # The cookie still names the older etag; the values were read for it already.
    _html(client)
    _html(client)
    assert len(prefs.calls) == calls


def test_a_failing_read_after_a_minute_keeps_the_values_and_rests(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    client = prefs_client()
    advance = _clock(client)
    _html(client)
    prefs.down = True
    advance(REREAD_AFTER)
    assert _html(client) == {"lang": "en", "data-theme": "dark"}
    calls = len(prefs.calls)
    advance(RETRY_AFTER - 1)
    assert _html(client) == {"lang": "en", "data-theme": "dark"}
    assert len(prefs.calls) == calls
    prefs.down = False
    prefs.change(locale="de")
    advance(1)
    assert _html(client)["lang"] == "de"


def test_prefs_not_reachable_keeps_the_last_known_values(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    client = prefs_client()
    assert _html(client) == {"lang": "en", "data-theme": "dark"}
    prefs.down = True
    client.cookies.set("pk_ui", "light.de.e9")
    assert _html(client) == {"lang": "en", "data-theme": "dark"}
    # Left alone for a while: no call on every page.
    calls = len(prefs.calls)
    _html(client)
    assert len(prefs.calls) == calls


def test_prefs_never_reached_falls_back_to_work_db(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    prefs.down = True
    client = prefs_client()
    _seed(client, locale="en", theme="light")
    assert _html(client) == {"lang": "en", "data-theme": "light"}


def test_a_refused_read_falls_back_as_well(
    prefs_client: Callable[..., TestClient], issuer: FakeIssuer
) -> None:
    issuer.refuse = "invalid_scope"
    client = prefs_client()
    assert _html(client) == {"lang": "de"}


# --- writing ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "field", "value", "change", "cookie"),
    [
        ("/_kit/appearance", "appearance", "light", {"appearance": "light"}, "light.en"),
        ("/_kit/language", "language", "browser", {"locale": "browser"}, "dark.browser"),
    ],
)
def test_a_form_writes_to_prefs_with_if_match_and_sets_pk_ui(
    prefs_client: Callable[..., TestClient],
    prefs: FakePrefs,
    path: str,
    field: str,
    value: str,
    change: dict[str, str],
    cookie: str,
) -> None:
    client = prefs_client(cookie_domain=DOMAIN)
    _html(client)
    response = _form(client, path, field, value)
    assert response.status_code == 303, response.text
    method, headers, body = prefs.calls[-1]
    assert (method, headers["If-Match"], body) == ("PUT", '"e1"', change)
    assert _shared_cookie(response, "pk_ui") == (
        f"pk_ui={cookie}.e2; Domain={DOMAIN}; Path=/; Secure; SameSite=Lax"
    )
    # Nothing goes to work-db.
    assert _work_db(client) == ("auto", "system")
    # One audit row with the field name, never the value.
    (row,) = [r for r in audit_rows(client) if r.get("aud") == "papaia-prefs"]
    assert (row["operation"], row["result"], row["writer"]) == (
        "write_own",
        "allowed",
        "papaia-work",
    )
    assert row["detail"] == {"objects": list(change)}
    assert value not in json.dumps(row)


def test_without_a_cookie_domain_pk_ui_is_host_only(
    prefs_client: Callable[..., TestClient],
) -> None:
    client = prefs_client()
    response = _form(client, "/_kit/appearance", "appearance", "light")
    assert response.status_code == 303
    assert "domain=" not in _set_cookie(response, "pk_ui").lower()


def test_a_stale_etag_is_read_again_once(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    client = prefs_client()
    _html(client)
    prefs.change(locale="de")
    response = _form(client, "/_kit/appearance", "appearance", "light")
    assert response.status_code == 303
    assert prefs.methods() == ["GET", "PUT", "GET", "PUT"]
    assert (prefs.record["locale"], prefs.record["appearance"]) == ("de", "light")


def test_a_refused_exchange_answers_not_set_up(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs, issuer: FakeIssuer
) -> None:
    client = prefs_client()
    _html(client)
    # The identity provider grants papaia-work no exchange for papaia-prefs any more.
    client.app.state.work.mcp.exchange.forget("dev-user")  # type: ignore[attr-defined]
    issuer.refuse = "invalid_scope"
    response = _form(client, "/_kit/appearance", "appearance", "light")
    assert_envelope(response, "PK-PREFS-001", 403)
    assert "PUT" not in prefs.methods()
    assert _work_db(client) == ("auto", "system")
    (row,) = [r for r in audit_rows(client) if r.get("aud") == "papaia-prefs"]
    assert (row["result"], row["error_code"]) == ("denied", "PK-ACCESS-001")


def test_prefs_refusing_the_write_answers_not_set_up(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    prefs.put_status = 403
    client = prefs_client()
    response = _form(client, "/_kit/language", "language", "de")
    assert_envelope(response, "PK-PREFS-001", 403)
    assert _work_db(client) == ("auto", "system")


def test_prefs_down_while_writing_is_a_failure_of_prefs(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    client = prefs_client()
    _html(client)
    prefs.down = True
    response = _form(client, "/_kit/appearance", "appearance", "light")
    assert_envelope(response, "PK-UPSTREAM-001", 503)
    assert _work_db(client) == ("auto", "system")


def test_a_value_the_form_does_not_offer_is_still_refused(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    client = prefs_client()
    response = _form(client, "/_kit/appearance", "appearance", "system")
    assert_envelope(response, "PK-INPUT-001", 400)
    assert "PUT" not in prefs.methods()


# --- the sidebar cookie and the fallback without prefs ----------------------------------------


def test_the_sidebar_cookie_takes_the_cookie_domain(
    make_client: Callable[..., TestClient],
) -> None:
    client = make_client(cookie_domain=DOMAIN)
    client.get("/auth/login")
    response = _form(client, "/_kit/sidebar", "sidebar", "collapsed")
    cookie = _shared_cookie(response, "pk_sidebar")
    assert cookie.startswith("pk_sidebar=collapsed;") and f"Domain={DOMAIN}" in cookie


@pytest.mark.parametrize("value", ["", "  ", None])
def test_an_empty_cookie_domain_keeps_one_sidebar_cookie_for_the_host(
    make_client: Callable[..., TestClient], value: str | None
) -> None:
    # As the start reads it: the fixture changes settings without validating them.
    domain = _settings(auth_mode="dev", cookie_domain=value).cookie_domain
    client = make_client(cookie_domain=domain)
    client.get("/auth/login")
    response = _form(client, "/_kit/sidebar", "sidebar", "collapsed")
    cookie = _set_cookie(response, "pk_sidebar")
    assert "domain=" not in cookie.lower() and "Max-Age=0" not in cookie


def test_without_a_prefs_url_the_frame_keeps_work_db(
    signed_in: TestClient,
) -> None:
    state = _state(signed_in)
    assert state.prefs is None
    assert isinstance(preference_source(state), LocalPreferences)
    response = _form(signed_in, "/_kit/appearance", "appearance", "dark")
    assert response.status_code == 303
    # No pk_ui: no other module would know the value.
    assert response.headers.get_list("set-cookie") == []
    assert _work_db(signed_in) == ("auto", "dark")


def test_with_a_prefs_url_the_frame_asks_prefs(prefs_client: Callable[..., TestClient]) -> None:
    state = _state(prefs_client())
    assert isinstance(preference_source(state), PlatformPreferences)


def test_a_session_that_ends_drops_its_values(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    client = prefs_client()
    _html(client)
    state = _state(client)
    principal = _principal(client)
    client.portal.call(state.sessions.destroy, principal.session_id_hash)  # type: ignore[union-attr]
    sign_in(client, token=FakeIssuer().person_token(), admin=False)
    _html(client)
    assert prefs.methods() == ["GET", "GET"]


# --- the personal settings: /api/v1/me/settings, /api/v1/me and the module API ------------------


def _patch(client: TestClient, **values: Any) -> httpx.Response:
    return client.patch("/api/v1/me/settings", json=values)


def test_the_settings_answer_language_and_appearance_from_prefs(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    client = prefs_client()
    # work-db still holds what an earlier version of the workplace stored.
    _seed(client, locale="de", theme="light", send_on_enter=False)
    settings = client.get("/api/v1/me/settings").json()
    assert (settings["locale"], settings["theme"], settings["send_on_enter"]) == (
        "en",
        "dark",
        False,
    )
    assert client.get("/api/v1/me").json()["settings"] == settings
    # The frame and the settings read the same values: one call to prefs.
    assert _html(client) == {"lang": "en", "data-theme": "dark"}
    assert prefs.methods() == ["GET"]


def test_the_settings_say_auto_where_prefs_says_browser(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    prefs.record.update(locale="browser", appearance="system")
    settings = prefs_client().get("/api/v1/me/settings").json()
    assert (settings["locale"], settings["theme"]) == ("auto", "system")


def test_the_settings_follow_a_change_in_another_module(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    client = prefs_client()
    client.get("/api/v1/me/settings")
    # papaia Me changed language and appearance and set pk_ui with the new etag; the front end
    # loads /api/v1/me again on pk:preferences.
    etag = prefs.change(locale="de", appearance="system")
    client.cookies.set("pk_ui", f"system.de.{etag}")
    settings = client.get("/api/v1/me").json()["settings"]
    assert (settings["locale"], settings["theme"]) == ("de", "system")
    assert prefs.methods() == ["GET", "GET"]


def test_the_settings_fall_back_to_work_db_while_prefs_was_never_reached(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    prefs.down = True
    client = prefs_client()
    _seed(client, locale="en", theme="light")
    settings = client.get("/api/v1/me/settings").json()
    assert (settings["locale"], settings["theme"]) == ("en", "light")


def test_the_settings_write_language_and_appearance_to_prefs(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    client = prefs_client(cookie_domain=DOMAIN)
    _seed(client, locale="de", theme="light")
    response = _patch(client, locale="auto", theme="system", send_on_enter=False)
    assert response.status_code == 200, response.text
    # One write with both fields; `system` is a value of the settings, unlike the footer form.
    assert prefs.methods() == ["GET", "PUT"]
    method, headers, body = prefs.calls[-1]
    assert (method, headers["If-Match"], body) == (
        "PUT",
        '"e1"',
        {"locale": "browser", "appearance": "system"},
    )
    assert _shared_cookie(response, "pk_ui") == (
        f"pk_ui=system.browser.e2; Domain={DOMAIN}; Path=/; Secure; SameSite=Lax"
    )
    answer = response.json()
    assert (answer["locale"], answer["theme"], answer["send_on_enter"]) == (
        "auto",
        "system",
        False,
    )
    # The other settings go to work-db; its language and appearance stay as they were.
    stored = _stored(client)
    assert (stored.locale, stored.theme, stored.send_on_enter) == ("de", "light", False)
    (row,) = [r for r in audit_rows(client) if r.get("aud") == "papaia-prefs"]
    assert (row["operation"], row["result"]) == ("write_own", "allowed")
    assert row["detail"] == {"objects": ["appearance", "locale"]}
    assert "system" not in json.dumps(row)
    # The answer was the new values: the next page needs no call.
    client.cookies.set("pk_ui", "system.browser.e2")
    assert _html(client) == {"lang": "de"}
    assert prefs.methods() == ["GET", "PUT"]


def test_the_settings_write_one_field_alone(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    client = prefs_client()
    response = _patch(client, locale="de")
    assert response.status_code == 200, response.text
    assert prefs.calls[-1][2] == {"locale": "de"}
    assert (response.json()["locale"], response.json()["theme"]) == ("de", "dark")
    assert "domain=" not in _set_cookie(response, "pk_ui").lower()


def test_other_settings_leave_prefs_alone(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    client = prefs_client()
    response = _patch(client, show_reasoning=True)
    assert response.status_code == 200, response.text
    assert "PUT" not in prefs.methods()
    assert "pk_ui" not in response.headers.get("set-cookie", "")
    assert _stored(client).show_reasoning is True
    assert (response.json()["locale"], response.json()["theme"]) == ("en", "dark")


def test_a_refused_exchange_on_the_settings_answers_not_set_up(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs, issuer: FakeIssuer
) -> None:
    client = prefs_client()
    client.get("/api/v1/me/settings")
    client.app.state.work.mcp.exchange.forget("dev-user")  # type: ignore[attr-defined]
    issuer.refuse = "invalid_scope"
    response = _patch(client, theme="light", send_on_enter=False)
    assert_envelope(response, "PK-PREFS-001", 403)
    assert "PUT" not in prefs.methods()
    # Nothing of the request is stored, in work-db neither.
    stored = _stored(client)
    assert (stored.theme, stored.send_on_enter) == ("system", True)
    (row,) = [r for r in audit_rows(client) if r.get("aud") == "papaia-prefs"]
    assert (row["result"], row["error_code"]) == ("denied", "PK-ACCESS-001")


def test_prefs_refusing_the_settings_answers_not_set_up(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    prefs.put_status = 403
    client = prefs_client()
    response = _patch(client, locale="de", about_me="Controlling")
    assert_envelope(response, "PK-PREFS-001", 403)
    stored = _stored(client)
    assert (stored.locale, stored.about_me) == ("auto", "")


def test_prefs_down_while_saving_the_settings_stores_nothing(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    client = prefs_client()
    client.get("/api/v1/me/settings")
    prefs.down = True
    response = _patch(client, theme="dark", notes_enabled=False)
    assert_envelope(response, "PK-UPSTREAM-001", 503)
    stored = _stored(client)
    assert (stored.theme, stored.notes_enabled) == ("system", True)


def test_an_invalid_language_is_refused_before_prefs(
    prefs_client: Callable[..., TestClient], prefs: FakePrefs
) -> None:
    client = prefs_client()
    assert _patch(client, locale="fr").status_code == 422
    assert _patch(client, theme=None).status_code == 422
    assert "PUT" not in prefs.methods()


def test_without_a_prefs_url_the_settings_keep_work_db(signed_in: TestClient) -> None:
    response = _patch(signed_in, locale="en", theme="dark")
    assert response.status_code == 200, response.text
    assert response.headers.get_list("set-cookie") == []
    assert _work_db(signed_in) == ("en", "dark")
    settings = signed_in.get("/api/v1/me").json()["settings"]
    assert (settings["locale"], settings["theme"]) == ("en", "dark")


def test_the_module_api_for_papaia_me_leaves_language_and_appearance_alone(
    make_client: Callable[..., TestClient],
    issuer: FakeIssuer,
    prefs: FakePrefs,
    tmp_path: Path,
) -> None:
    client = make_client(
        prefs_transport=prefs,
        prefs_url=PREFS_URL,
        me_keys=realm().keys,
        me_allowlist_file=str(allow_list(tmp_path)),
        **exchange_settings(issuer),
    )
    sign_in(client, token=issuer.person_token(), admin=False)
    _forget(client, prefs)
    _seed(client, locale="en", theme="light")
    headers = bearer(realm().token(issuer=MCP_ISSUER))
    read = client.get(ME_BASE, headers=headers)
    assert read.status_code == 200, read.text
    view = read.json()["groups"]["conversation"]
    assert not {"locale", "theme"} & set(view["values"])
    changed = view["values"] | {"send_on_enter": False}
    written = client.put(
        f"{ME_BASE}/conversation",
        json=changed,
        headers=headers | {"If-Match": view["etag"], "Idempotency-Key": new_key()},
    )
    assert written.status_code == 200, written.text
    # papaia Me writes language and appearance to prefs itself; the workplace's module API
    # neither reads nor writes them, and keeps what work-db holds.
    assert prefs.calls == []
    stored = _stored(client)
    assert (stored.locale, stored.theme, stored.send_on_enter) == ("en", "light", False)


# --- settings -----------------------------------------------------------------------------------


_settings = functools.partial(Settings, _env_file=None, secret_key=SECRET)
_OIDC = {"auth_mode": "oidc", "oidc_issuer": "https://id.example.org", "oidc_client_secret": "s"}


@pytest.mark.parametrize("value", ["", "  "])
def test_an_empty_cookie_domain_is_host_only(value: str) -> None:
    assert _settings(auth_mode="dev", cookie_domain=value).cookie_domain is None


@pytest.mark.parametrize("value", ["Papaia.example.org", "papaia..org", ".example.org", "a b"])
def test_a_cookie_domain_must_be_a_lower_case_host_name(value: str) -> None:
    with pytest.raises(ValidationError):
        _settings(auth_mode="dev", cookie_domain=value)


def test_a_cookie_domain_must_cover_the_host_of_the_public_url() -> None:
    with pytest.raises(ValidationError, match="WORK_COOKIE_DOMAIN must be the host"):
        _settings(auth_mode="dev", public_url="https://work.example.com", cookie_domain=DOMAIN)
    with pytest.raises(ValidationError, match="WORK_COOKIE_DOMAIN must be the host"):
        _settings(auth_mode="dev", public_url=f"https://work{DOMAIN}", cookie_domain=DOMAIN)


@pytest.mark.parametrize(
    "url", [f"https://work.{DOMAIN}", f"https://{DOMAIN}", "https://WORK.PAPAIA.EXAMPLE.ORG:8443"]
)
def test_a_cookie_domain_at_or_above_the_host_is_kept(url: str) -> None:
    assert _settings(auth_mode="dev", public_url=url, cookie_domain=DOMAIN).cookie_domain == DOMAIN


@pytest.mark.parametrize("value", ["", "  "])
def test_an_empty_prefs_url_is_not_configured(value: str) -> None:
    assert _settings(auth_mode="dev", prefs_url=value).prefs_url == ""


def test_a_prefs_url_is_kept_without_a_trailing_slash() -> None:
    assert _settings(**_OIDC, prefs_url="http://prefs:8080/").prefs_url == PREFS_URL


@pytest.mark.parametrize(
    "value", ["prefs:8080", "ftp://prefs", "http://u:p@prefs", "http://prefs/api", "http://prefs?x"]
)
def test_a_prefs_url_must_be_an_address_without_path(value: str) -> None:
    with pytest.raises(ValidationError):
        _settings(**_OIDC, prefs_url=value)


def test_a_prefs_url_needs_the_sign_in_of_the_identity_provider() -> None:
    with pytest.raises(ValidationError, match="WORK_PREFS_URL needs WORK_AUTH_MODE=oidc"):
        _settings(auth_mode="dev", prefs_url=PREFS_URL)
