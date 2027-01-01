"""work-bff writes every document: the kit's frame with the build's files from the Vite manifest
(or Vite's dev server), the person's panel, navigation and header actions; the 303 to the
sign-in, the states "Kein Zugang" and "Nicht gefunden", the prefixes that are never documents."""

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

from conftest import MANAGER_UI, MANIFEST, SECRET, assert_envelope, kit_catalogue, ui_service
from work_bff.config import Settings
from work_bff.frame import documents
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
from work_bff.frame.texts import frame_texts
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
    assert "/_kit/0.6.0/js/theme-sync.js" in head
    assert '<script src="/_kit/0.6.0/js/side-panel.js" defer></script>' in head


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


# --- the document in the kit's frame ---------------------------------------------------------

MAIL_KEY = "a-mail-credentials-key-that-is-long-enough"
KIT_CSS = "/_kit/0.6.0/css/papaia-kit.css"
# The pages bring the kit's side-panel.js for the conversation beside a view.
KIT_SCRIPTS = [
    "/_kit/0.6.0/js/shell.js",
    "/_kit/0.6.0/js/theme-sync.js",
    "/_kit/0.6.0/js/side-panel.js",
]
ZONES = ["brand", "switcher", "nav", "panel", "footer", "page-header"]
FOCUSABLE = ("a", "button", "summary", "input", "select", "textarea")


class _Tags(HTMLParser):
    """Every start tag in order, inline script or style, and the text of each `h1`."""

    def __init__(self) -> None:
        super().__init__()
        self.tags: list[tuple[str, dict[str, str | None]]] = []
        self.inline: list[str] = []
        self.h1: list[str] = []
        self._open: str | None = None
        self._in_h1 = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        found = dict(attrs)
        self.tags.append((tag, found))
        self._open = tag
        if "style" in found or any(name.startswith("on") for name in found):
            self.inline.append(f"attribute on {tag}")
        if tag == "style" or (tag == "script" and not found.get("src")):
            self.inline.append(tag)
        if tag == "h1":
            self._in_h1 = True
            self.h1.append("")

    def handle_data(self, data: str) -> None:
        if self._open in ("script", "style") and data.strip():
            self.inline.append(f"content of {self._open}")
        if self._in_h1:
            self.h1[-1] += data

    def handle_endtag(self, tag: str) -> None:
        self._open = None
        if tag == "h1":
            self._in_h1 = False

    def of(self, tag: str) -> list[dict[str, str | None]]:
        return [attrs for name, attrs in self.tags if name == tag]

    def zones(self) -> list[str | None]:
        return [attrs["data-pk-zone"] for _, attrs in self.tags if "data-pk-zone" in attrs]

    def with_class(self, name: str) -> list[dict[str, str | None]]:
        return [a for _, a in self.tags if name in (a.get("class") or "").split()]


def _parse(page: str) -> _Tags:
    parser = _Tags()
    parser.feed(page)
    return parser


def _head(page: str) -> _Tags:
    return _parse(page.split("</head>", 1)[0])


def _conversation(client: TestClient, title: str = "") -> str:
    cid: str = client.post("/api/v1/conversations", json={}).json()["id"]
    if title:
        client.patch(f"/api/v1/conversations/{cid}", json={"title": title})
    return cid


def _panel_rows(tags: _Tags) -> list[dict[str, str | None]]:
    rows: list[dict[str, str | None]] = []
    seen_row = False
    for name, attrs in tags.tags:
        if name == "li":
            seen_row = "pk-panel-row" in (attrs.get("class") or "")
        elif name == "a" and seen_row:
            rows.append(attrs)
            seen_row = False
    return rows


def test_the_document_is_the_kits_frame(signed_in: TestClient) -> None:
    cid = _conversation(signed_in, "Quartalszahlen")
    response = signed_in.get(f"/c/{cid}")
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    assert response.headers["cache-control"] == "no-store"
    tags = _parse(response.text)
    assert tags.inline == []
    assert {"name": "papaia-kit", "content": "0.6.0"} in tags.of("meta")
    assert tags.zones() == ZONES
    assert len(tags.of("main")) == 1
    assert tags.of("main")[0]["id"] == "pk-main"
    assert tags.h1 == ["Gespräch"]  # the conversation's title follows from the front end
    focusable = [(name, a) for name, a in tags.tags if name in FOCUSABLE]
    assert focusable[0] == ("a", {"class": "pk-skip", "href": "#pk-main"})
    assert tags.of("html") == [{"lang": "de"}]
    dash = "\N{EN DASH}"
    assert f"<title>Gespräch {dash} Arbeitsplatz {dash} papaia</title>" in response.text


