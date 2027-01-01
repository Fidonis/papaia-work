"""The specimen page `/_kit/specimen` (papaia-kit contract/specimen.md) and the test server the
browser checks open it on (scripts/serve-specimen.py), with the headers nginx adds in production.

work-bff writes the kit's reference content with exactly the kit's panel; the front end renders
some of its sections with its own components (tests/work-web/frame/SpecimenParts.test.tsx, on
`tests/fixtures/specimen-body.de.html`)."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from papaia_kit.ui import specimen
from papaia_kit.ui.specimen import (
    check_specimen_markup,
    load_specimen,
    specimen_body,
    specimen_panel,
)

from conftest import MANIFEST
from test_documents import FOCUSABLE, KIT_CSS, ZONES, _head, _panel_rows, _parse
from test_images import ISSUER, _map_value, _maps, _render
from work_bff.frame import documents

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures"
PATH = "/_kit/specimen"


def test_signed_out_it_leads_to_the_sign_in(client: TestClient) -> None:
    response = client.get(PATH, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/auth/login?next=%2F_kit%2Fspecimen"


@pytest.mark.parametrize("lang", ["de", "en"])
def test_the_page_passes_the_kits_markup_check(signed_in: TestClient, lang: str) -> None:
    response = signed_in.get(PATH, headers={"Accept-Language": lang})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert check_specimen_markup(response.text, load_specimen()) == []
    assert str(specimen_body(lang)) in response.text


@pytest.mark.parametrize("lang", ["de", "en"])
def test_the_page_is_the_frame_of_the_workplace(signed_in: TestClient, lang: str) -> None:
    response = signed_in.get(PATH, headers={"Accept-Language": lang})
    tags = _parse(response.text)
    title = specimen.TEXTS[lang]["title"]
    module = {"de": "Arbeitsplatz", "en": "Workplace"}[lang]
    assert tags.inline == []
    assert tags.zones() == ZONES
    assert tags.h1 == [title]
    assert len(tags.of("main")) == 1
    dash = "\N{EN DASH}"
    assert f"<title>{title} {dash} {module} {dash} papaia</title>" in response.text
    assert {"name": "papaia-kit", "content": "0.6.0"} in tags.of("meta")
    focusable = [(name, a) for name, a in tags.tags if name in FOCUSABLE]
    assert focusable[0] == ("a", {"class": "pk-skip", "href": "#pk-main"})
    # No header action, so at most one primary action is the kit's own.
    assert [a for a in tags.of("a") if a.get("data-pk-variant") == "primary"] == []
    # The workplace's navigation; the page itself has no row.
    nav = response.text.split('data-pk-zone="nav"', 1)[1].split("</nav>", 1)[0]
    assert 'href="/analyses"' in nav
    assert 'aria-current="page"' not in nav


def test_the_front_end_renders_some_sections(signed_in: TestClient) -> None:
    response = signed_in.get(PATH)
    tags = _parse(response.text)
    assert {"id": "work-specimen", "hidden": None} in tags.of("div")
    assert all(a.get("id") != "work-root" for a in tags.of("div"))
    head = _head(response.text)
    assert next(a["href"] for a in head.of("link") if a["rel"] == "stylesheet") == KIT_CSS
    assert ("module", "/assets/main-AbC123.js") in [
        (a.get("type"), a["src"]) for a in head.of("script")
    ]


@pytest.mark.parametrize("lang", ["de", "en"])
def test_the_panel_is_exactly_the_kits(
    signed_in: TestClient, monkeypatch: pytest.MonkeyPatch, lang: str
) -> None:
    signed_in.post("/api/v1/conversations", json={"title": "Eigenes Gespräch"})
    seen: list[dict[str, Any]] = []
    render = documents.render

    def spy(data: dict[str, Any], content: Any = "") -> str:
        seen.append(dict(data))
        return render(data, content)

    monkeypatch.setattr(documents, "render", spy)
    page = signed_in.get(PATH, headers={"Accept-Language": lang}).text
    assert [data["panel"] for data in seen] == [specimen_panel(lang)]
    rows = _panel_rows(_parse(page))
    assert [row["href"] for row in rows] == [f"{PATH}?row={n}" for n in (1, 2, 3, 4)]
    assert [row.get("aria-current") for row in rows] == ["page", None, None, None]
    assert "Eigenes Gespräch" not in page


def test_the_specimen_body_is_the_shared_fixture() -> None:
    expected = (FIXTURES / "specimen-body.de.html").read_text(encoding="utf-8")
    assert str(specimen_body("de")) + "\n" == expected


# --- the test server for the browser checks ---------------------------------------------------


def _server() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "serve_specimen", ROOT / "scripts" / "serve-specimen.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _test_server(tmp_path: Path) -> tuple[Any, Path, Path]:
    """The test server's app on a fake build, its storage state and its page list."""
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(MANIFEST), encoding="utf-8")
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "main-AbC123.js").write_text("export {};\n", encoding="utf-8")
    storage = tmp_path / "state" / "storage-state.json"
    pages = tmp_path / "state" / "pages.txt"
    data = tmp_path / "data"
    data.mkdir()
    app = _server().build_app(
        data,
        8411,
        storage,
        pages=pages,
        admin_storage=tmp_path / "state" / "admin-storage-state.json",
        admin_pages=tmp_path / "state" / "admin-pages.txt",
        manifest=manifest,
        assets=assets,
    )
    return app, storage, pages


