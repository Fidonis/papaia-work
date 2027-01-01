"""The frame: route table, page list, texts, panel and shell input (kit 0.4.0)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from importlib.resources import files
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import yaml
from papaia_kit.ui.pages import load_part
from papaia_kit.ui.shell import shell_texts

from work_bff import __version__
from work_bff.frame import pages
from work_bff.frame.panel import Row, panel
from work_bff.frame.shell import (
    label,
    main,
    not_found_input,
    page_input,
    plain,
    render,
    shell_input,
    shown_roles,
)
from work_bff.frame.texts import Lang, frame_texts

ROOT = Path(__file__).resolve().parents[2]
BERLIN = ZoneInfo("Europe/Berlin")


def test_the_page_list_passes_the_kit_check() -> None:
    load_part((ROOT / "ui" / "pages.yaml").read_bytes())


def test_page_list_and_route_table_agree() -> None:
    part = yaml.safe_load((ROOT / "ui" / "pages.yaml").read_text(encoding="utf-8"))
    listed = {(p["path"], p["title_key"]) for p in part["pages"] if "path" in p}
    assert listed == {(p.path, p.title_key) for p in pages.PAGES}


def test_both_languages_have_the_same_texts() -> None:
    assert frame_texts("de").keys() == frame_texts("en").keys()


@pytest.mark.parametrize("lang", ["de", "en"])
def test_the_administration_has_the_wording_of_the_kits_map(lang: Lang) -> None:
    texts = frame_texts(lang)
    admin = pages.admin_map()
    entries = {entry.id: entry.title[lang] for entry in admin.entries_for("work")}
    assert texts["nav.admin"] == admin.group_title[lang]
    assert texts["nav.integrations"] == texts["page.integrations"] == entries["integrations"]
    # The kit adds "(in Manager)" to a row that names the manager.
    suffix = shell_texts(lang)["in_module"].format(module="Manager")
    assert f"{texts['nav.audit_log']} {suffix}" == entries["audit_log"]
    # The workplace has no emergency stop and no settings of its own administration.
    assert "emergency_stop" not in entries
    assert not any(page.path == "/admin/settings" for page in pages.PAGES)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("/verwaltung/werkzeuge", "/admin/integrations"),
        ("/verwaltung/werkzeuge/srv-1", "/admin/integrations/srv-1"),
        ("/verwaltung/werkzeuge/a%2Fb", "/admin/integrations/a%2Fb"),
        ("/admin/connect", "/admin/integrations"),
        ("/verwaltung/werkzeuge/a/b", None),
        ("/verwaltung", None),
        ("/admin/integrations", None),
        # Old paths of the map that lead to no page of the workplace.
        ("/admin/halt", None),
        ("/review", None),
        ("/admin/audit", None),
    ],
)
def test_old_paths_move_to_the_new_ones(old: str, new: str | None) -> None:
    assert pages.moved_to(old) == new
    if new is not None:
        assert pages.match(new) is not None


def test_every_key_of_the_route_table_has_a_text() -> None:
    texts = frame_texts("de")
    for page in pages.PAGES:
        assert page.title_key in texts
        actions = ([page.primary] if page.primary else []) + list(page.more)
        assert all(action.label_key in texts for action in actions)


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/", ("/", {})),
        ("/c/k3w9", ("/c/{id}", {"id": "k3w9"})),
        (
            "/mail/a/b/c",
            ("/mail/{account}/{folder}/{message}", {"account": "a", "folder": "b", "message": "c"}),
        ),
        ("/c/k3w9/other", None),
        ("/nowhere", None),
    ],
)
def test_paths_match_one_page(path: str, expected: tuple[str, dict[str, str]] | None) -> None:
    found = pages.match(path)
    assert (None if found is None else (found.page.path, found.params)) == expected


def _rows(now: datetime, count: int) -> list[Row]:
    return [Row(f"c{i}", f"Gespräch {i}", now - timedelta(hours=i)) for i in range(count)]


def test_the_panel_groups_by_day_and_keeps_fifty_rows() -> None:
    now = datetime(2026, 12, 1, 0, 30, tzinfo=BERLIN)
    result = panel(_rows(now, 60), current="/c/c1", now=now, texts=frame_texts("de"))
    items = [item for group in result["groups"] for item in group["items"]]
    assert len(items) == 50
    # 00:30 is today; 23:30 is already yesterday in Berlin, though not in UTC.
    assert [g["period"] for g in result["groups"]][:2] == ["today", "yesterday"]
    assert [item["href"] for item in result["groups"][0]["items"]] == ["/c/c0"]
    assert [item.get("current") for item in items].count(True) == 1
    assert result["more"] == {"label": "Alle", "href": "/c"}


def test_an_untitled_conversation_gets_the_fixed_label() -> None:
    now = datetime(2026, 12, 1, 12, 0, tzinfo=BERLIN)
    result = panel([Row("x", "  ", now)], current=None, now=now, texts=frame_texts("de"))
    assert result["groups"][0]["items"][0]["label"] == "Unbenanntes Gespräch"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Bericht", "Bericht"),
        ("  Zeile\neins\tund\x07zwei  ", "Zeile eins und zwei"),
        ("\x00\x1f\x7f", "Ersatz"),
        ("ä" * 250, "ä" * 200),
    ],
)
def test_labels_fit_the_shell(text: str, expected: str) -> None:
    assert label(text, "Ersatz") == expected


def test_roles_the_shell_cannot_show_are_left_out() -> None:
    roles = ["work-user", "work-user", "", "x" * 129, "bad\nrole", *[f"r{i}" for i in range(300)]]
    shown = shown_roles(roles)
    assert shown[:2] == ["work-user", "r0"]
    assert len(shown) == 256


def test_the_catalogue_becomes_plain_json() -> None:
    from types import MappingProxyType

    data = MappingProxyType({"ui": (MappingProxyType({"id": "me"}),), "n": 1})
    assert plain(data) == {"ui": [{"id": "me"}], "n": 1}


def _input(path: str, **overrides: object) -> dict[str, object]:
    found = pages.match(path)
    assert found is not None
    now = datetime(2026, 12, 1, 12, 0, tzinfo=BERLIN)
    values: dict[str, object] = {
        "nav_current": found.page.nav or path,
        "lang": "de",
        "theme": "light",
        "sidebar": "pinned",
        "csrf_token": "csrf-token-0000000001",
        "display_name": "Anna Beispiel",
        "roles": ["work-user"],
        "admin": False,
        "catalog": None,
        "installation_name": "papaia",
        "mail": True,
        "panel": panel(_rows(now, 3), current="/c/c0", now=now, texts=frame_texts("de")),
    }
    values.update(overrides)
    return shell_input(page_input(found, "de"), **values)  # type: ignore[arg-type]


def test_a_conversation_page_renders_frame_panel_and_actions() -> None:
    data = _input("/c/c0")
    html = render(data, "<b>ignored markup</b>")
    assert '<meta name="papaia-kit" content="0.6.0">' in html
    assert 'data-pk-zone="panel"' in html
    assert "Neues Gespräch" in html and "Als Text exportieren" in html
    assert "&lt;b&gt;ignored markup&lt;/b&gt;" in html  # content is escaped
    assert data["branding"] == {"name": "papaia"}


def test_an_analysis_page_has_its_actions_in_the_menu() -> None:
    html = render(_input("/analyses/a1"), "")
    assert '<a class="pk-menu-item" href="/analyses/a1/rename">Umbenennen</a>' in html
    export = 'href="/api/v1/analyses/a1/export.csv?scope='
    assert f'{export}view">Ansicht als CSV exportieren</a>' in html
    assert f'{export}rows">Gefilterte Zeilen als CSV exportieren</a>' in html
    assert 'href="/analyses/a1/delete" data-pk-destructive>Löschen</a>' in html
    assert pages.match("/analyses/a1/rename").page.nav == "/analyses"  # type: ignore[union-attr]
    assert pages.match("/analyses/a1/delete").page.dialog  # type: ignore[union-attr]


def test_the_administration_group_needs_the_role() -> None:
    labels = lambda data: [g["label"] for g in data["nav"]["groups"]]  # noqa: E731
    assert labels(_input("/")) == ["Arbeiten"]
    assert labels(_input("/", admin=True)) == ["Arbeiten", "Verwaltung"]
    assert _input("/", admin=True)["nav"]["groups"][1]["items"] == [
        {
            "label": "Anbindungen freischalten",
            "href": "/admin/integrations",
            "symbol": "plug-zap",
        }
    ]


def test_every_row_has_a_symbol_and_the_footer_the_release() -> None:
    """Kit 0.4.0, shell.md §13 to §15: a row without a symbol of the sprite would hide all of
    them in the open sidebar, and the version line names the workplace's own release."""
    reference = files("papaia_kit") / "_data/contract/shell/inputs/panel-anna-de-light.json"
    catalog = json.loads(reference.read_text(encoding="utf-8"))["catalog"]
    for data in (
        _input("/", admin=True),
        _input(
            "/",
            admin=True,
            catalog=catalog,
            audit_log="https://manager.example.test/ui/auditlog",
        ),
    ):
        html = render(data)
        nav = html[html.index('data-pk-zone="nav"') : html.index('class="pk-footer"')]
        rows = 1 + sum(len(g["items"]) for g in data["nav"]["groups"])
        assert nav.count("data-pk-nav-symbol") == rows
        assert "pk-nav-mark" not in nav
        assert f"Work {__version__}</span>" in html[html.index('class="pk-version"') :]