def test_the_head_links_the_build_after_the_kits_files(signed_in: TestClient) -> None:
    head = _head(signed_in.get("/").text)
    styles = [a["href"] for a in head.of("link") if a["rel"] == "stylesheet"]
    assert styles == [KIT_CSS, *BUILT.styles]
    scripts = [(a.get("type"), a["src"]) for a in head.of("script")]
    assert scripts == [(None, src) for src in KIT_SCRIPTS] + [("module", BUILT.scripts[0])]
    # The kit's head has no place for preloads; the entry imports its chunks itself.
    assert [a for a in head.of("link") if a["rel"] == "modulepreload"] == []


def test_main_holds_the_mount_point_with_the_loading_state(signed_in: TestClient) -> None:
    page = signed_in.get("/analyses").text
    main = page.split('<main id="pk-main" tabindex="-1">', 1)[1].split("</main>", 1)[0]
    tags = _parse(main)
    assert tags.tags[0] == ("div", {"id": "work-root"})
    loading = tags.with_class("pk-loading")
    assert loading == [{"class": "pk-loading", "data-pk-state": "loading", "aria-busy": "true"}]
    assert "Wird geladen …" in main
    assert "/_kit/0.6.0/icons/sprite.svg#pk-icon-loader" in main


def test_every_form_carries_the_token_of_the_session(signed_in: TestClient) -> None:
    token = signed_in.get("/api/v1/me").json()["csrf_token"]
    tags = _parse(signed_in.get("/").text)
    forms = tags.of("form")
    actions = {f["action"] for f in forms}
    assert {"/_kit/sidebar", "/_kit/appearance", "/_kit/language", "/auth/logout"} <= actions
    assert all(f["method"] == "post" for f in forms)
    fields = [a for a in tags.of("input") if a.get("name") == "pk_csrf"]
    assert len(fields) == len(forms)
    assert {a["value"] for a in fields} == {token}


def test_the_panel_holds_the_persons_conversations(signed_in: TestClient) -> None:
    first = _conversation(signed_in, "Erste Frage")
    second = _conversation(signed_in)
    tags = _parse(signed_in.get(f"/c/{first}").text)
    rows = _panel_rows(tags)
    assert [row["href"] for row in rows] == [f"/c/{second}", f"/c/{first}"]
    assert [row.get("aria-current") for row in rows] == [None, "page"]
    page = signed_in.get(f"/c/{first}").text
    assert "Unbenanntes Gespräch" in page and "Erste Frage" in page
    assert f'href="/c/{first}/rename"' in page and f'href="/c/{first}/delete"' in page
    # Without a conversation in the path no row is current.
    assert all(
        row.get("aria-current") is None for row in _panel_rows(_parse(signed_in.get("/").text))
    )


def test_the_panel_leaves_out_other_people_and_analyses(
    make_client: Callable[..., TestClient],
) -> None:
    other = make_client(dev_user_sub="someone-else")
    other.get("/auth/login", follow_redirects=False)
    other.headers["X-CSRF-Token"] = other.get("/api/v1/me").json()["csrf_token"]
    foreign = _conversation(other, "Fremd")
    client = make_client()
    client.get("/auth/login", follow_redirects=False)
    client.headers["X-CSRF-Token"] = client.get("/api/v1/me").json()["csrf_token"]
    own = _conversation(client, "Eigen")
    analysis = client.post(
        "/api/v1/analyses?filename=zahlen.csv",
        content=b"a,b\n1,2\n",
        headers={"Content-Type": "text/csv"},
    )
    assert analysis.status_code == 201, analysis.text
    hrefs = [row["href"] for row in _panel_rows(_parse(client.get("/").text))]
    assert hrefs == [f"/c/{own}"]
    assert f"/c/{foreign}" not in hrefs
    # The conversation of someone else is not a page of this person.
    assert client.get(f"/c/{foreign}").status_code == 200  # the front end reports it missing


