"""The frame: route table, page list, texts, panel and shell input (kit 0.2.0)."""

from __future__ import annotations

from datetime import datetime, timedelta
from importlib.resources import files
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import yaml
from papaia_kit.ui.pages import load_part

from work_bff.frame import pages
from work_bff.frame.panel import Row, panel
from work_bff.frame.shell import main, render, shell_input
from work_bff.frame.texts import frame_texts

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
    result = panel(_rows(now, 60), current="c1", now=now, texts=frame_texts("de"))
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


def _input(path: str, **overrides: object) -> dict[str, object]:
    found = pages.match(path)
    assert found is not None
    now = datetime(2026, 12, 1, 12, 0, tzinfo=BERLIN)
    values: dict[str, object] = {
        "lang": "de",
        "theme": "light",
        "sidebar": "pinned",
        "csrf_token": "csrf-token-0000000001",
        "display_name": "Anna Beispiel",
        "roles": ["work-user"],
        "catalog": None,
        "installation_name": "papaia",
        "mail": True,
        "panel": panel(_rows(now, 3), current="c0", now=now, texts=frame_texts("de")),
    }
    values.update(overrides)
    return shell_input(found, **values)  # type: ignore[arg-type]


def test_a_conversation_page_renders_frame_panel_and_actions() -> None:
    data = _input("/c/c0")
    html = render(data, "<b>ignored markup</b>")
    assert '<meta name="papaia-kit" content="0.2.0">' in html
    assert 'data-pk-zone="panel"' in html
    assert "Neues Gespräch" in html and "Als Text exportieren" in html
    assert "&lt;b&gt;ignored markup&lt;/b&gt;" in html  # content is escaped
    assert data["branding"] == {"name": "papaia"}


def test_the_administration_group_needs_the_role() -> None:
    labels = lambda data: [g["label"] for g in data["nav"]["groups"]]  # noqa: E731
    assert labels(_input("/")) == ["Arbeiten"]
    assert labels(_input("/", roles=["work-user", "work-admin"])) == ["Arbeiten", "Verwaltung"]


def test_without_mail_and_with_me_the_rows_go() -> None:
    rows = lambda data: [i["href"] for i in data["nav"]["groups"][0]["items"]]  # noqa: E731
    assert rows(_input("/")) == ["/analyses", "/mail", "/settings"]
    assert rows(_input("/", mail=False)) == ["/analyses", "/settings"]


def test_render_shell_renders_a_reference_input_of_the_kit(
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = files("papaia_kit") / "_data/contract/shell/inputs/panel-anna-de-light.json"
    assert main(["--input", str(source)]) == 0
    assert 'data-pk-zone="panel"' in capsys.readouterr().out
