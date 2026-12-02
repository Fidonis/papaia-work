"""Every document of the workplace comes from work-bff, in the kit's frame.

`GET` and `HEAD` of every path outside `api/`, `auth/`, `oauth/`, `_kit/` and `assets/`, and of
the route table's pages below `_kit/`, answer here; the router is included after all others, so
every other route wins:

- No session, or one the identity provider has ended: `303` to
  `/auth/login?next=<path and query>`, so the person returns to the page after signing in.
- A session without the workplace's role: the state "Kein Zugang" (403) with the kit's texts and
  a button to sign out. Nothing is stored for it; the sign-in still refuses people without the
  role, so such a session only exists when the role was taken away during it.
- A page of the route table (`frame/pages.py`): the kit's frame (`render_shell`) with the page's
  title, navigation row and header actions, the person's conversations in the panel, language
  and appearance from the person's settings, the sidebar from the cookie `pk_sidebar` and the
  session's CSRF token in every form. `#pk-main` holds `#work-root`, where the front end
  mounts, with the kit's loading state until it does; the build's files go into the frame's
  head (`frame/assets.py`).
- The specimen page `/_kit/specimen` (kit `contract/specimen.md`): the frame with exactly the
  kit's `specimen_panel` (the reference images of a module with a panel depend on it) and the
  kit's reference content `specimen_body`; the front end replaces the sections it has components
  of its own for (`src/work-web/src/frame/SpecimenParts.tsx`).
- Any other path, a page of the administration without its role and a page of mail while the
  module is off: the state "Nicht gefunden oder nicht erlaubt" in the frame (404), without the
  front end.

No inline script and no inline style, so the Content Security Policy keeps `script-src 'self'`.
The security headers (Content Security Policy, `Referrer-Policy`) of the documents come from
nginx in work-web; work-bff marks them `no-store`, as each belongs to one person.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime
from functools import cache
from html import escape
from typing import TYPE_CHECKING, Annotated, Any, Final
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from markupsafe import Markup
from papaia_kit.ui.macros import extend_environment
from papaia_kit.ui.messages import no_access_texts
from papaia_kit.ui.shell import ASSET_ROOT, shell_environment, shell_texts
from papaia_kit.ui.specimen import specimen_body, specimen_panel
from starlette.convertors import Convertor, register_url_convertor

from work_bff.auth.deps import CSRF_FIELD, session_principal
from work_bff.auth.routes import safe_next
from work_bff.auth.sessions import Principal
from work_bff.correlation import request_correlation_id
from work_bff.frame.pages import PAGES, match
from work_bff.frame.panel import panel, recent_rows
from work_bff.frame.preferences import Preferences
from work_bff.frame.routes import SIDEBAR_COOKIE, SIDEBARS, catalog_branding
from work_bff.frame.shell import label, not_found_input, page_input, plain, render, shell_input
from work_bff.frame.texts import Lang, frame_texts
from work_bff.state import AppState, get_state

if TYPE_CHECKING:
    from jinja2 import Template

router = APIRouter(include_in_schema=False)
State = Annotated[AppState, Depends(get_state)]

# First path segments that never name a document: the API, sign-in, the OAuth client document,
# the kit's routes and files, the front end's built files.
RESERVED: Final = ("api", "auth", "oauth", "_kit", "assets")
LOGIN_PATH: Final = "/auth/login"
# A longer `next` falls back to the start page, so the redirect stays within header limits.
MAX_NEXT: Final = 2048
NO_STORE: Final = {"Cache-Control": "no-store"}
# Where the front end mounts (src/work-web/src/main.tsx); on the specimen page, the hidden
# element its tree for the specimen's sections mounts on.
MOUNT_ID: Final = "work-root"
SPECIMEN_MOUNT_ID: Final = "work-specimen"
SPECIMEN_PATH: Final = "/_kit/specimen"
_PRINTABLE = re.compile(r"[\x21-\x7e]*")
# A path the frame can link as it is (`OwnPath` of the kit's shell input): the raw path keeps
# encoded characters encoded, so a page parameter never carries a slash or a space.
_OWN_PATH = re.compile(r"/(?![/\\])[A-Za-z0-9._~%!$&'()*+,;=:@/-]*")
_CONTENT: Final = (
    '{% import "pk/components.html" as pk with context %}'
    "{% if reference %}{{ pk.state_page('not_found', reference, heading=false) }}"
    '{% else %}<div id="' + MOUNT_ID + '">{{ pk.loading() }}</div>{% endif %}'
)


class _DocumentPath(Convertor[str]):
    """A path whose first segment is not one of `RESERVED`."""

    regex = r"(?!(?:" + "|".join(re.escape(name) for name in RESERVED) + r")(?:/|$)).*"

    def convert(self, value: str) -> str:
        return value

    def to_string(self, value: str) -> str:
        return value


register_url_convertor("work_document", _DocumentPath())


def is_reserved(path: str) -> bool:
    """True for a path below one of the prefixes that never name a document."""
    return path.lstrip("/").split("/", 1)[0] in RESERVED


def raw_path(request: Request) -> str:
    """The request's path exactly as sent, without the query; encoded characters stay so."""
    raw: bytes = request.scope.get("raw_path") or request.url.path.encode()
    return raw.split(b"?", 1)[0].decode("latin-1")


