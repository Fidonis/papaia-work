"""Routes the kit's frame expects of the workplace (kit `shell.md` §2, §4 and §7).

- `POST /_kit/sidebar`, `/_kit/appearance`, `/_kit/language`: the forms of the footer and the
  account menu, each with `pk_csrf`. The sidebar is a cookie of this browser (for
  `WORK_COOKIE_DOMAIN` when set); appearance and language go to the person's preferences, in
  the core service `prefs` when `WORK_PREFS_URL` is set (the answer then sets `pk_ui`). Each
  answers `303` to the page the form was sent from, when that page is one of the workplace,
  else to the start page.
- `GET /_kit/signed-out`: the page after signing out, for everyone (no session needed).
- `GET /_kit/brand/logo`: the installation's logo next to the platform catalogue.
- `GET /_kit/<kit version>/{css,js,fonts,icons}/<name>`: the kit's files, for local
  development and the browser checks; in the images nginx in work-web serves them.
- `GET /me`: "Mein Bereich" of the account menu where no platform catalogue names papaia Me.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Annotated, Final
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from papaia_kit import ui_dist_dir
from papaia_kit.ui.edge import MAX_LOGO_BYTES as EDGE_LOGO_BYTES
from papaia_kit.ui.edge import EdgePageError, csp_style_source, fill_edge_page
from papaia_kit.ui.prefs import COOKIE_NAME as UI_COOKIE
from papaia_kit.ui.prefs import SIDEBAR_COOKIE, return_target, sidebar_set_cookie
from papaia_kit.ui.shell import ASSET_ROOT, LOGO_PATH

from work_bff.auth.deps import FORM_REFUSED, FormPost, form_principal
from work_bff.config import Settings
from work_bff.errors import WorkError
from work_bff.frame.preferences import APPEARANCES, LANGUAGE_SETTINGS, Preferences, page_language
from work_bff.frame.texts import Lang
from work_bff.state import AppState, get_state

logger = logging.getLogger(__name__)
router = APIRouter(include_in_schema=False)
State = Annotated[AppState, Depends(get_state)]

SIDEBARS: Final = ("pinned", "collapsed")
SIGNED_OUT_PATH: Final = "/_kit/signed-out"
# The file the core puts next to services.json; its digest is the catalogue's logo_sha256.
LOGO_FILE: Final = "brand-logo"
MAX_LOGO_BYTES: Final = 512 * 1024
LOGO_CSP: Final = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
IMMUTABLE: Final = "public, max-age=31536000, immutable"

# The folders of the kit's dist directory a page loads, and the file types in each.
_DIST_TYPES: Final = {
    "css": {".css": "text/css"},
    "js": {".js": "text/javascript"},
    "fonts": {".woff2": "font/woff2"},
    "icons": {".svg": "image/svg+xml"},
}
_MAX_REFERER = 2048
_UNSAFE_URL = re.compile(r"[\x00-\x20\x7f\\]")
_PNG = b"\x89PNG\r\n\x1a\n"
_SVG_START = re.compile(rb"^\s*(?:<\?xml[^>]{0,200}\?>\s*)?(?:<!--.{0,500}?-->\s*)*<svg[\s>]", re.S)
_SVG_ACTIVE = re.compile(rb"<script|<foreignObject|javascript:|\son[a-z]+\s*=", re.IGNORECASE)

SidebarForm = Annotated[FormPost, Depends(form_principal("sidebar"))]
AppearanceForm = Annotated[FormPost, Depends(form_principal("appearance"))]
LanguageForm = Annotated[FormPost, Depends(form_principal("language"))]


# --- the 303 back ---------------------------------------------------------------------------


def back_target(referer: str | None, public_url: str) -> str:
    """The local path of `referer` when it is a page of the workplace's origin, else `/`.

    Never another origin: no `//host`, no other host or scheme, no backslash. Over HTTPS the
    kit decides (`return_target`); plain HTTP, which the kit refuses as an origin, only runs in
    development and gets the same rules here.
    """
    own = urlsplit(public_url)
    try:
        if own.scheme == "https":
            return return_target(referer, origin=f"{own.scheme}://{own.netloc}")
        if not referer or len(referer) > _MAX_REFERER or _UNSAFE_URL.search(referer):
            return "/"
        parts = urlsplit(referer)
    except ValueError:  # a host the parser refuses, such as an open IPv6 bracket
        return "/"
    if parts.scheme != own.scheme or parts.netloc.lower() != own.netloc.lower():
        return "/"
    path = parts.path or "/"
    if not path.startswith("/") or path.startswith("//"):
        return "/"
    return f"{path}?{parts.query}" if parts.query else path


def _drop_host_cookie(
    response: Response, settings: Settings, name: str, *, secure: bool, httponly: bool
) -> None:
    """Remove the frame cookie `name` kept for the workplace's own host only.

    A cookie without `Domain` is another one than the shared cookie of `WORK_COOKIE_DOMAIN`: the
    browser sends both, and one from before the setting could hide the shared one (kit shell.md
    §7). It goes into the answer ahead of the shared cookie; without the setting the workplace's
    cookie is host-only itself and nothing is removed."""
    if settings.cookie_domain is not None:
        response.delete_cookie(name, path="/", secure=secure, httponly=httponly, samesite="lax")


def add_ui_cookie(response: Response, settings: Settings, set_cookie: str) -> None:
    """`pk_ui` after a write to `prefs`; `set_cookie` is the kit's `Set-Cookie` value, always
    `Secure` and readable by scripts."""
    _drop_host_cookie(response, settings, UI_COOKIE, secure=True, httponly=False)
    response.headers.append("set-cookie", set_cookie)


def _back(request: Request, state: AppState, set_cookie: str | None = None) -> Response:
    target = back_target(request.headers.get("referer"), state.settings.public_url)
    response = RedirectResponse(target, status_code=status.HTTP_303_SEE_OTHER)
    if set_cookie:
        add_ui_cookie(response, state.settings, set_cookie)
    return response


def _choice[T: str](post: FormPost, name: str, allowed: tuple[T, ...]) -> T:
    value = post.values.get(name)
    for option in allowed:
        if value == option:
            return option
    raise WorkError(FORM_REFUSED, internal=f"form:{name}", detail="value not offered")


# --- the forms of the footer and the account menu -------------------------------------------


@router.post("/_kit/sidebar")
async def sidebar(request: Request, state: State, post: SidebarForm) -> Response:
    value = _choice(post, "sidebar", SIDEBARS)
    response = _back(request, state)
    settings = state.settings
    _drop_host_cookie(
        response, settings, SIDEBAR_COOKIE, secure=settings.cookie_secure, httponly=True
    )
    # For the domain of pk_ui, so every module below it opens the sidebar the same way.
    response.headers.append(
        "set-cookie",
        sidebar_set_cookie(value, domain=settings.cookie_domain, secure=settings.cookie_secure),
    )
    return response


@router.post("/_kit/appearance")
async def appearance(
    request: Request, state: State, preferences: Preferences, post: AppearanceForm
) -> Response:
    value = _choice(post, "appearance", APPEARANCES)
    return _back(request, state, await preferences.set_appearance(post.principal, value))


@router.post("/_kit/language")
async def language(
    request: Request, state: State, preferences: Preferences, post: LanguageForm
) -> Response:
    value = _choice(post, "language", LANGUAGE_SETTINGS)
    return _back(request, state, await preferences.set_language(post.principal, value))


# --- branding: logo and the page after signing out ------------------------------------------


@dataclass(frozen=True, slots=True)
class Logo:
    data: bytes
    media_type: str
    digest: str


def _logo_type(data: bytes) -> str | None:
    if data.startswith(_PNG):
        return "image/png"
    if _SVG_START.match(data) and not _SVG_ACTIVE.search(data):
        return "image/svg+xml"
    return None


# papaia Me's pages that take over `/settings` (the workplace's group page) and `/profile`.
ME_PAGES: Final = {
    "settings": "/groups/papaia-work",
    "profile": "/account",
    "memory": "/memory",
}


def me_page(state: AppState, which: str) -> str | None:
    """papaia Me's page for the workplace's settings (`settings`), the profile (`profile`) or the
    memory of the platform (`memory`),
    when the platform catalogue names papaia Me (`ui[]` entry `me`); None otherwise."""
    catalog = state.catalog.get() if state.catalog is not None else None
    surface = catalog.surface("me") if catalog is not None else None
    if surface is None:
        return None
    return surface.public_url.rstrip("/") + ME_PAGES[which]


def catalog_branding(state: AppState) -> dict[str, object]:
    """`branding` of the platform catalogue (name, suffix, logo digest, contact), or empty."""
    catalog = state.catalog.get() if state.catalog is not None else None
    branding = catalog.branding if catalog is not None else None
    return dict(branding) if branding else {}


def brand_logo(state: AppState) -> Logo | None:
    """`brand-logo` next to the catalogue, only while its SHA-256 is the catalogue's
    `branding.logo_sha256`: at most 512 KiB, PNG or SVG without script."""
    if state.catalog is None:
        return None
    digest = catalog_branding(state).get("logo_sha256")
    if not isinstance(digest, str) or not digest:
        return None
    path = state.catalog.path.parent / LOGO_FILE
    try:
        with path.open("rb") as handle:
            data = handle.read(MAX_LOGO_BYTES + 1)
    except OSError:
        logger.info("brand logo %s not readable", path)
        return None
    media_type = _logo_type(data)
    if len(data) > MAX_LOGO_BYTES or hashlib.sha256(data).hexdigest() != digest.lower():
        logger.info("brand logo %s: size or digest does not match the catalogue", path)
        return None
    if media_type is None:
        logger.info("brand logo %s: neither PNG nor SVG without script", path)
        return None
    return Logo(data, media_type, digest)


@router.get(LOGO_PATH)
def logo(request: Request, state: State) -> Response:
    found = brand_logo(state)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    # The shell links the logo with ?v=<digest>: under that address the bytes never change.
    current = request.query_params.get("v") == found.digest
    return Response(
        found.data,
        media_type=found.media_type,
        headers={
            # A logo is shown, never run: nothing in an SVG opened on its own gets to execute.
            "Content-Security-Policy": LOGO_CSP,
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": IMMUTABLE if current else "no-cache",
        },
    )


@cache
def _signed_out_template(lang: Lang) -> str:
    return (ui_dist_dir() / f"signed-out.{lang}.html").read_text(encoding="utf-8")


def signed_out_page(state: AppState, lang: Lang) -> str:
    """The kit's page with the installation's name and, where it fits, its logo."""
    template = _signed_out_template(lang)
    name = catalog_branding(state).get("name")
    found = brand_logo(state)
    embedded = found.data if found is not None and len(found.data) <= EDGE_LOGO_BYTES else None
    try:
        return fill_edge_page(
            template,
            name=name if isinstance(name, str) and name else state.settings.installation_name,
            logo=embedded,
        )
    except EdgePageError as exc:
        logger.warning("signed-out page without the catalogue's branding: %s", exc)
        return fill_edge_page(template, name=state.settings.installation_name)


@router.get(SIGNED_OUT_PATH)
def signed_out(request: Request, state: State) -> HTMLResponse:
    page = signed_out_page(state, page_language(request.headers.get("accept-language")))
    policy = (
        f"default-src 'none'; style-src {csp_style_source(page)}; img-src data:; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    )
    return HTMLResponse(
        page,
        headers={
            "Content-Security-Policy": policy,
            "Cache-Control": "no-store",
            "Vary": "Accept-Language",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
        },
    )


# --- the kit's files ------------------------------------------------------------------------


@cache
def dist_files() -> dict[tuple[str, str], tuple[Path, str]]:
    """Every file a page may load from the kit's dist directory, with its media type."""
    root = ui_dist_dir()
    found: dict[tuple[str, str], tuple[Path, str]] = {}
    for folder, types in _DIST_TYPES.items():
        for path in sorted((root / folder).iterdir()):
            media_type = types.get(path.suffix)
            if media_type is not None and path.is_file() and not path.name.startswith("."):
                found[(folder, path.name)] = (path, media_type)
    return found


@router.get(ASSET_ROOT + "/{folder}/{name}")
def kit_file(folder: str, name: str) -> Response:
    found = dist_files().get((folder, name))
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    path, media_type = found
    # The path names the kit's version: the bytes never change under it.
    return Response(
        path.read_bytes(),
        media_type=media_type,
        headers={"Cache-Control": IMMUTABLE, "X-Content-Type-Options": "nosniff"},
    )


# --- links of the account menu --------------------------------------------------------------


@router.get("/me")
async def my_area(state: State) -> Response:
    """papaia Me (`WORK_ME_URL`), else the workplace's own settings."""
    target = state.settings.me_url or "/settings"
    return RedirectResponse(target, status_code=status.HTTP_303_SEE_OTHER)
