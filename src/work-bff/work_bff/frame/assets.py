"""The front end's files a document links: from the Vite manifest, or from Vite's dev server.

The build (`build.manifest: true` in `src/work-web/vite.config.ts`) writes `.vite/manifest.json`.
Its entry `src/main.tsx` names the module script (`file`), its stylesheets (`css`) and the
chunks it imports (`imports`): those are linked as `modulepreload`, and their stylesheets come
before the entry's own, as in the document Vite would write. The manifest is read once at
start-up (`WORK_WEB_MANIFEST`); every name must be a file directly below `assets/`, so a
document links nothing else.

With `WORK_WEB_DEV_URL` the document loads Vite's client, the React refresh preamble (a file,
`src/dev-preamble.ts`, never an inline script) and the entry from the dev server instead.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from html import escape
from pathlib import Path
from typing import Any, Final

from work_bff.config import Settings

logger = logging.getLogger(__name__)

ENTRY: Final = "src/main.tsx"
DEV_SCRIPTS: Final = ("/@vite/client", "/src/dev-preamble.ts", "/src/main.tsx")
MAX_MANIFEST_BYTES: Final = 1024 * 1024
# The kit's frame writes at most four stylesheets and four scripts of a module into its head.
MAX_SHELL_ASSETS: Final = 4
_ASSET_NAME = re.compile(r"assets/(?!\.)[A-Za-z0-9._-]+")


class ManifestError(ValueError):
    """The manifest cannot be read, lacks the entry or names a file outside `assets/`."""


@dataclass(frozen=True, slots=True)
class WebAssets:
    """The paths a document links: stylesheets, preloaded modules and module scripts."""

    styles: tuple[str, ...]
    preloads: tuple[str, ...]
    scripts: tuple[str, ...]
    dev: bool = False

    def head_tags(self) -> list[str]:
        """The tags for the document's head, in order. The paths are checked; escaped anyway."""
        tags = [f'<link rel="stylesheet" href="{escape(path)}">' for path in self.styles]
        tags += [f'<link rel="modulepreload" href="{escape(path)}">' for path in self.preloads]
        tags += [f'<script type="module" src="{escape(path)}"></script>' for path in self.scripts]
        return tags

    def shell_assets(self, *, theme_sync: bool) -> dict[str, Any]:
        """The field `assets` of a `papaia.shell-input/1`, written by the kit after its own tags.

        The kit's head has no place for `modulepreload`; the browser still finds the imported
        chunks through the entry. The pages put the conversation beside a view into the kit's
        side panel, so the kit's side-panel.js comes with them.
        """
        return {
            "styles": list(self.styles),
            "scripts": list(self.scripts),
            "theme_sync": theme_sync,
            "side_panel": True,
        }


DEV_ASSETS: Final = WebAssets(styles=(), preloads=(), scripts=DEV_SCRIPTS, dev=True)


def _shown(value: object) -> str:
    text = repr(value)
    return text if len(text) <= 80 else text[:77] + "..."


def _chunk(manifest: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    chunk = manifest.get(key)
    if not isinstance(chunk, dict):
        raise ManifestError(f"no chunk {_shown(key)}")
    return chunk


def _names(chunk: Mapping[str, Any], field: str, key: str) -> list[str]:
    names = chunk.get(field, [])
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        raise ManifestError(f"{_shown(key)}: {field} is not a list of names")
    return names


def _path(name: object, key: str, suffix: str) -> str:
    if not isinstance(name, str) or not _ASSET_NAME.fullmatch(name) or not name.endswith(suffix):
        raise ManifestError(f"{_shown(key)}: {_shown(name)} is not a {suffix} file below assets/")
    return f"/{name}"


def parse_manifest(data: bytes, *, entry: str = ENTRY) -> WebAssets:
    """The tags of `entry` from the bytes of a Vite manifest."""
    if len(data) > MAX_MANIFEST_BYTES:
        raise ManifestError(f"larger than {MAX_MANIFEST_BYTES} bytes")
    try:
        manifest = json.loads(data)
    except ValueError as exc:  # also UnicodeDecodeError
        raise ManifestError("not JSON") from exc
    if not isinstance(manifest, dict):
        raise ManifestError("not a JSON object")
    root = _chunk(manifest, entry)
    if root.get("isEntry") is not True:
        raise ManifestError(f"{_shown(entry)} is not an entry")

    styles: list[str] = []
    preloads: list[str] = []
    visited = {entry}

    def walk(key: str, chunk: Mapping[str, Any]) -> None:
        # Depth first: what a chunk imports comes before the chunk's own stylesheets.
        for name in _names(chunk, "imports", key):
            if name in visited:
                continue
            visited.add(name)
            imported = _chunk(manifest, name)
            walk(name, imported)
            preloads.append(_path(imported.get("file"), name, ".js"))
        for name in _names(chunk, "css", key):
            path = _path(name, key, ".css")
            if path not in styles:
                styles.append(path)

    walk(entry, root)
    script = _path(root.get("file"), entry, ".js")
    if len(styles) > MAX_SHELL_ASSETS:
        raise ManifestError(
            f"{len(styles)} stylesheets; the kit's frame links at most {MAX_SHELL_ASSETS}"
        )
    return WebAssets(styles=tuple(styles), preloads=tuple(preloads), scripts=(script,))


def load_web_assets(settings: Settings) -> WebAssets:
    """The front end's files for every document, once at start-up; refuses to start without."""
    if settings.web_dev_url:
        logger.warning(
            "WORK_WEB_DEV_URL=%s: documents load the front end from Vite's dev server. "
            "Never use this outside local development.",
            settings.web_dev_url,
        )
        return DEV_ASSETS
    if not settings.web_manifest:
        raise ManifestError(
            "WORK_WEB_MANIFEST is required: the Vite manifest of work-web's build "
            "(dist/.vite/manifest.json), or WORK_WEB_DEV_URL while developing with Vite"
        )
    path = Path(settings.web_manifest)
    try:
        with path.open("rb") as handle:
            data = handle.read(MAX_MANIFEST_BYTES + 1)
    except OSError as exc:
        raise ManifestError(f"WORK_WEB_MANIFEST {path}: {exc.strerror or exc}") from None
    try:
        assets = parse_manifest(data)
    except ManifestError as exc:
        raise ManifestError(f"WORK_WEB_MANIFEST {path}: {exc}") from None
    logger.info("front end %s from %s", assets.scripts[0], path)
    return assets
