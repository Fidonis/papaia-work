"""The pages of the workplace: one table for the frame and for `ui/pages.yaml`.

Each page names its title, the navigation row it belongs to, its primary action and the
menu "Weitere Aktionen", and which path parameter is the conversation shown in the panel.
Titles that depend on data (a conversation's title) are set by the front end through
`pkShell.update`; the document carries the generic title. Pages of the administration need the
administrators' role, the pages of the mail module the module; without, they are not found.

Paths that moved keep a permanent redirect (`308`, kit `contract/pages.md` §1): the workplace's
own old paths and those of the kit's administration map that lead to a page of the workplace.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cache
from typing import Final

from papaia_kit.ui.admin_map import AdminMap, load_admin_map


@dataclass(frozen=True, slots=True)
class Action:
    label_key: str
    href: str  # may hold `{name}` of a path parameter
    post: bool = False
    destructive: bool = False
    own_presets: bool = False  # only while people may write presets of their own


@dataclass(frozen=True, slots=True)
class Page:
    path: str  # pattern; `{name}` matches one path segment
    title_key: str
    nav: str | None = None  # href of the current navigation row
    primary: Action | None = None
    more: tuple[Action, ...] = field(default=())
    panel_param: str | None = None  # the path parameter that is the current conversation
    admin: bool = False  # only for the administrators' role
    mail: bool = False  # only while the mail module is on
    traces: bool = False  # only with a receiver of traces (WORK_TRACES_URL)
    confirm: bool = False  # also for who releases debug of all conversations
    # A dialog of the kit's pattern 5: the focus goes to its safe button, not to the title.
    dialog: bool = False

    def allowed(self, *, admin: bool, mail: bool, traces: bool, confirm: bool = False) -> bool:
        """False for a page of the administration without the role, of mail without it, or of
        the traces without a receiver."""
        person = admin or not self.admin or (confirm and self.confirm)
        return person and (mail or not self.mail) and (traces or not self.traces)

    def actions(self, *, own_presets: bool) -> tuple[Action, ...]:
        """The entries of "Weitere Aktionen" the installation has."""
        return tuple(a for a in self.more if own_presets or not a.own_presets)


NEW = Action("action.new_conversation", "/")
# "Anbindungen freischalten": the place the kit's administration map gives every module.
INTEGRATIONS: Final = "/admin/integrations"
PRESETS: Final = "/admin/presets"
TELEMETRY: Final = "/admin/telemetry"
PAGES: tuple[Page, ...] = (
    Page("/", "page.start", nav="/"),
    Page("/c", "page.conversations", primary=NEW),
    Page(
        "/c/{id}",
        "page.conversation",
        primary=NEW,
        more=(
            Action("action.rename", "/c/{id}/rename"),
            Action("action.save_preset", "/presets/new?conversation={id}", own_presets=True),
            # A download, not a page: the browser stays on the conversation.
            Action("action.export_text", "/api/v1/conversations/{id}/export"),
            Action("action.delete", "/c/{id}/delete", destructive=True),
        ),
        panel_param="id",
    ),
    Page("/c/{id}/rename", "page.conversation_rename", panel_param="id"),
    Page("/c/{id}/delete", "page.conversation_delete", panel_param="id", dialog=True),
    # The person's own presets; "new" stands before the preset's own address, which would
    # take it for an id.
    Page("/presets", "page.own_presets"),
    Page("/presets/new", "page.own_preset_new"),
    Page("/presets/{id}", "page.preset", primary=NEW),
    Page("/presets/{id}/edit", "page.own_preset_edit"),
    # The person's projects; "new" before the project's own address, as for the presets.
    Page("/projects", "page.projects", nav="/projects"),
    Page("/projects/new", "page.project_new", nav="/projects"),
    Page("/projects/{id}", "page.project", nav="/projects"),
    Page("/analyses", "page.analyses", nav="/analyses"),
    Page(
        "/analyses/{id}",
        "page.analysis",
        nav="/analyses",
        more=(
            Action("action.rename", "/analyses/{id}/rename"),
            # Downloads of the stored view, in the person's language (api/analyses.py).
            Action("action.export_view", "/api/v1/analyses/{id}/export.csv?scope=view"),
            Action("action.export_rows", "/api/v1/analyses/{id}/export.csv?scope=rows"),
            Action("action.delete", "/analyses/{id}/delete", destructive=True),
        ),
    ),
    Page("/analyses/{id}/rename", "page.analysis_rename", nav="/analyses"),
    Page("/analyses/{id}/delete", "page.analysis_delete", nav="/analyses", dialog=True),
    Page("/mail", "page.mail", nav="/mail", mail=True),
    Page("/mail/{account}", "page.mail", nav="/mail", mail=True),
    Page("/mail/{account}/{folder}", "page.mail", nav="/mail", mail=True),
    Page("/mail/{account}/{folder}/{message}", "page.mail", nav="/mail", mail=True),
    Page("/settings", "page.settings", nav="/settings"),
    # Mailboxes and the sign-ins of tools: set up in the workplace, also where papaia Me is
    # installed (concept D33).
    Page("/connections", "page.connections", nav="/connections"),
    Page("/profile", "page.profile"),
    Page(INTEGRATIONS, "page.integrations", nav=INTEGRATIONS, admin=True),
    Page(f"{INTEGRATIONS}/{{id}}", "page.integration", nav=INTEGRATIONS, admin=True),
    # Reached from the integrations: the kit's administration map has no row for them.
    Page(PRESETS, "page.presets", admin=True),
    Page(f"{PRESETS}/{{id}}", "page.preset_admin", admin=True),
    Page(TELEMETRY, "page.telemetry", admin=True, traces=True, confirm=True),
    Page("/help", "page.help"),
    # Where the sign-in at a tool's provider returns, in a window of its own.
    Page("/verbindung", "page.connected"),
    Page("/_kit/specimen", "page.specimen"),
)

_SEGMENT = re.compile(r"\{([a-z_]+)\}")


def _pattern(path: str) -> re.Pattern[str]:
    parts = _SEGMENT.split(path)
    regex = "".join(
        re.escape(part) if i % 2 == 0 else f"(?P<{part}>[^/]+)" for i, part in enumerate(parts)
    )
    return re.compile(regex)


def _fill(template: str, params: Mapping[str, str]) -> str:
    """`template` with each `{name}` replaced by that parameter."""
    return _SEGMENT.sub(lambda m: params[m.group(1)], template)


_MATCHERS = tuple((_pattern(page.path), page) for page in PAGES)


@dataclass(frozen=True, slots=True)
class Match:
    page: Page
    params: dict[str, str]

    def href(self, template: str) -> str:
        return _fill(template, self.params)

    @property
    def panel_current(self) -> str | None:
        """`/c/<id>` of the conversation the page shows: the current row of the panel."""
        param = self.page.panel_param
        return f"/c/{self.params[param]}" if param else None

    def allowed(self, *, admin: bool, mail: bool, traces: bool, confirm: bool = False) -> bool:
        return self.page.allowed(admin=admin, mail=mail, traces=traces, confirm=confirm)


def match(path: str) -> Match | None:
    """The page of `path`, or None for a path that is not a page of the workplace."""
    for pattern, page in _MATCHERS:
        found = pattern.fullmatch(path)
        if found is not None:
            return Match(page, dict(found.groupdict()))
    return None


# The workplace's own old paths (version 0.1, "Verwaltung > Werkzeuge") and their new place.
OLD_PATHS: Final[tuple[tuple[str, str], ...]] = (
    ("/verwaltung/werkzeuge", INTEGRATIONS),
    ("/verwaltung/werkzeuge/{id}", f"{INTEGRATIONS}/{{id}}"),
)


@cache
def admin_map() -> AdminMap:
    """The kit's administration map (`contract/admin-map.yaml`)."""
    return load_admin_map()


@cache
def _moved() -> tuple[tuple[re.Pattern[str], str], ...]:
    own = [(_pattern(old), new) for old, new in OLD_PATHS]
    # The map's old paths whose new place is a page of the workplace (`/admin/connect`); those
    # leading into another module (the manager's audit log) need the catalogue
    # (`frame/documents.py`).
    pages = {page.path for page in PAGES}
    mapped = [
        (_pattern(old), new)
        for old, (new, _) in admin_map().redirects.items()
        if new is not None and new in pages
    ]
    return tuple(own + mapped)


def moved_to(path: str) -> str | None:
    """The new path of an old one, its parameters taken over as they stand; None otherwise."""
    for pattern, new in _moved():
        found = pattern.fullmatch(path)
        if found is not None:
            return _fill(new, found.groupdict())
    return None