def test_a_conversation_page_has_its_header_actions(signed_in: TestClient) -> None:
    cid = _conversation(signed_in)
    tags = _parse(signed_in.get(f"/c/{cid}").text)
    primary = [a for a in tags.of("a") if a.get("data-pk-variant") == "primary"]
    assert [a["href"] for a in primary] == ["/"]
    items = [a["href"] for a in tags.with_class("pk-menu-item")]
    expected = [
        f"/c/{cid}/rename",
        f"/presets/new?conversation={cid}",
        f"/api/v1/conversations/{cid}/export",
        f"/c/{cid}/delete",
    ]
    assert items[-4:] == expected  # after the menus of the panel rows
    # The start page has neither.
    start = _parse(signed_in.get("/").text)
    assert [a for a in start.of("a") if a.get("data-pk-variant") == "primary"] == []


def _nav_rows(tags: _Tags) -> list[str | None]:
    page = tags
    inside = False
    rows: list[str | None] = []
    for name, attrs in page.tags:
        if attrs.get("data-pk-zone") is not None:
            inside = attrs["data-pk-zone"] == "nav"
        elif inside and name == "a":
            rows.append(attrs["href"])
    return rows


def test_the_navigation_follows_role_and_mail(make_client: Callable[..., TestClient]) -> None:
    plain_client = make_client()
    plain_client.get("/auth/login", follow_redirects=False)
    assert _nav_rows(_parse(plain_client.get("/").text)) == [
        "/",
        "/projects",
        "/analyses",
        "/connections",
        "/settings",
    ]
    full = make_client(dev_user_roles="work-admin", mail_credentials_key=MAIL_KEY)
    full.get("/auth/login", follow_redirects=False)
    assert _nav_rows(_parse(full.get("/").text)) == [
        "/",
        "/projects",
        "/analyses",
        "/mail",
        "/connections",
        "/settings",
        "/admin/integrations",
    ]


@pytest.mark.parametrize(
    ("path", "current"),
    [
        ("/", "/"),
        ("/analyses/7", "/analyses"),
        ("/admin/integrations/x", "/admin/integrations"),
    ],
)
def test_the_current_navigation_row(
    make_client: Callable[..., TestClient], path: str, current: str
) -> None:
    client = make_client(dev_user_roles="work-admin")
    client.get("/auth/login", follow_redirects=False)
    tags = _parse(client.get(path).text)
    marked = [a["href"] for a in tags.of("a") if a.get("aria-current") == "page"]
    assert marked == [current]


def test_a_page_without_a_row_marks_none(signed_in: TestClient) -> None:
    tags = _parse(signed_in.get("/profile").text)
    assert [a for a in tags.of("a") if a.get("aria-current") == "page"] == []


def test_every_page_of_the_route_table_is_a_document(
    make_client: Callable[..., TestClient],
) -> None:
    client = make_client(
        dev_user_roles="work-admin",
        mail_credentials_key=MAIL_KEY,
        traces_url="https://telemetry.test",
    )
    client.get("/auth/login", follow_redirects=False)
    texts = frame_texts("de")
    for page in PAGES:
        path = page.path.replace("{", "").replace("}", "")
        response = client.get(path)
        assert response.status_code == 200, path
        tags = _parse(response.text)
        assert tags.h1 == [texts[page.title_key]], path
        # The specimen page holds the kit's content and the front end's sections of it.
        mount = {"id": "work-specimen", "hidden": None} if path == "/_kit/specimen" else None
        assert (mount or {"id": "work-root"}) in tags.of("div"), path
        assert tags.zones() == ZONES, path


@pytest.mark.parametrize("path", ["/somewhere/else", "/c/1/other", "/analyses/1/2"])
def test_any_other_path_is_not_found_in_the_frame(signed_in: TestClient, path: str) -> None:
    response = signed_in.get(path)
    assert response.status_code == 404
    assert response.headers["cache-control"] == "no-store"
    tags = _parse(response.text)
    assert tags.inline == []
    assert tags.h1 == ["Nicht gefunden oder nicht erlaubt"]
    assert tags.zones() == ZONES
    assert tags.with_class("pk-state-page")
    reference = response.headers["X-Papaia-Correlation-Id"]
    assert f"<code>{reference}</code>" in response.text
    # The state needs no front end: no mount point, no module script.
    assert {"id": "work-root"} not in tags.of("div")
    assert [a for a in tags.of("script") if a.get("type") == "module"] == []


