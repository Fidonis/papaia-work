"""Every document of the workplace comes from work-bff.

`GET` and `HEAD` of every path outside `api/`, `auth/`, `oauth/`, `_kit/` and `assets/`, and of
the route table's pages below `_kit/`, answer here; the router is included after all others, so
every other route wins:

- No session, or one the identity provider has ended: `303` to
  `/auth/login?next=<path and query>`, so the person returns to the page after signing in.
- A session without the workplace's role: the state "Kein Zugang" (403) with the kit's texts and
  a button to sign out. Nothing is stored for it; the sign-in still refuses people without the
  role, so such a session only exists when the role was taken away during it.
- Otherwise the front end's document: the markup of the single-page application, the tags of
  the build (`frame/assets.py`), the person's language and appearance. No inline script and no
  inline style, so the Content Security Policy keeps `script-src 'self'`.

The security headers (Content Security Policy, `Referrer-Policy`) of the documents come from
nginx in work-web; work-bff marks them `no-store`, as each belongs to one person.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from html import escape
from typing import Annotated, Any, Final
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from papaia_kit.ui.messages import no_access_texts
from papaia_kit.ui.shell import ASSET_ROOT, shell_texts
from starlette.convertors import Convertor, register_url_convertor

from work_bff.auth.deps import CSRF_FIELD, session_principal
from work_bff.auth.routes import safe_next
from work_bff.auth.sessions import Principal
from work_bff.frame.assets import WebAssets
from work_bff.frame.pages import PAGES
from work_bff.frame.preferences import FramePreferences, Preferences
from work_bff.frame.routes import catalog_branding
from work_bff.frame.texts import Lang, frame_texts
from work_bff.state import AppState, get_state

router = APIRouter(include_in_schema=False)
State = Annotated[AppState, Depends(get_state)]

# First path segments that never name a document: the API, sign-in, the OAuth client document,
# the kit's routes and files, the front end's built files.
RESERVED: Final = ("api", "auth", "oauth", "_kit", "assets")
LOGIN_PATH: Final = "/auth/login"
# A longer `next` falls back to the start page, so the redirect stays within header limits.
MAX_NEXT: Final = 2048
NO_STORE: Final = {"Cache-Control": "no-store"}
_PRINTABLE = re.compile(r"[\x21-\x7e]*")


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


# --- without a session ------------------------------------------------------------------------


def login_location(request: Request) -> str:
    """`/auth/login?next=…` for the request's own path and query, exactly as sent.

    The raw path keeps encoded slashes and the like encoded. Anything but a short, printable,
    local path (`auth.routes.safe_next`) returns to the start page instead.
    """
    raw: bytes = request.scope.get("raw_path") or request.url.path.encode()
    target = raw.split(b"?", 1)[0].decode("latin-1")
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


def app_document(assets: WebAssets, preferences: FramePreferences) -> str:
    """The single-page application's document with the build's tags (until the kit's frame)."""
    theme = preferences.theme
    data_theme = f' data-theme="{theme}"' if theme in ("light", "dark") else ""
    tags = "\n".join(f"    {tag}" for tag in assets.head_tags())
    return f"""<!doctype html>
<html lang="{preferences.lang}"{data_theme}>
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta name="color-scheme" content="light dark">
    <link rel="icon" href="/favicon.svg" type="image/svg+xml">
    <title>papaia Arbeitsplatz</title>
    <script src="/theme-init.js"></script>
{tags}
  </head>
  <body>
    <div id="root"></div>
  </body>
</html>
"""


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
    return HTMLResponse(app_document(state.web, current), headers=NO_STORE)


# The route table's pages below a reserved prefix (the specimen page) are documents too.
for _page in PAGES:
    if is_reserved(_page.path):
        router.add_api_route(_page.path, document, methods=["GET", "HEAD"])
router.add_api_route("/{path:work_document}", document, methods=["GET", "HEAD"])
