"""work-bff writes every document: the tags from the Vite manifest, the 303 to the sign-in, the
state "Kein Zugang", the prefixes that are never documents, and the tags of Vite's dev server."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from functools import partial
from html.parser import HTMLParser
from importlib.resources import files
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

import pytest
from fastapi.testclient import TestClient
from papaia_kit.ui.messages import no_access_texts
from papaia_kit.ui.shell import parse_shell_input, render_shell
from pydantic import ValidationError
from starlette.requests import Request

from conftest import MANIFEST, SECRET, assert_envelope
from work_bff.config import Settings
from work_bff.frame.assets import (
    DEV_ASSETS,
    MAX_MANIFEST_BYTES,
    ManifestError,
    WebAssets,
    load_web_assets,
    parse_manifest,
)
from work_bff.frame.documents import MAX_NEXT, is_reserved, login_location
from work_bff.frame.pages import PAGES
from work_bff.state import AppState

KIT_EXAMPLE = "_data/contract/examples/platform-services.example.json"
SHELL_INPUT = "_data/contract/shell/inputs/rs-anna-de-light.json"
BUILT = WebAssets(
    styles=("/assets/vendor-Jk2.css", "/assets/main-Def456.css"),
    preloads=("/assets/vendor-XyZ789.js",),
    scripts=("/assets/main-AbC123.js",),
)


def _manifest(**chunks: Any) -> bytes:
    return json.dumps(chunks).encode()


def _entry(**fields: Any) -> dict[str, Any]:
    return {"file": "assets/main-1.js", "src": "src/main.tsx", "isEntry": True, **fields}


# --- the manifest ----------------------------------------------------------------------------


def test_the_entry_brings_its_stylesheets_preloads_and_script() -> None:
    assert parse_manifest(json.dumps(MANIFEST).encode()) == BUILT


def test_imports_come_depth_first_and_once() -> None:
    data = _manifest(
        **{
            "src/main.tsx": _entry(imports=["_a.js", "_b.js"], css=["assets/main.css"]),
            "_a.js": {"file": "assets/a.js", "imports": ["_c.js"], "css": ["assets/a.css"]},
            "_b.js": {"file": "assets/b.js", "imports": ["_c.js", "src/main.tsx"]},
            "_c.js": {"file": "assets/c.js", "css": ["assets/c.css", "assets/a.css"]},
        }
    )
    assets = parse_manifest(data)
    assert assets.preloads == ("/assets/c.js", "/assets/a.js", "/assets/b.js")
    assert assets.styles == ("/assets/c.css", "/assets/a.css", "/assets/main.css")
    assert assets.scripts == ("/assets/main-1.js",)


def test_the_build_of_today_has_no_imports() -> None:
    data = _manifest(**{"src/main.tsx": _entry(css=["assets/main-B-mw9XXm.css"], assets=[])})
    assets = parse_manifest(data)
    assert (assets.styles, assets.preloads) == (("/assets/main-B-mw9XXm.css",), ())


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"not json",
        b"\xff\xfe",
        b"[]",
        _manifest(other={"file": "assets/x.js", "isEntry": True}),  # no src/main.tsx
        _manifest(**{"src/main.tsx": "assets/main.js"}),
        _manifest(**{"src/main.tsx": _entry(isEntry=False)}),
        _manifest(**{"src/main.tsx": _entry(imports=["_gone.js"])}),
        _manifest(**{"src/main.tsx": _entry(imports="_a.js")}),
        _manifest(**{"src/main.tsx": _entry(css=[1])}),
        _manifest(**{"src/main.tsx": _entry(css=[f"assets/{n}.css" for n in range(5)])}),
        b" " * (MAX_MANIFEST_BYTES + 1),
    ],
)
def test_a_broken_manifest_is_refused(data: bytes) -> None:
    with pytest.raises(ManifestError):
        parse_manifest(data)


@pytest.mark.parametrize(
    "name",
    [
        "../main.js",
        "/assets/main.js",
        "assets/main js.js",
        "assets/sub/main.js",
        "https://cdn.example.org/main.js",
        "//cdn.example.org/assets/main.js",
        "assets/..",
        "assets/.main.js",
        'assets/main.js"><script>alert(1)</script>',
        "assets/main.js\n",
        "",
        None,
        42,
    ],
)
def test_names_outside_assets_are_refused(name: object) -> None:
    with pytest.raises(ManifestError):
        parse_manifest(_manifest(**{"src/main.tsx": _entry(file=name)}))
    with pytest.raises(ManifestError):
        parse_manifest(_manifest(**{"src/main.tsx": _entry(css=[name])}))
    chunk = {"file": name}
    with pytest.raises(ManifestError):
        parse_manifest(_manifest(**{"src/main.tsx": _entry(imports=["_a.js"]), "_a.js": chunk}))


def test_a_script_is_js_and_a_stylesheet_css() -> None:
    with pytest.raises(ManifestError):
        parse_manifest(_manifest(**{"src/main.tsx": _entry(file="assets/main.css")}))
    with pytest.raises(ManifestError):
        parse_manifest(_manifest(**{"src/main.tsx": _entry(css=["assets/main.js"])}))


def test_start_up_needs_the_manifest_unless_vite_serves(settings: Settings) -> None:
    with pytest.raises(ManifestError, match="WORK_WEB_MANIFEST is required"):
        load_web_assets(settings.model_copy(update={"web_manifest": ""}))
    with pytest.raises(ManifestError, match=r"missing\.json"):
        load_web_assets(settings.model_copy(update={"web_manifest": "/nonexistent/missing.json"}))
    dev = settings.model_copy(update={"web_manifest": "", "web_dev_url": "http://testserver"})
    assert load_web_assets(dev) == DEV_ASSETS
    assert load_web_assets(settings) == BUILT


def test_the_app_does_not_start_without_the_manifest(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    with pytest.raises(ManifestError):
        make_client(web_manifest="")
    broken = tmp_path / "broken.json"
    broken.write_text("{}", encoding="utf-8")
    with pytest.raises(ManifestError, match="no chunk"):
        make_client(web_manifest=str(broken))


@pytest.mark.parametrize(
    ("public_url", "dev_url", "valid"),
    [
        ("http://localhost:5173", "http://localhost:5173", True),
        ("http://localhost:5173", "http://LOCALHOST:5173/", True),
        ("http://localhost:8411", "http://localhost:5181", False),  # people open Vite's address
        ("http://localhost:5173", "https://localhost:5173", False),
        ("http://localhost:5173", "http://localhost:5173/src", False),
        ("ftp://localhost", "ftp://localhost", False),
        ("http://localhost:5173", "localhost:5173", False),
    ],
)
def test_the_dev_url_is_the_public_origin(public_url: str, dev_url: str, valid: bool) -> None:
    def build() -> Settings:
        return Settings(
            _env_file=None,  # type: ignore[call-arg]
            secret_key=SECRET,
            auth_mode="dev",
            public_url=public_url,
            web_dev_url=dev_url,
        )

    if valid:
        assert build().web_dev_url == dev_url.rstrip("/")
    else:
        with pytest.raises(ValidationError, match="WORK_WEB_DEV_URL"):
            build()


@pytest.mark.parametrize("assets", [BUILT, DEV_ASSETS])
def test_the_tags_fit_the_head_of_the_kits_frame(assets: WebAssets) -> None:
    # The kit's shell takes the same paths in `assets` (its head slot) once the frame renders.
    doc = json.loads((files("papaia_kit") / SHELL_INPUT).read_text(encoding="utf-8"))
    doc["assets"] = assets.shell_assets(theme_sync=True)
    page = render_shell(parse_shell_input(doc))
    head = page.split("</head>", 1)[0]
    for path in assets.scripts:
        assert f'<script type="module" src="{path}"></script>' in head
    for path in assets.styles:
        assert f'<link rel="stylesheet" href="{path}">' in head
    assert "/_kit/0.2.0/js/theme-sync.js" in head


# --- without a session -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/c/12",
        "/c/12?x=1&y=%2F",
        "/mail/acc/INBOX%2FSent",
        "/analyses/7",
        "/verbindung?result=ok",
        "/_kit/specimen",
        "/help",
        "/somewhere/else",
    ],
)
def test_without_a_session_a_document_leads_to_the_sign_in(client: TestClient, path: str) -> None:
    response = client.get(path, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == f"/auth/login?next={quote(path, safe='')}"
    assert response.headers["cache-control"] == "no-store"
    location = urlsplit(response.headers["location"])
    assert parse_qs(location.query)["next"] == [path]


def test_the_sign_in_returns_to_the_document(client: TestClient) -> None:
    start = client.get("/c/12?x=1", follow_redirects=False)
    signed_in = client.get(start.headers["location"], follow_redirects=False)
    assert signed_in.status_code == 303
    assert signed_in.headers["location"] == "/c/12?x=1"
    assert client.get("/c/12?x=1").status_code == 200


@pytest.mark.parametrize(
    "next_value",
    ["//evil.example/x", "https://evil.example/x", "/\\evil.example", "\\\\evil.example", "x"],
)
def test_the_sign_in_takes_only_own_paths_as_next(client: TestClient, next_value: str) -> None:
    response = client.get("/auth/login", params={"next": next_value}, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/"


def _location(raw_path: bytes, query: bytes = b"") -> str:
    scope = {
        "type": "http",
        "method": "GET",
        "path": raw_path.decode("latin-1"),
        "raw_path": raw_path,
        "query_string": query,
        "headers": [],
    }
    return login_location(Request(scope))


@pytest.mark.parametrize(
    ("raw_path", "query", "expected"),
    [
        (b"/c/1", b"", "/c/1"),
        (b"/c/1", b"a=%2F&b", "/c/1?a=%2F&b"),
        (b"/%2F%2Fevil.example", b"", "/%2F%2Fevil.example"),  # stays encoded: a local path
        (b"//evil.example/x", b"", "/"),
        (b"/\\evil.example", b"", "/"),
        (b"/c/\xc3\xa4", b"", "/"),
        (b"/c/1", b"q=\x00", "/"),
        (b"/" + b"a" * MAX_NEXT, b"", "/"),
    ],
)
def test_next_is_a_short_printable_local_path(raw_path: bytes, query: bytes, expected: str) -> None:
    assert _location(raw_path, query) == f"/auth/login?next={quote(expected, safe='')}"


def test_an_ended_session_leads_to_the_sign_in(client: TestClient) -> None:
    client.cookies.set("work_session", "not-a-session")
    response = client.get("/c/1", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"].startswith("/auth/login?next=")


def test_head_answers_like_get(client: TestClient) -> None:
    assert client.head("/c/1", follow_redirects=False).status_code == 303
    client.get("/auth/login", follow_redirects=False)
    response = client.head("/c/1")
    assert response.status_code == 200
    assert response.content == b""


# --- the document ----------------------------------------------------------------------------


class _Tags(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: list[tuple[str, dict[str, str | None]]] = []
        self.inline: list[str] = []
        self._open: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        found = dict(attrs)
        self.tags.append((tag, found))
        self._open = tag
        if "style" in found or any(name.startswith("on") for name in found):
            self.inline.append(f"attribute on {tag}")
        if tag == "style" or (tag == "script" and not found.get("src")):
            self.inline.append(tag)

    def handle_data(self, data: str) -> None:
        if self._open in ("script", "style") and data.strip():
            self.inline.append(f"content of {self._open}")

    def handle_endtag(self, tag: str) -> None:
        self._open = None

    def of(self, tag: str) -> list[dict[str, str | None]]:
        return [attrs for name, attrs in self.tags if name == tag]


def _parse(page: str) -> _Tags:
    parser = _Tags()
    parser.feed(page)
    return parser


def test_the_document_links_the_build(signed_in: TestClient) -> None:
    response = signed_in.get("/c/12")
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    assert response.headers["cache-control"] == "no-store"
    tags = _parse(response.text)
    assert tags.inline == []
    assert [a["href"] for a in tags.of("link") if a["rel"] == "stylesheet"] == list(BUILT.styles)
    assert [a["href"] for a in tags.of("link") if a["rel"] == "modulepreload"] == list(
        BUILT.preloads
    )
    scripts = [(a.get("type"), a["src"]) for a in tags.of("script")]
    assert scripts == [(None, "/theme-init.js"), ("module", "/assets/main-AbC123.js")]
    assert {"id": "root"} in tags.of("div")
    assert tags.of("html") == [{"lang": "de"}]


def test_every_page_of_the_route_table_is_a_document(signed_in: TestClient) -> None:
    for page in PAGES:
        path = page.path.replace("{", "").replace("}", "")
        response = signed_in.get(path)
        assert response.status_code == 200, path
        assert '<div id="root"></div>' in response.text


def test_the_document_carries_language_and_appearance(signed_in: TestClient) -> None:
    patched = signed_in.patch("/api/v1/me/settings", json={"locale": "en", "theme": "dark"})
    assert patched.status_code == 200
    assert _parse(signed_in.get("/").text).of("html") == [{"lang": "en", "data-theme": "dark"}]
    signed_in.patch("/api/v1/me/settings", json={"locale": "auto", "theme": "system"})
    page = signed_in.get("/", headers={"Accept-Language": "en-GB,en;q=0.8"}).text
    assert _parse(page).of("html") == [{"lang": "en"}]


def test_vite_serves_the_modules_in_development(make_client: Callable[..., TestClient]) -> None:
    client = make_client(web_manifest="", web_dev_url="http://testserver")
    client.get("/auth/login", follow_redirects=False)
    tags = _parse(client.get("/").text)
    assert tags.inline == []
    assert [a["src"] for a in tags.of("script")] == [
        "/theme-init.js",
        "/@vite/client",
        "/src/dev-preamble.ts",
        "/src/main.tsx",
    ]
    assert [a for a in tags.of("link") if a["rel"] in ("stylesheet", "modulepreload")] == []


@pytest.mark.parametrize(
    ("path", "status"),
    [
        ("/healthz", 200),
        ("/me", 303),
        ("/_kit/signed-out", 200),
        ("/_kit/0.2.0/css/papaia-kit.css", 200),
        ("/oauth/client-metadata.json", 200),
        ("/api/v1/me", 200),
    ],
)
def test_the_other_routes_still_answer(signed_in: TestClient, path: str, status: int) -> None:
    response = signed_in.get(path, follow_redirects=False)
    assert response.status_code == status
    assert '<div id="root">' not in response.text


@pytest.mark.parametrize(
    "path",
    [
        "/api",
        "/api/v1/nothing",
        "/auth",
        "/auth/nothing",
        "/oauth/nothing",
        "/_kit",
        "/_kit/nothing",
        "/assets/main-AbC123.js",
    ],
)
def test_reserved_prefixes_are_never_documents(client: TestClient, path: str) -> None:
    assert is_reserved(path)
    assert_envelope(client.get(path, follow_redirects=False), "PK-ACCESS-001", 404)
    # Other methods keep the framework's answer instead of "method not allowed".
    assert client.post(path, follow_redirects=False).status_code != 405


@pytest.mark.parametrize("path", ["/apis", "/authors", "/_kitchen", "/assetsx/a"])
def test_similar_names_are_documents(client: TestClient, path: str) -> None:
    assert not is_reserved(path)
    assert client.get(path, follow_redirects=False).status_code == 303


# --- Kein Zugang -----------------------------------------------------------------------------


def _sessions(client: TestClient) -> int:
    url = client.app.state.work.settings.database_url  # type: ignore[attr-defined]
    with sqlite3.connect(url.split("///", 1)[1]) as conn:
        (count,) = conn.execute("SELECT count(*) FROM web_sessions").fetchone()
    return int(count)


def _without_role(client: TestClient) -> str:
    """A session whose person lost the workplace's role; returns its CSRF token."""
    state: AppState = client.app.state.work  # type: ignore[attr-defined]
    create = partial(
        state.sessions.create, sub="carla", name="Carla", email="", roles=["other"], tokens=None
    )
    cookie = client.portal.call(create)  # type: ignore[union-attr]
    client.cookies.set("work_session", cookie)
    principal = client.portal.call(state.sessions.resolve, cookie)  # type: ignore[union-attr]
    assert principal is not None
    token: str = principal.csrf_token
    return token