def test_pages_of_the_administration_and_mail_need_their_right(
    make_client: Callable[..., TestClient],
) -> None:
    client = make_client()
    client.get("/auth/login", follow_redirects=False)
    for path in ("/admin/integrations", "/admin/integrations/x", "/mail", "/mail/a/b/c"):
        assert client.get(path).status_code == 404, path
    admin = make_client(dev_user_roles="work-admin", mail_credentials_key=MAIL_KEY)
    admin.get("/auth/login", follow_redirects=False)
    for path in ("/admin/integrations", "/mail/a/INBOX%2FSent"):
        assert admin.get(path).status_code == 200, path


# --- old paths, the way back and the audit log -----------------------------------------------


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("/verwaltung/werkzeuge", "/admin/integrations"),
        ("/verwaltung/werkzeuge?server=a&x=1", "/admin/integrations?server=a&x=1"),
        ("/verwaltung/werkzeuge/srv-1", "/admin/integrations/srv-1"),
        ("/verwaltung/werkzeuge/a%2Fb?tab=tools", "/admin/integrations/a%2Fb?tab=tools"),
        ("/admin/connect", "/admin/integrations"),
    ],
)
def test_old_paths_answer_308_with_the_query(client: TestClient, old: str, new: str) -> None:
    for method in ("GET", "HEAD"):
        response = client.request(method, old, follow_redirects=False)
        assert response.status_code == 308, (method, old)
        assert response.headers["location"] == new
        assert response.headers["cache-control"] == "no-store"


def test_an_old_path_leads_an_administrator_to_the_page(
    make_client: Callable[..., TestClient],
) -> None:
    admin = make_client(dev_user_roles="work-admin")
    admin.get("/auth/login", follow_redirects=False)
    response = admin.get("/verwaltung/werkzeuge/srv-1")
    assert response.status_code == 200
    assert str(response.url).endswith("/admin/integrations/srv-1")
    assert _parse(response.text).h1 == ["Anbindung"]
    # Without the role the new place is not found, as the old one was.
    plain_client = make_client()
    plain_client.get("/auth/login", follow_redirects=False)
    assert plain_client.get("/verwaltung/werkzeuge").status_code == 404


def _write(tmp_path: Path, data: dict[str, Any]) -> Path:
    path = tmp_path / "services.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _crumbs(page: str) -> list[dict[str, str | None]]:
    heading = page.split('class="pk-page-heading"', 1)[1].split("<h1>", 1)[0]
    return [attrs for name, attrs in _parse(heading).tags if name in ("a", "span", "nav")]