def _nginx_policy(issuer: str) -> str:
    """The Content-Security-Policy nginx in work-web sends with WORK_OIDC_ISSUER=`issuer` for an
    answer of work-bff without a policy of its own (tests/work-bff/test_images.py)."""
    conf = _render(issuer)
    source, entries = _maps(conf)["$work_idp_origin"]
    pattern = entries[0][0].removeprefix("~").replace("(?<origin>", "(?P<origin>")
    found = re.search(pattern, source)
    origin = found.group("origin") if found else ""
    return _map_value(conf, "$work_csp", "").replace("$work_idp_origin", origin)


def test_the_test_server_serves_the_specimen_to_its_person(tmp_path: Path) -> None:
    app, storage, pages = _test_server(tmp_path)
    with TestClient(app) as client:
        state = json.loads(storage.read_text(encoding="utf-8"))
        (cookie,) = state["cookies"]
        assert (cookie["domain"], cookie["path"], cookie["httpOnly"]) == ("127.0.0.1", "/", True)
        assert client.get(PATH, follow_redirects=False).status_code == 303
        client.cookies.set(cookie["name"], cookie["value"])
        page = client.get(PATH)
        assert page.status_code == 200
        assert check_specimen_markup(page.text, load_specimen()) == []
        # The kit's reference catalogue and test branding, the reference person.
        assert "Musterfirma" in page.text and "Anna Beispiel" in page.text
        start = client.get("/").text
        hrefs = [row["href"] for row in _panel_rows(_parse(start))]
        assert len(hrefs) == 4
        assert "Vorlage Kundenanschreiben" in start
        assert client.get("/assets/main-AbC123.js").status_code == 200
        assert client.get("/_kit/0.6.0/css/papaia-kit.css").status_code == 200
        # The pages for pk-audit, placeholders filled with the seeded conversation and analysis.
        paths = pages.read_text(encoding="utf-8").splitlines()
        conversation = paths[2].removeprefix("/c/")
        project = paths[7].removeprefix("/projects/")
        analysis = paths[9].removeprefix("/analyses/")
        own = paths[15].removeprefix("/presets/").removesuffix("/edit")
        preset = paths[16].removeprefix("/presets/")
        assert paths == [
            "/",
            "/c",
            f"/c/{conversation}",
            f"/c/{conversation}/rename",
            f"/c/{conversation}/delete",
            "/projects",
            "/projects/new",
            f"/projects/{project}",
            "/analyses",
            f"/analyses/{analysis}",
            f"/analyses/{analysis}/rename",
            f"/analyses/{analysis}/delete",
            "/connections",
            "/presets",
            "/presets/new",
            f"/presets/{own}/edit",
            f"/presets/{preset}",
            "/help",
            "/verbindung",
            "/_kit/specimen",
        ]
        assert all(client.get(path).status_code == 200 for path in paths)
        # The reference catalogue names papaia Me, which takes over these two pages.
        for path in ("/settings", "/profile"):
            assert client.get(path, follow_redirects=False).status_code == 308
        turns = client.get(f"/api/v1/conversations/{conversation}").json()
        # The browser checks see every notice of debug, and the number of a conversation.
        notices = client.get("/api/v1/debug").json()
        assert notices["central"] is not None and notices["own"] is not None
        assert notices["central"]["can_exclude"] is True
        here = client.get(f"/api/v1/conversations/{conversation}/debug").json()
        assert (here["active"], here["number"]) == (True, "40718236")
        assert turns["title"] == "Angebot Musterfirma"
        assert [m["role"] for m in turns["messages"]] == ["user", "assistant"]
        # The browser checks see the thumbs of the answer.
        assert [m["rateable"] for m in turns["messages"]] == [False, True]
        table = client.get(f"/api/v1/analyses/{analysis}").json()
        assert table["title"] == "Umsatz nach Region"
        assert table["row_count"] == 6
        assert client.get(f"/api/v1/presets/{preset}").json()["offered"] is True
        assert client.get(f"/api/v1/own-presets/{own}").json()["title"] == "Mein Wochenbericht"
        shown_project = client.get(f"/api/v1/projects/{project}").json()
        assert (len(shown_project["files"]), len(shown_project["chats"])) == (1, 1)