def _catalogue(tmp_path: Path) -> Path:
    data = json.loads((files("papaia_kit") / KIT_EXAMPLE).read_text(encoding="utf-8"))
    path = tmp_path / "services.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("accept", "lang", "module"), [(None, "de", "Arbeitsplatz"), ("en", "en", "Workplace")]
)
def test_without_the_role_the_document_is_no_access(
    client: TestClient, accept: str | None, lang: str, module: str
) -> None:
    token = _without_role(client)
    before = _sessions(client)
    headers = {"Accept-Language": accept} if accept else {}
    response = client.get("/c/12", headers=headers)
    assert response.status_code == 403
    assert response.headers["cache-control"] == "no-store"
    title, text, todo = no_access_texts(lang, module=module, contact=None)
    for part in (f"<h1>{title}</h1>", f"<p>{text}</p>", f"<p>{todo}</p>"):
        assert part in response.text
    tags = _parse(response.text)
    assert tags.inline == []
    assert tags.of("html") == [{"lang": lang}]
    assert tags.of("form") == [{"method": "post", "action": "/auth/logout"}]
    assert {"type": "hidden", "name": "pk_csrf", "value": token} in tags.of("input")
    assert "/assets/" not in response.text
    assert _sessions(client) == before


def test_no_access_names_the_contact_of_the_catalogue(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    client = make_client(mcp_directory_file=str(_catalogue(tmp_path)))
    _without_role(client)
    _, _, todo = no_access_texts("de", module="Arbeitsplatz", contact="IT-Service")
    assert f"<p>{todo}</p>" in client.get("/").text


def test_a_person_without_the_role_can_sign_out(client: TestClient) -> None:
    token = _without_role(client)
    response = client.post("/auth/logout", data={"pk_csrf": token}, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/_kit/signed-out"
    assert client.get("/c/12", follow_redirects=False).status_code == 303


def test_documents_create_no_session(client: TestClient) -> None:
    # The sign-in refuses a person without the role (test_oidc.py:
    # test_without_role_no_session); documents never create a session of their own.
    before = _sessions(client)
    for path in ("/", "/c/1", "/_kit/specimen"):
        assert client.get(path, follow_redirects=False).status_code == 303
    assert _sessions(client) == before


def test_a_document_is_html_whatever_the_client_accepts(signed_in: TestClient) -> None:
    response = signed_in.get("/c/12", headers={"Accept": "application/json"})
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/html; charset=utf-8"
