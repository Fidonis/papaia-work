"""The input of the kit's shell for one page of the workplace (`papaia.shell-input/1`).

`render-shell` (kit shell.md §10): `python -m work_bff.frame.shell --input FILE` prints the
document of one shell input, so the kit's reference inputs can be rendered by this module.

Everything that comes from outside (the person's name and roles from the identity provider,
conversation titles, the platform catalogue) is made to fit the input's rules here: labels
lose control characters and end after 200 characters, roles the shell cannot show are left
out, and a catalogue the kit refuses leaves the frame without switcher instead of failing the
page.

The group *Verwaltung* follows the kit's administration map (`contract/admin-map.yaml`):
"Anbindungen freischalten" at `/admin/integrations`, then the row into the manager's audit log,
filtered on the workplace, where the catalogue names it. A link from another module with
`?from=<module>:<target>:<key>` puts "Zurück zu <module>" into the breadcrumb (kit
`resolve_from`); any other value is ignored.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from markupsafe import Markup
from papaia_kit.catalog import Catalog, resolve_from
from papaia_kit.ui import messages
from papaia_kit.ui.admin_map import entry_url
from papaia_kit.ui.shell import (
    INPUT_FORMAT,
    ShellInputError,
    parse_shell_input,
    render_shell,
    shell_texts,
)

from work_bff import __version__
from work_bff.frame.pages import INTEGRATIONS, Match, admin_map
from work_bff.frame.texts import Lang, frame_texts

logger = logging.getLogger(__name__)

MODULE_ID = "work"
MODULE_TITLE = {"de": "Arbeitsplatz", "en": "Workplace"}
MODULE_ICON = "work"
# The kit's symbol of every navigation row (shell.md §15): the open sidebar shows the row
# symbols only when every row has one.
NAV_SYMBOLS = {
    "/projects": "folder",
    "/analyses": "chart-column",
    "/mail": "mail",
    "/connections": "plug",
    "/settings": "settings",
    INTEGRATIONS: "plug-zap",
}
AUDIT_LOG_SYMBOL = "history"
MANAGER = "manager"
AUDIT_LOG_ENTRY = "audit_log"
MAX_LABEL = 200
MAX_ROLE = 128
MAX_ROLES = 256
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def label(text: str, fallback: str) -> str:
    """`text` as a label of the shell: no control characters, spaces collapsed, at most 200
    characters; `fallback` when nothing is left."""
    cleaned = " ".join(_CONTROL.sub(" ", text).split())[:MAX_LABEL].strip()
    return cleaned or fallback


def shown_roles(roles: Sequence[str]) -> list[str]:
    """The roles the shell can show, each once: 1 to 128 characters without control characters."""
    kept = [r for r in dict.fromkeys(roles) if 0 < len(r) <= MAX_ROLE and not _CONTROL.search(r)]
    return kept[:MAX_ROLES]


def plain(value: object) -> Any:
    """The catalogue as plain JSON values; the kit's reader hands out read-only mappings."""
    if isinstance(value, Mapping):
        return {str(key): plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [plain(item) for item in value]
    return value


def page_input(found: Match, lang: Lang, *, own_presets: bool = True) -> dict[str, Any]:
    """The field `page` of a page of the route table: title, primary action, "Weitere Aktionen"."""
    texts = frame_texts(lang)
    page = found.page
    result: dict[str, Any] = {"title": texts[page.title_key]}
    if page.primary is not None:
        result["primary_action"] = {
            "label": texts[page.primary.label_key],
            "href": found.href(page.primary.href),
        }
    more = page.actions(own_presets=own_presets)
    if more:
        result["more_actions"] = [
            {
                "label": texts[action.label_key],
                "href": found.href(action.href),
                **({"post": True} if action.post else {}),
                **({"destructive": True} if action.destructive else {}),
            }
            for action in more
        ]
    return result


def return_fields(catalog: Catalog | None, value: str | None, lang: Lang) -> dict[str, Any]:
    """The fields of `page` for the return parameter `from` (kit `contract/pages.md` §1).

    A value the kit resolves against the catalogue gives `back`: "Zurück zu <module>" linking
    the object in the calling module. A stopped module gets the same crumb without a link. Any
    other value (unknown module or target, wrong key, an address) gives nothing.
    """
    if catalog is None or value is None:
        return {}
    target = resolve_from(catalog, value)
    if target is None:
        return {}
    if target.running:
        return {"back": {"module": target.module, "href": target.url}}
    text = shell_texts(lang)["back_to"].format(module=target.title[lang])
    return {"breadcrumb": [{"label": label(text, text)}]}


def audit_log_href(catalog: Catalog | None) -> str | None:
    """The manager's audit log filtered on the workplace (row "Audit-Log (in Manager)" of the
    kit's administration map), or None while the catalogue names no such target."""
    if catalog is None:
        return None
    entry = next(e for e in admin_map().entries_for(MODULE_ID) if e.id == AUDIT_LOG_ENTRY)
    return entry_url(catalog, MODULE_ID, entry)


def not_found_input(lang: Lang) -> dict[str, Any]:
    """The field `page` of the state "Nicht gefunden oder nicht erlaubt"."""
    return {"title": messages.text("states", lang, "not_found.title")}


def no_access_input(lang: Lang) -> dict[str, Any]:
    """The field `page` of the state "Kein Zugang": the title of the kit's `no_access_texts`."""
    title, _, _ = messages.no_access_texts(lang, module=frame_texts(lang)["module"], contact=None)
    return {"title": title}


def module_input() -> dict[str, Any]:
    """The field `module`: the workplace with its own release, which the catalogue does not
    carry for a core module (version line, shell.md §13)."""
    return {
        "id": MODULE_ID,
        "title": dict(MODULE_TITLE),
        "icon": MODULE_ICON,
        "version": __version__,
    }


def _row(label_text: str, href: str) -> dict[str, Any]:
    return {"label": label_text, "href": href, "symbol": NAV_SYMBOLS[href]}


def _nav(
    texts: Mapping[str, str],
    *,
    admin: bool,
    mail: bool,
    settings_row: bool,
    audit_log: str | None = None,
) -> list[dict[str, Any]]:
    work = [_row(texts["nav.projects"], "/projects")]
    work.append(_row(texts["nav.analyses"], "/analyses"))
    if mail:
        work.append(_row(texts["nav.mail"], "/mail"))
    work.append(_row(texts["nav.connections"], "/connections"))
    if settings_row:
        # Only without papaia Me: the workplace keeps its own settings page (concept §9.4).
        work.append(_row(texts["nav.settings"], "/settings"))
    groups: list[dict[str, Any]] = [{"label": texts["nav.work"], "items": work}]
    if admin:
        # The entries of the kit's administration map that the workplace has, in its order.
        items = [_row(texts["nav.integrations"], INTEGRATIONS)]
        if audit_log is not None:
            # The kit adds "(in Manager)" and the manager's symbol to a row into the manager.
            items.append(
                {
                    "label": texts["nav.audit_log"],
                    "href": audit_log,
                    "module": MANAGER,
                    "symbol": AUDIT_LOG_SYMBOL,
                }
            )
        groups.append({"label": texts["nav.admin"], "items": items})
    return groups


def _has_me(catalog: Mapping[str, Any] | None) -> bool:
    """The catalogue names papaia Me: a `ui[]` item `me` of one of its services."""
    if not catalog:
        return False
    return any(
        isinstance(ui, Mapping) and ui.get("id") == "me"
        for service in catalog.get("services") or []
        if isinstance(service, Mapping)
        for ui in service.get("ui") or []
    )


def shell_input(
    page: Mapping[str, Any],
    *,
    nav_current: str,
    lang: Lang,
    language_setting: str = "browser",
    theme: str,
    sidebar: str,
    csrf_token: str,
    display_name: str,
    roles: Sequence[str],
    admin: bool,
    catalog: Mapping[str, Any] | None,
    installation_name: str,
    mail: bool,
    panel: Mapping[str, Any] | None,
    assets: Mapping[str, Any] | None = None,
    navigation: bool = True,
    audit_log: str | None = None,
) -> dict[str, Any]:
    """The shell input of one page (`page_input`, `not_found_input` or `no_access_input`),
    checked by the kit.

    `nav_current` is the href of the current navigation row (a path that names no row marks
    none); without `navigation` the frame has only the kit's own first row. `audit_log` is the
    manager's audit log for the group *Verwaltung* (`audit_log_href`). A catalogue the kit
    refuses is left out, with a warning in the log, and with it everything that links into
    another module.
    """
    texts = frame_texts(lang)
    data: dict[str, Any] = {
        "format": INPUT_FORMAT,
        "module": module_input(),
        "catalog": dict(catalog) if catalog else None,
        "person": {"display_name": display_name, "roles": shown_roles(roles)},
        "locale": lang,
        "language_setting": language_setting,
        "theme": theme,
        "sidebar": sidebar,
        "csrf_token": csrf_token,
        "page": dict(page),
        "nav": {
            "current": nav_current,
            "groups": _nav(
                texts,
                admin=admin,
                mail=mail,
                settings_row=not _has_me(catalog),
                audit_log=audit_log,
            )
            if navigation
            else [],
        },
    }
    if not catalog or not catalog.get("branding"):
        data["branding"] = {"name": installation_name}
    if panel is not None:
        data["panel"] = dict(panel)
    if assets is not None:
        data["assets"] = dict(assets)
    try:
        parse_shell_input(data)
    except ShellInputError as exc:
        if catalog is None:
            raise
        logger.warning("frame without the platform catalogue, which the kit refuses: %s", exc)
        return shell_input(
            {key: value for key, value in page.items() if key not in ("back", "breadcrumb")},
            nav_current=nav_current,
            lang=lang,
            language_setting=language_setting,
            theme=theme,
            sidebar=sidebar,
            csrf_token=csrf_token,
            display_name=display_name,
            roles=roles,
            admin=admin,
            catalog=None,
            installation_name=installation_name,
            mail=mail,
            panel=panel,
            assets=assets,
            navigation=navigation,
            audit_log=None,
        )
    return data


def render(data: Mapping[str, Any], content: Markup | str = "") -> str:
    """The document of a checked shell input with `content` in `#pk-main` (a str is escaped)."""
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