def test_a_catalogue_the_kit_refuses_is_left_out(caplog: pytest.LogCaptureFixture) -> None:
    data = _input("/", catalog={"format": "not-a-catalogue"})
    assert data["catalog"] is None
    assert data["branding"] == {"name": "papaia"}
    assert "frame without the platform catalogue" in caplog.text


def test_the_build_goes_into_the_head() -> None:
    assets = {"styles": ["/assets/main.css"], "scripts": ["/assets/main.js"], "theme_sync": True}
    head = render(_input("/", assets=assets)).split("</head>", 1)[0]
    assert head.index("/_kit/0.6.0/css/papaia-kit.css") < head.index("/assets/main.css")
    assert '<script src="/_kit/0.6.0/js/theme-sync.js" defer></script>' in head
    assert '<script type="module" src="/assets/main.js"></script>' in head


def test_the_state_not_found_has_the_kits_title() -> None:
    found = pages.match("/")
    assert found is not None
    assert not_found_input("en") == {"title": "Not found or not permitted"}
    assert not_found_input("de") == {"title": "Nicht gefunden oder nicht erlaubt"}


@pytest.mark.parametrize(
    ("path", "admin", "mail", "traces", "allowed"),
    [
        ("/admin/integrations", False, True, True, False),
        ("/admin/integrations/x", True, False, False, True),
        ("/admin/telemetry", True, False, False, False),
        ("/admin/telemetry", False, False, True, False),
        ("/admin/telemetry", True, False, True, True),
        ("/mail/a", True, False, False, False),
        ("/mail/a", False, True, False, True),
        ("/c/x", False, False, False, True),
    ],
)
def test_pages_need_their_right(
    path: str, admin: bool, mail: bool, traces: bool, allowed: bool
) -> None:
    found = pages.match(path)
    assert found is not None
    assert found.allowed(admin=admin, mail=mail, traces=traces) is allowed


