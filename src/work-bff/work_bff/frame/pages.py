"""The pages of the workplace: one table for the frame and for `ui/pages.yaml`.

Each page names its title, the navigation row it belongs to, its primary action and the
menu "Weitere Aktionen", and which path parameter is the conversation shown in the panel.
Titles that depend on data (a conversation's title) are set by the front end through
`pkShell.update`; the document carries the generic title.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class Action:
    label_key: str
    href: str  # may hold `{name}` of a path parameter
    post: bool = False
    destructive: bool = False


@dataclass(frozen=True, slots=True)
class Page:
    path: str  # pattern; `{name}` matches one path segment
    title_key: str
    nav: str | None = None  # href of the current navigation row
    primary: Action | None = None
    more: tuple[Action, ...] = field(default=())
    panel_param: str | None = None  # the path parameter that is the current conversation
    admin: bool = False


NEW = Action("action.new_conversation", "/")
PAGES: tuple[Page, ...] = (
    Page("/", "page.start", nav="/"),
    Page("/c", "page.conversations", primary=NEW),
    Page(
        "/c/{id}",
        "page.conversation",
        primary=NEW,
        more=(
            Action("action.rename", "/c/{id}/rename"),
            Action("action.export_text", "/c/{id}/export"),
            Action("action.delete", "/c/{id}/delete", destructive=True),
        ),
        panel_param="id",
    ),
    Page("/c/{id}/rename", "page.conversation_rename", panel_param="id"),
    Page("/c/{id}/delete", "page.conversation_delete", panel_param="id"),
    Page("/analyses", "page.analyses", nav="/analyses"),
    Page("/analyses/{id}", "page.analysis", nav="/analyses"),
    Page("/mail", "page.mail", nav="/mail"),
    Page("/mail/{account}", "page.mail", nav="/mail"),
    Page("/mail/{account}/{folder}", "page.mail", nav="/mail"),
    Page("/mail/{account}/{folder}/{message}", "page.mail", nav="/mail"),
    Page("/settings", "page.settings", nav="/settings"),
    Page("/profile", "page.profile"),
    Page("/verwaltung/werkzeuge", "page.integrations", nav="/verwaltung/werkzeuge", admin=True),
    Page(
        "/verwaltung/werkzeuge/{id}",
        "page.integration",
        nav="/verwaltung/werkzeuge",
        admin=True,
    ),
    Page("/help", "page.help"),
    Page("/_kit/specimen", "page.specimen"),
)

_SEGMENT = re.compile(r"\{([a-z_]+)\}")


def _pattern(path: str) -> re.Pattern[str]:
    parts = _SEGMENT.split(path)
    regex = "".join(
        re.escape(part) if i % 2 == 0 else f"(?P<{part}>[^/]+)" for i, part in enumerate(parts)
    )
    return re.compile(regex)


_MATCHERS = tuple((_pattern(page.path), page) for page in PAGES)


@dataclass(frozen=True, slots=True)
class Match:
    page: Page
    params: dict[str, str]

    def href(self, template: str) -> str:
        return _SEGMENT.sub(lambda m: self.params[m.group(1)], template)


def match(path: str) -> Match | None:
    """The page of `path`, or None for a path that is not a page of the workplace."""
    for pattern, page in _MATCHERS:
        found = pattern.fullmatch(path)
        if found is not None:
            return Match(page, dict(found.groupdict()))
    return None