def test_from_shows_the_way_back_in_the_breadcrumb(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    client = make_client(mcp_directory_file=str(_write(tmp_path, kit_catalogue())))
    client.get("/auth/login", follow_redirects=False)
    page = client.get("/analyses?from=flow:run:r-17").text
    assert _crumbs(page) == [
        {"class": "pk-breadcrumb", "aria-label": "Brotkrume"},
        {"href": "https://flow.example.org/runs/r-17"},
    ]
    assert ">Zurück zu Flow</a>" in page
    # Unknown or invalid values are ignored: no breadcrumb, nothing else changes.
    for value in ("flow:nothing:x", "nobody:run:x", "https://evil.example/", "flow:run:a%2Fb"):
        response = client.get(f"/analyses?from={value}")
        assert response.status_code == 200, value
        assert 'class="pk-breadcrumb"' not in response.text, value
    assert 'class="pk-breadcrumb"' not in client.get("/analyses").text


def test_from_to_a_stopped_module_shows_no_link(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    data = kit_catalogue(states={"flow.console": "stopped"})
    client = make_client(mcp_directory_file=str(_write(tmp_path, data)))
    client.get("/auth/login", follow_redirects=False)
    page = client.get("/c?from=flow:run:r-17").text
    assert "<span>Zurück zu Flow</span>" in page
    assert "https://flow.example.org/runs/r-17" not in page


def test_from_without_a_catalogue_is_ignored(signed_in: TestClient) -> None:
    page = signed_in.get("/analyses?from=flow:run:r-17").text
    assert 'class="pk-breadcrumb"' not in page


def test_the_audit_log_row_leads_to_the_manager(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    manager = ui_service("manager", "papaia-manager", [MANAGER_UI])
    path = _write(tmp_path, kit_catalogue(manager))
    admin = make_client(dev_user_roles="work-admin", mcp_directory_file=str(path))
    admin.get("/auth/login", follow_redirects=False)
    page = admin.get("/admin/integrations").text
    rows = _nav_rows(_parse(page))
    assert rows[-2:] == ["/admin/integrations", "https://manager.example.org/audit?module=work"]
    assert 'Audit-Log <span class="pk-in-module">(in Manager)</span>' in page
    # The kit's old path of the audit log answers 308 to the same place.
    moved = admin.get("/admin/audit", follow_redirects=False)
    assert moved.status_code == 308
    assert moved.headers["location"] == "https://manager.example.org/audit?module=work"
    # Without a manager in the catalogue: no row, and the old path is no page.
    other = make_client(
        dev_user_roles="work-admin", mcp_directory_file=str(_write(tmp_path, kit_catalogue()))
    )
    other.get("/auth/login", follow_redirects=False)
    assert _nav_rows(_parse(other.get("/").text))[-1] == "/admin/integrations"
    assert other.get("/admin/audit", follow_redirects=False).status_code == 404


def test_the_document_carries_language_and_appearance(signed_in: TestClient) -> None:
    patched = signed_in.patch("/api/v1/me/settings", json={"locale": "en", "theme": "dark"})
    assert patched.status_code == 200
    page = signed_in.get("/").text
    tags = _parse(page)
    assert tags.of("html") == [{"lang": "en", "data-theme": "dark"}]
    assert tags.h1 == ["Overview"]
    current = [a for a in tags.of("button") if a.get("aria-current") == "true"]
    assert [(a["name"], a["value"]) for a in current] == [("language", "en")]
    signed_in.patch("/api/v1/me/settings", json={"locale": "auto", "theme": "system"})
    page = signed_in.get("/", headers={"Accept-Language": "en-GB,en;q=0.8"}).text
    tags = _parse(page)
    assert tags.of("html") == [{"lang": "en"}]
    current = [a for a in tags.of("button") if a.get("aria-current") == "true"]
    assert [(a["name"], a["value"]) for a in current] == [("language", "browser")]


@pytest.mark.parametrize(("cookie", "shown"), [("collapsed", "collapsed"), ("x", "pinned")])
def test_the_sidebar_follows_its_cookie(signed_in: TestClient, cookie: str, shown: str) -> None:
    signed_in.cookies.set("pk_sidebar", cookie)
    tags = _parse(signed_in.get("/").text)
    assert [a.get("data-pk-sidebar") for a in tags.with_class("pk-shell")] == [shown]


def test_names_from_the_identity_provider_fit_the_frame(client: TestClient) -> None:
    state: AppState = client.app.state.work  # type: ignore[attr-defined]
    create = partial(
        state.sessions.create,
        sub="anna",
        name="Anna\x07 Beispiel " + "x" * 300,
        email="",
        roles=["work-user", "", "a" * 200, "work-user"],
        tokens=None,
    )
    client.cookies.set("work_session", client.portal.call(create))  # type: ignore[union-attr]
    response = client.get("/")
    assert response.status_code == 200
    summary = [
        a for a in _parse(response.text).of("summary") if "Anna" in (a.get("aria-label") or "")
    ]
    assert len(summary) == 1
    assert "\x07" not in response.text
    assert "x" * 200 not in response.text


def test_the_catalogue_brings_the_switcher(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    client = make_client(mcp_directory_file=str(_catalogue(tmp_path)))
    client.get("/auth/login", follow_redirects=False)
    tags = _parse(client.get("/").text)
    assert [a.get("class") for a in tags.of("details") if a.get("data-pk-zone")] == ["pk-switcher"]
    # Without a catalogue only the module's name stands there.
    plain_client = make_client()
    plain_client.get("/auth/login", follow_redirects=False)
    tags = _parse(plain_client.get("/").text)
    assert [a for a in tags.of("details") if a.get("data-pk-zone")] == []


def test_vite_serves_the_modules_in_development(make_client: Callable[..., TestClient]) -> None:
    client = make_client(web_manifest="", web_dev_url="http://testserver")
    client.get("/auth/login", follow_redirects=False)
    head = _head(client.get("/").text)
    assert head.inline == []
    assert [a["src"] for a in head.of("script")] == [
        *KIT_SCRIPTS,
        "/@vite/client",
        "/src/dev-preamble.ts",
        "/src/main.tsx",
    ]
    assert [a["href"] for a in head.of("link") if a["rel"] == "stylesheet"] == [KIT_CSS]


@pytest.mark.parametrize(
    ("path", "status"),
    [
        ("/healthz", 200),
        ("/metrics", 200),
        ("/me", 303),
        ("/_kit/signed-out", 200),
        ("/_kit/0.6.0/css/papaia-kit.css", 200),
        ("/oauth/client-metadata.json", 200),
        ("/api/v1/me", 200),
    ],
)
def test_the_other_routes_still_answer(signed_in: TestClient, path: str, status: int) -> None:
    response = signed_in.get(path, follow_redirects=False)
    assert response.status_code == status
    assert 'id="work-root"' not in response.text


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
        "/metrics/nothing",
    ],
)
def test_reserved_prefixes_are_never_documents(client: TestClient, path: str) -> None:
    assert is_reserved(path)
    assert_envelope(client.get(path, follow_redirects=False), "PK-ACCESS-001", 404)
    # Other methods keep the framework's answer instead of "method not allowed".
    assert client.post(path, follow_redirects=False).status_code != 405


@pytest.mark.parametrize("path", ["/apis", "/authors", "/_kitchen", "/assetsx/a", "/metricsx"])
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


NO_ACCESS_ZONES = ["brand", "switcher", "nav", "footer", "page-header"]


def _main(page: str) -> str:
    return page.split('<main id="pk-main" tabindex="-1">', 1)[1].split("</main>", 1)[0]


@pytest.mark.parametrize(
    ("accept", "lang", "module"), [(None, "de", "Arbeitsplatz"), ("en", "en", "Workplace")]
)
def test_without_the_role_the_document_is_no_access_in_the_frame(
    client: TestClient, accept: str | None, lang: str, module: str
) -> None:
    token = _without_role(client)
    before = _sessions(client)
    headers = {"Accept-Language": accept} if accept else {}
    response = client.get("/c/12", headers=headers)
    assert response.status_code == 403
    assert response.headers["cache-control"] == "no-store"
    title, text, todo = no_access_texts(lang, module=module, contact=None)
    tags = _parse(response.text)
    assert tags.inline == []
    assert tags.of("html") == [{"lang": lang}]
    assert {"name": "papaia-kit", "content": "0.6.0"} in tags.of("meta")
    # The kit's frame without the panel; the page's title is the state's.
    assert tags.zones() == NO_ACCESS_ZONES
    assert tags.h1 == [title]
    dash = "\N{EN DASH}"
    assert f"<title>{title} {dash} {module} {dash} papaia</title>" in response.text
    # Content: the kit's state pattern with the reference of the request.
    main = _main(response.text)
    assert main.startswith('<div class="pk-state-page">')
    for part in (f"<p>{text}</p>", f"<p>{todo}</p>", response.headers["X-Papaia-Correlation-Id"]):
        assert part in main
    # The account menu with signing out; every form carries the session's token.
    assert {"method": "post", "action": "/auth/logout"} in tags.of("form")
    fields = [a for a in tags.of("input") if a.get("name") == "pk_csrf"]
    assert len(fields) == len(tags.of("form"))
    assert {a["value"] for a in fields} == {token}
    assert "Carla" in response.text
    # No row of the workplace's navigation but the kit's first one, no front end.
    nav = response.text.split('data-pk-zone="nav"', 1)[1].split("</nav>", 1)[0]
    assert [a["href"] for a in _parse(nav).of("a")] == ["/"]
    assert "/assets/" not in response.text
    assert all(a.get("id") != "work-root" for a in tags.of("div"))
    assert _sessions(client) == before


def test_no_access_carries_the_persons_name_and_roles(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _without_role(client)
    seen: list[dict[str, Any]] = []
    render = documents.render

    def spy(data: dict[str, Any], content: Any = "") -> str:
        seen.append(dict(data))
        return render(data, content)

    monkeypatch.setattr(documents, "render", spy)
    assert client.get("/").status_code == 403
    (data,) = seen
    assert data["person"] == {"display_name": "Carla", "roles": ["other"]}
    assert data["nav"] == {"current": "/", "groups": []}
    assert "panel" not in data
    assert data["assets"] == {"theme_sync": True}


@pytest.mark.parametrize("path", ["/", "/c/12/delete", "/_kit/specimen", "/somewhere/else"])
def test_without_the_role_every_document_is_no_access(client: TestClient, path: str) -> None:
    _without_role(client)
    response = client.get(path)
    assert response.status_code == 403, path
    assert _parse(response.text).h1 == ["Kein Zugang"], path


def test_no_access_names_the_contact_of_the_catalogue(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    client = make_client(mcp_directory_file=str(_catalogue(tmp_path)))
    _without_role(client)
    _, _, todo = no_access_texts("de", module="Arbeitsplatz", contact="IT-Service")
    assert f"<p>{todo}</p>" in _main(client.get("/").text)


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


# --- the route table for the front end -------------------------------------------------------


def test_the_front_end_gets_the_route_table_of_the_frame(
    make_client: Callable[..., TestClient],
) -> None:
    client = make_client()
    client.get("/auth/login", follow_redirects=False)
    body = client.get("/api/v1/frame").json()
    assert body["lang"] == "de"
    assert body["sprite"] == "/_kit/0.6.0/icons/sprite.svg"
    assert body["more_label"] == "Weitere Aktionen"
    assert body["not_found"]["title"] == "Nicht gefunden oder nicht erlaubt"
    assert body["untitled"] == "Unbenanntes Gespräch"
    paths = [page["path"] for page in body["pages"]]
    # Pages of the administration and of mail are not offered without their right.
    assert paths == [p.path for p in PAGES if not p.admin and not p.mail]
    conversation = next(page for page in body["pages"] if page["path"] == "/c/{id}")
    assert conversation == {
        "path": "/c/{id}",
        "title": "Gespräch",
        "nav": None,
        "panel_param": "id",
        "primary_action": {
            "label": "Neues Gespräch",
            "href": "/",
            "post": False,
            "destructive": False,
        },
        "more_actions": [
            {"label": "Umbenennen", "href": "/c/{id}/rename", "post": False, "destructive": False},
            {
                "label": "Als Vorlage speichern",
                "href": "/presets/new?conversation={id}",
                "post": False,
                "destructive": False,
            },
            {
                "label": "Als Text exportieren",
                "href": "/api/v1/conversations/{id}/export",
                "post": False,
                "destructive": False,
            },
            {"label": "Löschen", "href": "/c/{id}/delete", "post": False, "destructive": True},
        ],
        "dialog": False,
    }


def test_the_route_table_has_every_page_and_the_language_of_the_page(
    make_client: Callable[..., TestClient],
) -> None:
    client = make_client(
        dev_user_roles="work-admin",
        mail_credentials_key=MAIL_KEY,
        traces_url="https://telemetry.test",
    )
    client.get("/auth/login", follow_redirects=False)
    body = client.get("/api/v1/frame", headers={"Accept-Language": "en"}).json()
    assert body["lang"] == "en"
    texts = frame_texts("en")
    assert [(p["path"], p["title"]) for p in body["pages"]] == [
        (p.path, texts[p.title_key]) for p in PAGES
    ]
    assert body["not_found"]["title"] == "Not found or not permitted"


def test_the_route_table_carries_the_user_interfaces_of_the_catalogue(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    client = make_client(mcp_directory_file=str(_write(tmp_path, kit_catalogue())))
    client.get("/auth/login", follow_redirects=False)
    catalog = client.get("/api/v1/frame").json()["catalog"]
    services = {service["id"]: service for service in catalog["services"]}
    # Only entries with a user interface, with id, state and their `ui[]` as read.
    assert set(services) == {"flow.console", "studio", "data", "assistant", "me", "knowledge-map"}
    assert services["data"]["state"] == "stopped"
    assert set(services["flow.console"]) == {"id", "state", "ui"}
    assert services["flow.console"]["ui"][0]["targets"]["run"]["pattern"] == "/runs/{run_id}"
    plain_client = make_client()
    plain_client.get("/auth/login", follow_redirects=False)
    assert plain_client.get("/api/v1/frame").json()["catalog"] is None


def test_the_route_table_needs_a_session(client: TestClient) -> None:
    assert_envelope(client.get("/api/v1/frame"), "PK-AUTH-001", 401)