@pytest.mark.parametrize("path", ["/admin/telemetry", "/admin/presets"])
def test_who_releases_debug_gets_the_page_of_the_telemetry_alone(path: str) -> None:
    found = pages.match(path)
    assert found is not None
    allowed = found.allowed(admin=False, mail=True, traces=True, confirm=True)
    assert allowed is (path == "/admin/telemetry")


def test_the_panel_row_of_a_conversation_page() -> None:
    for path, current in (("/c/k3", "/c/k3"), ("/c/k3/rename", "/c/k3"), ("/analyses", None)):
        found = pages.match(path)
        assert found is not None
        assert found.panel_current == current


def test_without_mail_and_with_me_the_rows_go() -> None:
    rows = lambda data: [i["href"] for i in data["nav"]["groups"][0]["items"]]  # noqa: E731
    assert rows(_input("/")) == ["/projects", "/analyses", "/mail", "/connections", "/settings"]
    assert rows(_input("/", mail=False)) == ["/projects", "/analyses", "/connections", "/settings"]
    # With papaia Me in the catalogue the workplace's settings page is Me's (concept §9.4).
    reference = files("papaia_kit") / "_data/contract/shell/inputs/panel-anna-de-light.json"
    with_me = json.loads(reference.read_text(encoding="utf-8"))["catalog"]
    assert rows(_input("/", catalog=with_me)) == ["/projects", "/analyses", "/mail", "/connections"]


def test_render_shell_renders_a_reference_input_of_the_kit(
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = files("papaia_kit") / "_data/contract/shell/inputs/panel-anna-de-light.json"
    assert main(["--input", str(source)]) == 0
    assert 'data-pk-zone="panel"' in capsys.readouterr().out