# --- without a session ------------------------------------------------------------------------


def login_location(request: Request) -> str:
    """`/auth/login?next=…` for the request's own path and query, exactly as sent.

    The raw path keeps encoded slashes and the like encoded. Anything but a short, printable,
    local path (`auth.routes.safe_next`) returns to the start page instead.
    """
    target = raw_path(request)
    query: bytes = request.scope.get("query_string", b"")
    if query:
        target += "?" + query.decode("latin-1")
    if len(target) > MAX_NEXT or not _PRINTABLE.fullmatch(target):
        target = "/"
    return f"{LOGIN_PATH}?next={quote(safe_next(target), safe='')}"


async def _signed_in(request: Request, state: AppState) -> Principal | None:
    try:
        return await session_principal(request, state)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_401_UNAUTHORIZED:
            return None
        raise


# --- the documents --------------------------------------------------------------------------


def _contact(branding: Mapping[str, Any]) -> str | None:
    contact = branding.get("contact")
    name = contact.get("name") if isinstance(contact, Mapping) else None
    return name if isinstance(name, str) and name.strip() else None


def no_access_document(lang: Lang, *, contact: str | None, csrf_token: str) -> str:
    """The state "Kein Zugang" with the kit's texts and the sign-out form of the frame."""
    module = frame_texts(lang)["module"]
    title, text, todo = no_access_texts(lang, module=module, contact=contact)
    sign_out = shell_texts(lang)["sign_out"]
    return f"""<!doctype html>
<html lang="{lang}">
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta name="color-scheme" content="light dark">
    <link rel="icon" href="/favicon.svg" type="image/svg+xml">
    <title>{escape(title)} &ndash; {escape(module)}</title>
    <link rel="stylesheet" href="{ASSET_ROOT}/css/papaia-kit.css">
  </head>
  <body>
    <main id="pk-main" class="pk-state-page">
      <h1>{escape(title)}</h1>
      <p>{escape(text)}</p>
      <p>{escape(todo)}</p>
      <form method="post" action="/auth/logout">
        <input type="hidden" name="{CSRF_FIELD}" value="{escape(csrf_token)}">
        <button type="submit" class="pk-btn" data-pk-variant="secondary">{escape(sign_out)}</button>
      </form>
    </main>
  </body>
</html>
"""


@cache
def _content_template() -> Template:
    env = shell_environment()
    extend_environment(env)
    return env.from_string(_CONTENT)


