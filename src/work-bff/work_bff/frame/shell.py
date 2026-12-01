"""The input of the kit's shell for one page of the workplace (`papaia.shell-input/1`).

`render-shell` (kit shell.md §10): `python -m work_bff.frame.shell --input FILE` prints the
document of one shell input, so the kit's reference inputs can be rendered by this module.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from papaia_kit.ui.shell import INPUT_FORMAT, parse_shell_input, render_shell

from work_bff.frame.pages import Match
from work_bff.frame.texts import Lang, frame_texts

MODULE_ID = "work"
ADMIN_ROLE = "work-admin"


def _nav(
    texts: Mapping[str, str], *, roles: Sequence[str], mail: bool, settings_row: bool
) -> list[dict[str, Any]]:
    work = [{"label": texts["nav.analyses"], "href": "/analyses"}]
    if mail:
        work.append({"label": texts["nav.mail"], "href": "/mail"})
    if settings_row:
        # Only without papaia Me: the workplace keeps its own settings page (concept §9.4).
        work.append({"label": texts["nav.settings"], "href": "/settings"})
    groups: list[dict[str, Any]] = [{"label": texts["nav.work"], "items": work}]
    if ADMIN_ROLE in roles:
        groups.append(
            {
                "label": texts["nav.admin"],
                "items": [{"label": texts["nav.integrations"], "href": "/verwaltung/werkzeuge"}],
            }
        )
    return groups


def _has_me(catalog: Mapping[str, Any] | None) -> bool:
    if not catalog:
        return False
    return any(entry.get("id") == "me" for entry in catalog.get("ui") or [])


def shell_input(
    found: Match,
    *,
    lang: Lang,
    theme: str,
    sidebar: str,
    csrf_token: str,
    display_name: str,
    roles: Sequence[str],
    catalog: Mapping[str, Any] | None,
    installation_name: str,
    mail: bool,
    panel: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """The shell input of the page `found`; checked by the kit before it is returned."""
    texts = frame_texts(lang)
    page = found.page
    page_input: dict[str, Any] = {"title": texts[page.title_key]}
    if page.primary is not None:
        page_input["primary_action"] = {
            "label": texts[page.primary.label_key],
            "href": found.href(page.primary.href),
        }
    if page.more:
        page_input["more_actions"] = [
            {
                "label": texts[action.label_key],
                "href": found.href(action.href),
                **({"post": True} if action.post else {}),
                **({"destructive": True} if action.destructive else {}),
            }
            for action in page.more
        ]
    data: dict[str, Any] = {
        "format": INPUT_FORMAT,
        "module": {
            "id": MODULE_ID,
            "title": {"de": "Arbeitsplatz", "en": "Workplace"},
            "icon": "work",
        },
        "catalog": dict(catalog) if catalog else None,
        "person": {"display_name": display_name, "roles": list(dict.fromkeys(roles))},
        "locale": lang,
        "theme": theme,
        "sidebar": sidebar,
        "csrf_token": csrf_token,
        "page": page_input,
        "nav": {
            "current": page.nav or "/",
            "groups": _nav(texts, roles=roles, mail=mail, settings_row=not _has_me(catalog)),
        },
    }
    if not catalog or not catalog.get("branding"):
        data["branding"] = {"name": installation_name}
    if panel is not None:
        data["panel"] = dict(panel)
    parse_shell_input(data)
    return data


def render(data: Mapping[str, Any], content: str = "") -> str:
    """The document of a checked shell input with `content` (escaped) in `#pk-main`."""
    return render_shell(parse_shell_input(dict(data)), content)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="render-shell", description=__doc__)
    parser.add_argument("--input", required=True, type=Path, help="a papaia.shell-input/1 file")
    args = parser.parse_args(argv)
    data = json.loads(args.input.read_text(encoding="utf-8"))
    sys.stdout.write(render_shell(parse_shell_input(data)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