def test_the_pages_of_the_administration_get_a_session_with_the_role(tmp_path: Path) -> None:
    app, _, pages = _test_server(tmp_path)
    with TestClient(app) as client:
        paths = (pages.parent / "admin-pages.txt").read_text(encoding="utf-8").splitlines()
        assert paths == [
            "/admin/presets",
            "/admin/presets/paperless.invoice-check",
            "/admin/telemetry",
        ]
        stored = (pages.parent / "admin-storage-state.json").read_text(encoding="utf-8")
        (cookie,) = json.loads(stored)["cookies"]
        client.cookies.set(cookie["name"], cookie["value"])
        assert client.get("/api/v1/me").json()["admin"] is True
        assert all(client.get(path).status_code == 200 for path in paths)
        # The audited page shows a new version waiting beside the enabled one.
        shown = client.get("/api/v1/admin/presets/paperless.invoice-check").json()
        assert (shown["state"], shown["version"], shown["source_version"]) == ("enabled", "1", "2")
        assert shown["update_available"] is True and shown["removed"] is False


def test_the_audit_pages_are_those_without_neighbours() -> None:
    server = _server()
    ids = {
        "/c/{id}": "c1",
        "/projects/{id}": "j1",
        "/analyses/{id}": "a1",
        "/presets/{id}/edit": "o1",
        "/presets/{id}": "p1",
    }
    paths = server.audit_pages(ids)
    part = yaml.safe_load((ROOT / "ui" / "pages.yaml").read_text(encoding="utf-8"))
    listed = [p for p in part["pages"] if "path" in p and not p["needs_neighbours"]]
    wanted = [p["path"] for p in listed if p["person"] != "admin"]
    filled = [p.replace("c1", "{id}").replace("a1", "{id}") for p in paths]
    filled = [p.replace("j1", "{id}") for p in filled]
    assert [p.replace("p1", "{id}").replace("o1", "{id}") for p in filled] == wanted
    with pytest.raises(ValueError, match="analyses"):
        server.audit_pages({"/c/{id}": "c1", "/projects/{id}": "j1"})
    taken = server.audit_pages(ids, elsewhere=frozenset({"/settings", "/profile"}))
    assert taken == [p for p in paths if p not in {"/settings", "/profile"}]
    assert len(taken) == len(paths) - 2
    ids["/admin/presets/{id}"] = "i1"
    assert server.audit_pages(ids, admin=True) == [
        "/admin/presets",
        "/admin/presets/i1",
        "/admin/telemetry",
    ]
    assert [p["path"] for p in listed if p["person"] == "admin"] == [
        "/admin/presets",
        "/admin/presets/{id}",
        "/admin/telemetry",
    ]


def test_the_test_server_sends_the_policy_nginx_sends(tmp_path: Path) -> None:
    app, storage, _ = _test_server(tmp_path)
    # Development sign-in: no identity provider, so form-action is the own origin only.
    policy = _nginx_policy("")
    directives = dict(part.strip().partition(" ")[::2] for part in policy.split(";"))
    assert directives["form-action"] == "'self'"
    assert directives["style-src"] == "'self'"
    assert "'unsafe-inline'" not in policy
    with TestClient(app) as client:
        cookie = json.loads(storage.read_text(encoding="utf-8"))["cookies"][0]
        client.cookies.set(cookie["name"], cookie["value"])
        for path in (
            PATH,
            "/",
            "/analyses",
            "/assets/main-AbC123.js",
            "/_kit/0.6.0/css/papaia-kit.css",
            "/api/v1/nothing-here",
        ):
            response = client.get(path, follow_redirects=False)
            assert response.headers.get_list("content-security-policy") == [policy], path
            assert response.headers.get_list("referrer-policy") == ["same-origin"], path
        # work-bff's own policy stands where it set one, as behind nginx.
        signed_out = client.get("/_kit/signed-out")
        assert signed_out.status_code == 200
        (own,) = signed_out.headers.get_list("content-security-policy")
        assert own.startswith("default-src 'none';")
        assert signed_out.headers.get_list("referrer-policy") == ["no-referrer"]


@pytest.mark.parametrize(
    "issuer",
    [
        "",
        ISSUER,
        "http://localhost:8080/realms/papaia",
        "https://id.example.org",
        "https://id.example.org/'; script-src *",
        "https://id.example.org'x/realms/a",
        "javascript:alert(1)",
    ],
)
def test_the_test_servers_policy_is_read_from_nginx(issuer: str) -> None:
    headers = _server().nginx_headers(issuer)
    assert headers == {
        "Content-Security-Policy": _nginx_policy(issuer),
        "Referrer-Policy": _map_value(_render(issuer), "$work_referrer_policy", ""),
    }


def test_a_policy_the_test_server_cannot_fill_stops_it(tmp_path: Path) -> None:
    template = (ROOT / "docker" / "nginx" / "default.conf.template").read_text(encoding="utf-8")
    changed = tmp_path / "default.conf.template"
    changed.write_text(template.replace("object-src 'none'", "object-src $other"), "utf-8")
    with pytest.raises(ValueError, match="no document policy"):
        _server().nginx_headers("", changed)
