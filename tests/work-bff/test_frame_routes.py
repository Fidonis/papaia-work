"""Routes of the kit's frame: the footer forms, the 303 back, the page after signing out, the
logo, the kit's files, /me and the sign-out form."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from collections.abc import Callable
from functools import partial
from importlib.resources import files
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient
from papaia_kit import ui_dist_dir
from pydantic import ValidationError

from conftest import SECRET, assert_envelope
from test_oidc import ISSUER, FakeIdP
from work_bff.auth.sessions import Principal
from work_bff.config import Settings
from work_bff.frame.preferences import FramePreferences, preference_source
from work_bff.frame.routes import back_target, dist_files
from work_bff.state import AppState

KIT_EXAMPLE = "_data/contract/examples/platform-services.example.json"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + bytes(32)
SVG = (
    b'<?xml version="1.0" encoding="UTF-8"?>\n'
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="10" height="10"/>'
    b"</svg>\n"
)


def _state(client: TestClient) -> AppState:
    state: AppState = client.app.state.work  # type: ignore[attr-defined]
    return state


def _csrf(client: TestClient) -> str:
    token: str = client.get("/api/v1/me").json()["csrf_token"]
    return token


def _post(
    client: TestClient, path: str, fields: dict[str, Any], referer: str | None = None
) -> httpx.Response:
    headers = {"Referer": referer} if referer else {}
    return client.post(path, data=fields, headers=headers, follow_redirects=False)


def _settings(client: TestClient) -> dict[str, Any]:
    settings: dict[str, Any] = client.get("/api/v1/me/settings").json()
    return settings


def _cookie_header(response: httpx.Response, name: str) -> str:
    found = [c for c in response.headers.get_list("set-cookie") if c.startswith(f"{name}=")]
    assert len(found) == 1, response.headers.get_list("set-cookie")
    return found[0]


# --- the forms: session, token and fields ----------------------------------------------------


@pytest.mark.parametrize(
    ("path", "field", "value"),
    [
        ("/_kit/sidebar", "sidebar", "collapsed"),
        ("/_kit/appearance", "appearance", "dark"),
        ("/_kit/language", "language", "en"),
    ],
)
def test_a_form_without_the_token_or_with_a_wrong_one_is_refused(
    signed_in: TestClient, path: str, field: str, value: str
) -> None:
    before = _settings(signed_in)
    missing = _post(signed_in, path, {field: value})
    assert_envelope(missing, "WORK-AUTH-001", 409)
    wrong = _post(signed_in, path, {"pk_csrf": "not-the-token-of-this-session", field: value})
    assert_envelope(wrong, "WORK-AUTH-001", 409)
    empty = _post(signed_in, path, {"pk_csrf": "", field: value})
    assert_envelope(empty, "WORK-AUTH-001", 409)
    assert _settings(signed_in) == before
    assert "pk_sidebar" not in signed_in.cookies


def test_the_api_header_does_not_replace_the_form_field(signed_in: TestClient) -> None:
    # signed_in sends X-CSRF-Token with every request; a form still needs pk_csrf.
    assert signed_in.headers["X-CSRF-Token"]
    assert_envelope(
        _post(signed_in, "/_kit/sidebar", {"sidebar": "collapsed"}), "WORK-AUTH-001", 409
    )


def test_a_token_sent_twice_is_refused(signed_in: TestClient) -> None:
    token = _csrf(signed_in)
    response = _post(signed_in, "/_kit/sidebar", {"pk_csrf": [token, token], "sidebar": "pinned"})
    assert_envelope(response, "WORK-AUTH-001", 409)


@pytest.mark.parametrize(
    "fields",
    [
        {"sidebar": "collapsed", "appearance": "dark"},  # a field of another form
        {"sidebar": "collapsed", "next": "https://elsewhere.example"},
        {"sidebar": ["collapsed", "pinned"]},  # a field twice
        {"sidebar": "sideways"},  # a value the form does not offer
        {"sidebar": ""},
        {},  # the value is missing
    ],
)
def test_fields_beyond_the_form_and_unknown_values_are_refused(
    signed_in: TestClient, fields: dict[str, Any]
) -> None:
    response = _post(signed_in, "/_kit/sidebar", {"pk_csrf": _csrf(signed_in), **fields})
    assert_envelope(response, "PK-INPUT-001", 400)
    assert "pk_sidebar" not in signed_in.cookies


def test_only_url_encoded_forms_are_read(signed_in: TestClient) -> None:
    token = _csrf(signed_in)
    as_json = signed_in.post("/_kit/sidebar", json={"pk_csrf": token, "sidebar": "collapsed"})
    assert_envelope(as_json, "PK-INPUT-001", 400)
    multipart = signed_in.post(
        "/_kit/sidebar", files={"pk_csrf": (None, token), "sidebar": (None, "collapsed")}
    )
    assert_envelope(multipart, "PK-INPUT-001", 400)
    too_large = signed_in.post(
        "/_kit/sidebar",
        content=f"pk_csrf={token}&sidebar=collapsed&x={'a' * 5000}",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert_envelope(too_large, "PK-INPUT-001", 400)
    malformed = signed_in.post(
        "/_kit/sidebar",
        content=f"pk_csrf={token}&sidebar",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert_envelope(malformed, "PK-INPUT-001", 400)


def test_a_form_without_a_session_is_refused(client: TestClient) -> None:
    response = _post(client, "/_kit/sidebar", {"pk_csrf": "x" * 43, "sidebar": "collapsed"})
    assert_envelope(response, "PK-AUTH-001", 401)


def test_a_form_needs_no_role_of_the_workplace(client: TestClient) -> None:
    # The frame's forms also serve a person who only sees "Kein Zugang".
    state = _state(client)
    create = partial(
        state.sessions.create, sub="guest", name="Gast", email="", roles=[], tokens=None
    )
    cookie = client.portal.call(create)  # type: ignore[union-attr]
    client.cookies.set("work_session", cookie)
    principal = client.portal.call(state.sessions.resolve, cookie)  # type: ignore[union-attr]
    assert principal is not None
    assert_envelope(client.get("/api/v1/me"), "PK-ACCESS-001", 403)
    response = _post(
        client, "/_kit/sidebar", {"pk_csrf": principal.csrf_token, "sidebar": "collapsed"}
    )
    assert response.status_code == 303


# --- the values ------------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["pinned", "collapsed"])
def test_the_sidebar_is_a_cookie_of_one_year(signed_in: TestClient, value: str) -> None:
    response = _post(signed_in, "/_kit/sidebar", {"pk_csrf": _csrf(signed_in), "sidebar": value})
    assert response.status_code == 303
    cookie = _cookie_header(response, "pk_sidebar")
    attributes = {part.strip().split("=", 1)[0].lower(): part for part in cookie.split(";")}
    assert cookie.startswith(f"pk_sidebar={value};")
    assert attributes["max-age"].strip() == "Max-Age=31536000"
    assert attributes["path"].strip() == "Path=/"
    assert attributes["samesite"].strip().lower() == "samesite=lax"
    assert "httponly" in attributes
    assert "secure" not in attributes  # WORK_COOKIE_SECURE=false in development


def test_the_sidebar_cookie_is_secure_behind_https(make_client: Callable[..., TestClient]) -> None:
    client = make_client(cookie_secure=True, public_url="https://testserver")
    client.base_url = httpx.URL("https://testserver")
    client.get("/auth/login")
    response = _post(client, "/_kit/sidebar", {"pk_csrf": _csrf(client), "sidebar": "collapsed"})
    assert response.status_code == 303
    cookie = _cookie_header(response, "pk_sidebar")
    assert "secure" in [part.strip().lower() for part in cookie.split(";")]


@pytest.mark.parametrize(("value", "stored"), [("dark", "dark"), ("light", "light")])
def test_the_appearance_is_stored(signed_in: TestClient, value: str, stored: str) -> None:
    response = _post(
        signed_in, "/_kit/appearance", {"pk_csrf": _csrf(signed_in), "appearance": value}
    )
    assert response.status_code == 303
    assert _settings(signed_in)["theme"] == stored


@pytest.mark.parametrize("value", ["system", "auto", "Dark"])
def test_an_appearance_the_button_does_not_send_is_refused(
    signed_in: TestClient, value: str
) -> None:
    token = _csrf(signed_in)
    _post(signed_in, "/_kit/appearance", {"pk_csrf": token, "appearance": "dark"})
    response = _post(signed_in, "/_kit/appearance", {"pk_csrf": token, "appearance": value})
    assert_envelope(response, "PK-INPUT-001", 400)
    assert _settings(signed_in)["theme"] == "dark"


@pytest.mark.parametrize(("value", "stored"), [("de", "de"), ("en", "en"), ("browser", "auto")])
def test_the_language_is_stored(signed_in: TestClient, value: str, stored: str) -> None:
    token = _csrf(signed_in)
    # From another setting, so that each case is a change.
    _post(
        signed_in, "/_kit/language", {"pk_csrf": token, "language": "de" if value != "de" else "en"}
    )
    response = _post(signed_in, "/_kit/language", {"pk_csrf": token, "language": value})
    assert response.status_code == 303
    assert _settings(signed_in)["locale"] == stored


@pytest.mark.parametrize("value", ["auto", "fr", "DE"])
def test_a_language_the_menu_does_not_offer_is_refused(signed_in: TestClient, value: str) -> None:
    response = _post(signed_in, "/_kit/language", {"pk_csrf": _csrf(signed_in), "language": value})
    assert_envelope(response, "PK-INPUT-001", 400)
    assert _settings(signed_in)["locale"] == "auto"


def test_the_forms_keep_the_other_personal_settings(signed_in: TestClient) -> None:
    signed_in.patch("/api/v1/me/settings", json={"about_me": "Controlling", "theme": "light"})
    _post(signed_in, "/_kit/language", {"pk_csrf": _csrf(signed_in), "language": "en"})
    settings = _settings(signed_in)
    assert (settings["about_me"], settings["theme"], settings["locale"]) == (
        "Controlling",
        "light",
        "en",
    )


def _current(client: TestClient, accept_language: str | None) -> FramePreferences:
    state = _state(client)
    principal: Principal | None = client.portal.call(  # type: ignore[union-attr]
        state.sessions.resolve, client.cookies["work_session"]
    )
    assert principal is not None
    current = partial(preference_source(state).current, principal, accept_language=accept_language)
    found: FramePreferences = client.portal.call(current)  # type: ignore[union-attr]
    return found


def test_the_preference_source_reads_language_appearance_and_zone(signed_in: TestClient) -> None:
    first = _current(signed_in, "en-GB,en;q=0.9,de;q=0.5")
    assert (first.lang, first.language_setting, first.theme) == ("en", "browser", "system")
    assert first.time_zone == ZoneInfo("Europe/Berlin")
    assert _current(signed_in, None).lang == "de"
    token = _csrf(signed_in)
    _post(signed_in, "/_kit/language", {"pk_csrf": token, "language": "de"})
    _post(signed_in, "/_kit/appearance", {"pk_csrf": token, "appearance": "dark"})
    chosen = _current(signed_in, "en")
    assert chosen.shell_fields() == {"locale": "de", "language_setting": "de", "theme": "dark"}


def test_the_time_zone_comes_from_the_settings(make_client: Callable[..., TestClient]) -> None:
    client = make_client(time_zone="Pacific/Auckland")
    client.get("/auth/login")
    assert _current(client, None).time_zone == ZoneInfo("Pacific/Auckland")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("time_zone", "Mars/Olympus"),
        ("time_zone", ""),
        ("time_zone", "../etc/passwd"),
        ("installation_name", ""),
        ("installation_name", "x" * 61),
        ("installation_name", "Muster\nAG"),
        ("installation_name", "Muster​AG"),  # zero width space
        ("installation_name", "Muster‮AG"),  # right-to-left override
    ],
)
def test_settings_of_the_frame_are_checked(field: str, value: str) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, secret_key=SECRET, auth_mode="dev", **{field: value})  # type: ignore[arg-type]


def test_the_defaults_of_the_frame_settings_pass() -> None:
    settings = Settings(
        _env_file=None, secret_key=SECRET, auth_mode="dev", installation_name="Muster & Söhne"
    )
    assert (settings.installation_name, settings.time_zone) == ("Muster & Söhne", "Europe/Berlin")


# --- the 303 back ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("referer", "expected"),
    [
        ("http://testserver/c/k3w9?tab=2#part", "/c/k3w9?tab=2"),
        ("http://TESTSERVER/analyses", "/analyses"),
        ("http://testserver", "/"),
        (None, "/"),
        ("", "/"),
        ("//evil.example/c", "/"),
        ("http://evil.example/c", "/"),
        ("http://testserver.evil.example/c", "/"),
        ("http://testserver:8080/c", "/"),
        ("http://testserver//evil.example/c", "/"),
        ("http://testserver/\\evil.example", "/"),
        ("http://testserver\\@evil.example/", "/"),
        ("https://testserver/c", "/"),  # another scheme
        ("javascript:alert(1)", "/"),
        ("/c/k3w9", "/"),  # not an address
        ("http://[testserver/c", "/"),
        ("http://testserver/c\r\nLocation: http://evil.example", "/"),
        ("http://testserver/" + "a" * 2100, "/"),
    ],
)
def test_back_in_development_over_http(referer: str | None, expected: str) -> None:
    assert back_target(referer, "http://testserver") == expected


@pytest.mark.parametrize(
    ("referer", "expected"),
    [
        ("https://work.example.org/mail/a/b?q=1", "/mail/a/b?q=1"),
        ("http://work.example.org/mail", "/"),  # http on https
        ("https://work.example.org.evil.example/", "/"),
        ("https://work.example.org:8443/c", "/"),
        ("https://other.example.org/c", "/"),
        ("https://work.example.org//evil.example/c", "/"),
        ("https://work.example.org/\\evil.example", "/"),
        ("//work.example.org/c", "/"),
        ("https://[work.example.org/c", "/"),
        (None, "/"),
    ],
)
def test_back_over_https_through_the_kit(referer: str | None, expected: str) -> None:
    assert back_target(referer, "https://work.example.org") == expected


@pytest.mark.parametrize(
    ("referer", "location"),
    [
        ("http://testserver/analyses?sort=name", "/analyses?sort=name"),
        ("http://evil.example/analyses", "/"),
        ("//evil.example/analyses", "/"),
        (None, "/"),
    ],
)
def test_each_form_answers_303_back_to_a_page_of_the_workplace(
    signed_in: TestClient, referer: str | None, location: str
) -> None:
    token = _csrf(signed_in)
    forms = [
        ("/_kit/sidebar", {"sidebar": "collapsed"}),
        ("/_kit/appearance", {"appearance": "dark"}),
        ("/_kit/language", {"language": "en"}),
    ]
    for path, fields in forms:
        response = _post(signed_in, path, {"pk_csrf": token, **fields}, referer=referer)
        assert response.status_code == 303, path
        assert response.headers["location"] == location, path


def test_the_303_follows_the_https_origin(make_client: Callable[..., TestClient]) -> None:
    client = make_client(public_url="https://work.example.org")
    client.get("/auth/login")
    token = _csrf(client)
    fields = {"pk_csrf": token, "sidebar": "pinned"}
    same = _post(client, "/_kit/sidebar", fields, referer="https://work.example.org/c/1")
    assert same.headers["location"] == "/c/1"
    plain = _post(client, "/_kit/sidebar", fields, referer="http://work.example.org/c/1")
    assert plain.headers["location"] == "/"


# --- the page after signing out --------------------------------------------------------------


def _style_hash(page: str) -> str:
    styles = re.findall(r"<style>(.*?)</style>", page, re.DOTALL)
    assert len(styles) == 1
    digest = hashlib.sha256(styles[0].encode("utf-8")).digest()
    return f"'sha256-{base64.b64encode(digest).decode('ascii')}'"


def _policy(response: httpx.Response) -> dict[str, str]:
    directives = (d.strip() for d in response.headers["content-security-policy"].split(";"))
    return dict(d.split(" ", 1) for d in directives if d)


def test_the_signed_out_page_needs_no_session(client: TestClient) -> None:
    response = client.get("/_kit/signed-out")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    page = response.text
    assert '<html lang="de">' in page
    assert '<span class="pk-edge-name">papaia</span>' in page
    assert "<script" not in page and "<!--pk-slot" not in page
    assert _policy(response) == {
        "default-src": "'none'",
        "style-src": _style_hash(page),
        "img-src": "data:",
        "base-uri": "'none'",
        "form-action": "'none'",
        "frame-ancestors": "'none'",
    }
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["vary"] == "Accept-Language"


def test_the_signed_out_page_speaks_the_browser_language(
    make_client: Callable[..., TestClient],
) -> None:
    client = make_client(installation_name="Muster & Söhne")
    response = client.get("/_kit/signed-out", headers={"Accept-Language": "en-US,en;q=0.8"})
    assert '<html lang="en">' in response.text
    assert '<span class="pk-edge-name">Muster &amp; Söhne</span>' in response.text
    assert _policy(response)["style-src"] == _style_hash(response.text)


def test_the_signed_out_page_carries_the_catalogue_branding(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    client = make_client(mcp_directory_file=str(_catalogue(tmp_path, PNG)))
    response = client.get("/_kit/signed-out")
    assert '<span class="pk-edge-name">Beispiel GmbH</span>' in response.text
    assert 'src="data:image/png;base64,' in response.text
    assert _policy(response)["style-src"] == _style_hash(response.text)


# --- the logo --------------------------------------------------------------------------------


def _catalogue(
    tmp_path: Path, logo: bytes | None, *, digest: str | None = None, with_digest: bool = True
) -> Path:
    folder = tmp_path / "platform"
    folder.mkdir(exist_ok=True)
    data = json.loads((files("papaia_kit") / KIT_EXAMPLE).read_text(encoding="utf-8"))
    if with_digest:
        data["branding"]["logo_sha256"] = digest or hashlib.sha256(logo or b"").hexdigest()
    else:
        del data["branding"]["logo_sha256"]
    path = folder / "services.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    if logo is not None:
        (folder / "brand-logo").write_bytes(logo)
    return path


def test_without_a_catalogue_there_is_no_logo(client: TestClient, tmp_path: Path) -> None:
    # A brand-logo file alone is never served.
    (tmp_path / "brand-logo").write_bytes(PNG)
    assert_envelope(client.get("/_kit/brand/logo"), "PK-ACCESS-001", 404)


@pytest.mark.parametrize(
    ("logo", "options"),
    [
        (PNG, {"digest": "0" * 64}),  # the digest does not match
        (PNG, {"with_digest": False}),  # the catalogue names no logo
        (None, {"digest": "0" * 64}),  # no file
        (b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', {}),
        (b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"></svg>', {}),
        (b'<svg xmlns="http://www.w3.org/2000/svg"><a href="javascript:x()"/></svg>', {}),
        (b"GIF89a" + bytes(32), {}),  # neither PNG nor SVG
        (b"<html><body>logo</body></html>", {}),
        (PNG + bytes(512 * 1024), {}),  # larger than 512 KiB
    ],
)
def test_a_logo_that_does_not_pass_is_not_served(
    make_client: Callable[..., TestClient],
    tmp_path: Path,
    logo: bytes | None,
    options: dict[str, Any],
) -> None:
    client = make_client(mcp_directory_file=str(_catalogue(tmp_path, logo, **options)))
    assert_envelope(client.get("/_kit/brand/logo"), "PK-ACCESS-001", 404)


@pytest.mark.parametrize(("logo", "media_type"), [(PNG, "image/png"), (SVG, "image/svg+xml")])
def test_the_checked_logo_is_served(
    make_client: Callable[..., TestClient], tmp_path: Path, logo: bytes, media_type: str
) -> None:
    client = make_client(mcp_directory_file=str(_catalogue(tmp_path, logo)))
    digest = hashlib.sha256(logo).hexdigest()
    response = client.get(f"/_kit/brand/logo?v={digest}")
    assert response.status_code == 200
    assert response.content == logo
    assert response.headers["content-type"].startswith(media_type)
    assert response.headers["content-security-policy"] == (
        "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    )
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "public, max-age=31536000, immutable"
    # Without the digest in the address the browser asks again.
    assert client.get("/_kit/brand/logo").headers["cache-control"] == "no-cache"


# --- the kit's files -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "media_type"),
    [
        ("css/papaia-kit.css", "text/css; charset=utf-8"),
        ("js/shell.js", "text/javascript; charset=utf-8"),
        ("js/theme-sync.js", "text/javascript; charset=utf-8"),
        ("icons/sprite.svg", "image/svg+xml"),
        ("fonts/manrope-latin-800-normal.woff2", "font/woff2"),
    ],
)
def test_the_kit_files_are_served_with_their_type(
    client: TestClient, path: str, media_type: str
) -> None:
    response = client.get(f"/_kit/0.2.0/{path}")
    assert response.status_code == 200
    assert response.headers["content-type"] == media_type
    assert response.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.content == (ui_dist_dir() / path).read_bytes()


def test_every_file_a_page_loads_is_on_the_list() -> None:
    listed = {f"{folder}/{name}" for folder, name in dist_files()}
    root = ui_dist_dir()
    expected = {
        str(p.relative_to(root))
        for folder in ("css", "js", "fonts", "icons")
        for p in (root / folder).iterdir()
        if p.suffix in {".css", ".js", ".woff2", ".svg"}
    }
    assert listed == expected
    assert "css/papaia-kit.css" in listed and "js/shell.js" in listed


@pytest.mark.parametrize(
    "path",
    [
        "/_kit/0.2.0/icons/NOTICE.txt",  # in the folder, but no file a page loads
        "/_kit/0.2.0/fonts/LICENSE-OFL-1.1-Manrope.txt",
        "/_kit/0.2.0/proxy/404.de.html",  # a folder of the dist directory not on the list
        "/_kit/0.2.0/css/missing.css",
        "/_kit/0.2.0/SHA256SUMS",
        "/_kit/0.1.0/css/papaia-kit.css",  # another version
        "/_kit/0.2.0/css/..%2Fsigned-out.de.html",
        "/_kit/0.2.0/css/%2e%2e%2f%2e%2e%2fSHA256SUMS",
        "/_kit/0.2.0/css/..%5Csigned-out.de.html",
        "/_kit/0.2.0/fonts/.hidden.woff2",
    ],
)
def test_nothing_else_is_served_from_the_kit(client: TestClient, path: str) -> None:
    response = client.get(path)
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"


# --- /me -------------------------------------------------------------------------------------


def test_me_leads_to_the_settings_without_papaia_me(client: TestClient) -> None:
    response = client.get("/me", follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (303, "/settings")


def test_me_leads_to_papaia_me_when_configured(make_client: Callable[..., TestClient]) -> None:
    client = make_client(me_url="https://me.example.org/start")
    response = client.get("/me", follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (
        303,
        "https://me.example.org/start",
    )


# --- signing out with the form ---------------------------------------------------------------


def test_the_sign_out_form_without_an_identity_provider(signed_in: TestClient) -> None:
    token = _csrf(signed_in)
    response = _post(signed_in, "/auth/logout", {"pk_csrf": token})
    assert response.status_code == 303
    assert response.headers["location"] == "/_kit/signed-out"
    assert _cookie_header(response, "work_session")
    assert_envelope(signed_in.get("/api/v1/me"), "PK-AUTH-001", 401)


def test_the_sign_out_form_needs_the_token(signed_in: TestClient) -> None:
    # A form without fields still says what it is; X-CSRF-Token does not stand in for pk_csrf.
    empty = signed_in.post(
        "/auth/logout",
        content=b"",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        follow_redirects=False,
    )
    assert_envelope(empty, "WORK-AUTH-001", 409)
    bad = _post(signed_in, "/auth/logout", {"pk_csrf": _csrf(signed_in), "next": "/x"})
    assert_envelope(bad, "PK-INPUT-001", 400)
    assert signed_in.get("/api/v1/me").status_code == 200


def test_the_json_sign_out_of_work_web_stays(signed_in: TestClient) -> None:
    response = signed_in.post("/auth/logout")
    assert response.json() == {"redirect": "/"}
    assert_envelope(signed_in.get("/api/v1/me"), "PK-AUTH-001", 401)


class IdPWithoutEndSession(FakeIdP):
    """An identity provider whose metadata names no end-session endpoint."""

    def handler(self, request: httpx.Request) -> httpx.Response:
        response = super().handler(request)
        if request.url.path.endswith("/.well-known/openid-configuration"):
            metadata = response.json()
            del metadata["end_session_endpoint"]
            return httpx.Response(200, json=metadata)
        return response


def _oidc_signed_in(make_client: Callable[..., TestClient], idp: FakeIdP) -> TestClient:
    client = make_client(
        oidc_transport=httpx.MockTransport(idp.handler),
        auth_mode="oidc",
        oidc_issuer=ISSUER,
        oidc_client_secret="client-secret",
    )
    started = client.get("/auth/login?next=/", follow_redirects=False)
    query = parse_qs(urlparse(started.headers["location"]).query)
    idp.nonce = query["nonce"][0]
    callback = client.get(
        f"/auth/callback?code=c1&state={query['state'][0]}", follow_redirects=False
    )
    assert callback.status_code == 303
    return client


@pytest.fixture
def oidc_client(make_client: Callable[..., TestClient]) -> TestClient:
    return _oidc_signed_in(make_client, FakeIdP())


def test_the_sign_out_form_goes_to_the_identity_provider(oidc_client: TestClient) -> None:
    response = _post(oidc_client, "/auth/logout", {"pk_csrf": _csrf(oidc_client)})
    assert response.status_code == 303
    location = urlparse(response.headers["location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == (
        f"{ISSUER}/protocol/openid-connect/logout"
    )
    query = parse_qs(location.query)
    assert query["post_logout_redirect_uri"] == ["http://testserver/_kit/signed-out"]
    assert query["client_id"] == ["papaia-work"]
    assert query["id_token_hint"][0].count(".") == 2
    assert_envelope(oidc_client.get("/api/v1/me"), "PK-AUTH-001", 401)


def test_the_json_sign_out_returns_to_the_start_page(oidc_client: TestClient) -> None:
    oidc_client.headers["X-CSRF-Token"] = _csrf(oidc_client)
    redirect = urlparse(oidc_client.post("/auth/logout").json()["redirect"])
    assert parse_qs(redirect.query)["post_logout_redirect_uri"] == ["http://testserver/"]


def test_the_sign_out_form_without_an_end_session_endpoint(
    make_client: Callable[..., TestClient],
) -> None:
    client = _oidc_signed_in(make_client, IdPWithoutEndSession())
    response = _post(client, "/auth/logout", {"pk_csrf": _csrf(client)})
    assert (response.status_code, response.headers["location"]) == (303, "/_kit/signed-out")
    assert_envelope(client.get("/api/v1/me"), "PK-AUTH-001", 401)