def main_content(lang: Lang, *, reference: str | None = None) -> Markup:
    """What `#pk-main` holds: the mount point with the kit's loading state, or with a
    `reference` (the request's correlation id) the state "Nicht gefunden oder nicht erlaubt"."""
    return Markup(_content_template().render(pk_lang=lang, reference=reference))  # noqa: S704


def specimen_content(lang: Lang) -> Markup:
    """What `#pk-main` holds on the specimen page: the kit's reference content, whose sections
    the front end replaces where the workplace has components of its own, and the hidden element
    the front end's tree for them mounts on."""
    mount = Markup(f'<div id="{SPECIMEN_MOUNT_ID}" hidden></div>')  # noqa: S704
    return specimen_body(lang) + mount


def _catalog(state: AppState) -> dict[str, Any] | None:
    found = state.catalog.get() if state.catalog is not None else None
    return plain(found.data) if found is not None else None


async def document(request: Request, state: State, preferences: Preferences) -> Response:
    principal = await _signed_in(request, state)
    if principal is None:
        return RedirectResponse(
            login_location(request), status_code=status.HTTP_303_SEE_OTHER, headers=NO_STORE
        )
    current = await preferences.current(
        principal, accept_language=request.headers.get("accept-language")
    )
    if state.settings.user_role not in principal.roles:
        page = no_access_document(
            current.lang,
            contact=_contact(catalog_branding(state)),
            csrf_token=principal.csrf_token,
        )
        return HTMLResponse(page, status_code=status.HTTP_403_FORBIDDEN, headers=NO_STORE)

    lang = current.lang
    path = raw_path(request)
    own = _OWN_PATH.fullmatch(path) is not None
    admin = state.settings.admin_role in principal.roles
    mail = state.mail is not None
    found = match(path) if own else None
    if found is not None and not found.allowed(admin=admin, mail=mail):
        found = None
    if found is None:
        page_fields = not_found_input(lang)
        nav_current = path if own else "/"
        panel_current = None
        content = main_content(lang, reference=request_correlation_id(request))
        assets: dict[str, Any] = {"theme_sync": True}
        code = status.HTTP_404_NOT_FOUND
    else:
        page_fields = page_input(found, lang)
        # A page without its own row (a conversation, the profile) marks no row.
        nav_current = found.page.nav or path
        panel_current = found.panel_current
        content = main_content(lang)
        assets = state.web.shell_assets(theme_sync=True)
        code = status.HTTP_200_OK
    if found is not None and found.page.path == SPECIMEN_PATH:
        # Exactly the kit's panel: the reference images of a module with a panel compare it.
        shown_panel = specimen_panel(lang)
        content = specimen_content(lang)
    else:
        shown_panel = panel(
            await recent_rows(state.db.sessionmaker, principal.sub),
            current=panel_current,
            now=datetime.now(current.time_zone),
            texts=frame_texts(lang),
        )
    sidebar = request.cookies.get(SIDEBAR_COOKIE)
    data = shell_input(
        page_fields,
        nav_current=nav_current,
        lang=lang,
        language_setting=current.language_setting,
        theme=current.theme,
        sidebar=sidebar if sidebar in SIDEBARS else "pinned",
        csrf_token=principal.csrf_token,
        display_name=label(principal.name, label(principal.email or principal.sub, "-")),
        roles=principal.roles,
        admin=admin,
        catalog=_catalog(state),
        installation_name=state.settings.installation_name,
        mail=mail,
        panel=shown_panel,
        assets=assets,
    )
    return HTMLResponse(render(data, content), status_code=code, headers=NO_STORE)


# The route table's pages below a reserved prefix (the specimen page) are documents too.
for _page in PAGES:
    if is_reserved(_page.path):
        router.add_api_route(_page.path, document, methods=["GET", "HEAD"])
router.add_api_route("/{path:work_document}", document, methods=["GET", "HEAD"])
