#!/usr/bin/env python3
"""Test server of the workplace for the browser checks (pk-conform, pk-audit, the CSP check).

The checks open `/_kit/specimen` and the pages of `ui/pages.yaml` in a browser. This script runs
work-bff for them on 127.0.0.1 at the port given: SQLite in a temporary folder, the development
sign-in of one fixed person (the kit's reference person "Anna Beispiel"), fixed synthetic
conversations, one analysis, a preset written here, one of the person's own and one of an
add-on with a new version waiting, the kit's reference catalogue with its test branding, the front
end's build
(`npm run build`) under `/assets/` and the kit's files from the installed wheel. It writes a
Playwright storage state with the person's session for the checks' `--storage-state` and, with
`--pages`, the paths pk-audit opens: the pages of `ui/pages.yaml` that need no neighbouring
module, with their placeholders filled from the seeded data, one per line. The reference
catalogue names papaia Me, so `/settings` and `/profile` answer `308` to Me's pages and are left
out.

The pages of the person `admin` in `ui/pages.yaml` need WORK_ADMIN_ROLE, which the reference
person does not hold (with it, the frame would differ from the kit's reference images): they get
a session and a list of their own (`--admin-storage-state`, `--admin-pages`):

    npm run build
    uv run --frozen --project src/work-bff python scripts/serve-specimen.py 8411 \\
        --storage-state .pk/storage-state.json --pages .pk/pages.txt \\
        --admin-storage-state .pk/admin-storage-state.json --admin-pages .pk/admin-pages.txt

Every answer without a Content-Security-Policy or Referrer-Policy of its own gets the one nginx
in work-web adds in production, read from its template (`docker/nginx/default.conf.template`),
so the browser sees each page under the policy it is served with in the images.

scripts/browser-check.sh starts it so. For local checks only: whoever reaches the port acts as
that person.
"""

from __future__ import annotations

import argparse
import json
import re
import secrets
import shlex
import tempfile
import time
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import timedelta
from importlib.resources import files
from pathlib import Path
from typing import Any

import anyio
import uvicorn
import yaml
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.types import Message as ASGIMessage

from work_bff import trace_central, trace_debug
from work_bff.analysis.dataset import Limits, read_file
from work_bff.analysis.views import default_view
from work_bff.config import Settings
from work_bff.db import (
    Analysis,
    Conversation,
    ConversationProject,
    Message,
    Preset,
    PresetVersion,
    Project,
    ProjectFile,
    TraceDebugCentral,
    TraceDebugOwn,
    new_id,
    utcnow,
)
from work_bff.frame.routes import me_page
from work_bff.main import create_app
from work_bff.presets.model import PresetContent
from work_bff.state import AppState

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "src" / "work-web" / "dist"
PAGES = ROOT / "ui" / "pages.yaml"
NGINX = ROOT / "docker" / "nginx" / "default.conf.template"
HOST = "127.0.0.1"
# The test person of ui/pages.yaml who holds WORK_ADMIN_ROLE, and the preset of an add-on the
# administration shows with a new version waiting.
ADMIN_PERSON = "admin"
IMPORTED_PRESET = "paperless.invoice-check"
REFERENCE = files("papaia_kit") / "_data" / "contract" / "shell" / "inputs"
# The person's conversations by age: one in each of the panel's day groups.
CONVERSATIONS = (
    ("Angebot Musterfirma", timedelta(minutes=5)),
    ("Fragen zur Reisekostenabrechnung", timedelta(days=1)),
    ("Protokoll Teamrunde", timedelta(days=3)),
    ("Vorlage Kundenanschreiben", timedelta(days=30)),
)
# One question and answer in the newest conversation, the one `/c/{id}` shows.
TURN = (
    ("user", "Welche Positionen gehören in das Angebot an die Musterfirma?"),
    (
        "assistant",
        "Für das Angebot an die **Musterfirma** bieten sich an:\n\n"
        "| Position | Menge |\n| --- | --- |\n| Beratung | 3 Tage |\n| Schulung | 1 Tag |\n\n"
        "Die Preise ergänzen Sie aus der aktuellen Preisliste.",
    ),
)
# The analysis `/analyses/{id}` shows: a small synthetic table.
TABLE = (
    "Monat;Region;Umsatz\n"
    "Januar;Nord;12500\nJanuar;Süd;9800\n"
    "Februar;Nord;13100\nFebruar;Süd;10400\n"
    "März;Nord;14250\nMärz;Süd;11020\n"
)


def reference_input() -> dict[str, Any]:
    """The kit's reference shell input: catalogue, test branding and person."""
    data: dict[str, Any] = json.loads(
        (REFERENCE / "rs-anna-de-light.json").read_text(encoding="utf-8")
    )
    return data


def write_catalogue(folder: Path) -> Path:
    """The reference catalogue with its logo, where work-bff reads the platform's."""
    services = folder / "services.json"
    services.write_text(json.dumps(reference_input()["catalog"]), encoding="utf-8")
    (folder / "brand-logo").write_bytes((REFERENCE / "branding" / "logo.svg").read_bytes())
    return services


def write_presets(folder: Path, version: str, instructions: str) -> Path:
    """The presets file of the core with one preset of an add-on."""
    entry = {
        "id": IMPORTED_PRESET,
        "version": version,
        "source": {"type": "addon", "name": "papaia-paperless"},
        "title": {"de": "Rechnungen prüfen", "en": "Check invoices"},
        "description": {"de": "Prüft eingegangene Rechnungen."},
        "instructions": {"de": instructions},
        "tools": [],
    }
    path = folder / "presets.json"
    path.write_text(json.dumps({"schema_version": 1, "presets": [entry]}), encoding="utf-8")
    return path


def server_settings(folder: Path, port: int, manifest: Path) -> Settings:
    # Made up for this run: with it, the answer of TURN has its thumbs.
    ratings_secret = folder / "ratings-secret"
    ratings_secret.write_text(secrets.token_urlsafe(48), encoding="ascii")
    # With this one, the page offers to take the conversation out of debug of all.
    deletions_secret = folder / "deletions-secret"
    deletions_secret.write_text(secrets.token_urlsafe(48), encoding="ascii")
    person = reference_input()["person"]
    return Settings(
        secret_key=secrets.token_urlsafe(48),
        auth_mode="dev",
        dev_user_sub="specimen-anna",
        dev_user_name=person["display_name"],
        dev_user_email="anna@musterfirma.example",
        dev_user_roles=",".join(person["roles"]),
        database_url=f"sqlite+aiosqlite:///{folder / 'work.db'}",
        cookie_secure=False,
        public_url=f"http://{HOST}:{port}",
        web_manifest=str(manifest),
        mcp_directory_file=str(write_catalogue(folder)),
        presets_file=str(write_presets(folder, "1", "Prüfe Betrag und Datum jeder Rechnung.")),
        # No model service: the checked pages ask none.
        litellm_url="http://127.0.0.1:9",
        litellm_api_key="none",
        # For the page of the administration; no answer is written, so nothing is sent.
        traces_url="https://127.0.0.1:9",
        ratings_secret_file=str(ratings_secret),
        deletions_secret_file=str(deletions_secret),
    )


def analysis(owner: str) -> tuple[Conversation, Analysis]:
    """The analysis of TABLE with its conversation, as an upload creates them."""
    dataset = read_file(TABLE.encode(), Limits(), "de")
    title = "Umsatz nach Region"
    conversation = Conversation(id=new_id(), owner=owner, title=title)
    return conversation, Analysis(
        owner=owner,
        title=title,
        conversation_id=conversation.id,
        source_kind="upload",
        source_name="umsatz.csv",
        source_size=len(TABLE.encode()),
        source_info=dataset.info,
        columns=dataset.columns,
        row_count=len(dataset.rows),
        rows=dataset.rows,
        view=default_view(dataset.columns).model_dump(),
    )


def preset() -> tuple[Preset, PresetVersion]:
    """The preset `/presets/{id}` shows: an enabled one written in the workplace."""
    preset_id, version_id = new_id(), new_id()
    content = PresetContent(
        title={"de": "Angebot prüfen"},
        description={"de": "Prüft ein Angebot auf vollständige Positionen."},
        instructions={"de": "Prüfe das Angebot auf fehlende Positionen."},
        examples={"de": ["Ist das Angebot an die Musterfirma vollständig?"]},
    )
    row = Preset(id=preset_id, source_type="manual", state="enabled", current_version_id=version_id)
    version = PresetVersion(
        id=version_id, preset_id=preset_id, number=1, label="1", content=content.stored()
    )
    return row, version


def own_preset(owner: str) -> tuple[Preset, PresetVersion]:
    """The preset `/presets` lists and `/presets/{id}/edit` opens: one of the person's own."""
    preset_id, version_id = new_id(), new_id()
    content = PresetContent(
        title={"de": "Mein Wochenbericht"},
        description={"de": "Fasst die Woche in fünf Punkten zusammen."},
        instructions={"de": "Fasse die Woche in höchstens fünf Punkten zusammen."},
    )
    row = Preset(
        id=preset_id,
        owner=owner,
        source_type="manual",
        state="enabled",
        current_version_id=version_id,
    )
    version = PresetVersion(
        id=version_id, preset_id=preset_id, number=1, label="1", content=content.stored()
    )
    return row, version


def trace(state: AppState) -> dict[str, Any]:
    """The trace of an answer, as `work_bff.tracing` stores it; an answer without one has no
    thumbs."""
    return {
        "trace_id": secrets.token_hex(16),
        "trace_span_id": secrets.token_hex(8),
        "trace_started_ns": time.time_ns(),
        "trace_period": state.tracer.period,
    }


def debug(owner: str, conversation_id: str, period: int) -> list[Any]:
    """Debug of all conversations of the workplace, of all of the person's own and of the one
    `/c/{id}` shows, so that the checked pages carry every notice at once."""
    now = int(time.time())
    every = TraceDebugOwn(id=new_id(), owner=owner, period=period, expires_at=now + 24 * 3600)
    return [
        TraceDebugCentral(
            id=new_id(),
            reason="Antworten brechen bei vielen ab.",
            requested_by="specimen-admin",
            requested_by_name="Bea Beispiel",
            approved_by="specimen-confirm",
            approved_by_name="Carl Beispiel",
            approved_at=utcnow(),
            period=period,
            expires_at=now + 3 * 24 * 3600,
        ),
        every,
        TraceDebugOwn(
            id=new_id(),
            owner=owner,
            conversation_id=conversation_id,
            all_id=every.id,
            number="40718236",
            period=period,
            expires_at=every.expires_at,
        ),
    ]


async def seed(state: AppState, folder: Path) -> dict[str, str]:
    """The person's conversations and analysis, a project and the presets; returns the ids that
    fill the page paths."""
    owner = state.settings.dev_user_sub
    now = utcnow()
    conversations = [
        Conversation(
            id=new_id(), owner=owner, title=title, created_at=now - age, updated_at=now - age
        )
        for title, age in CONVERSATIONS
    ]
    newest = conversations[0]
    table_conversation, table = analysis(owner)
    offered, version = preset()
    own, own_version = own_preset(owner)
    project = Project(
        id=new_id(),
        owner=owner,
        name="Rechnungsprüfung",
        instructions="Prüfe Betrag, Datum und Steuersatz jeder Rechnung.",
    )
    async with state.db.sessionmaker() as db, db.begin():
        db.add_all([*conversations, table_conversation])
        await db.flush()
        db.add_all(
            Message(
                conversation_id=newest.id,
                position=position,
                role=role,
                content=content,
                created_at=newest.created_at,
                **(trace(state) if role == "assistant" else {}),
            )
            for position, (role, content) in enumerate(TURN)
        )
        db.add(table)
        db.add_all([offered, own, project])
        await db.flush()
        db.add_all([version, own_version])
        db.add(
            ProjectFile(
                id=new_id(),
                project_id=project.id,
                name="Prüfregeln.txt",
                media_type="text/plain",
                size=36,
                text_chars=36,
                text="Skonto nur bei Zahlung in 14 Tagen.\n",
                data=b"Skonto nur bei Zahlung in 14 Tagen.\n",
            )
        )
        # Not the newest conversation, whose page the fixtures compare.
        db.add(ConversationProject(conversation_id=conversations[1].id, project_id=project.id))
        central, every, here = debug(owner, newest.id, state.tracer.period)
        db.add_all([central, every])
        await db.flush()
        db.add(here)
        # Imported at start: enabled, so that the next version of its source waits.
        imported = await db.get_one(Preset, IMPORTED_PRESET)
        imported.state = "enabled"
    write_presets(folder, "2", "Prüfe Betrag, Datum und Steuersatz jeder Rechnung.")
    await state.presets.refresh()
    await trace_debug.restore(state.db.sessionmaker, state.tracer)
    await trace_central.restore(state.db.sessionmaker, state.tracer, state.catalog, state.settings)
    return {
        "/c/{id}": newest.id,
        "/analyses/{id}": table.id,
        "/projects/{id}": project.id,
        # Before the preset's own address: the placeholder is filled by the first prefix.
        "/presets/{id}/edit": own.id,
        "/presets/{id}": offered.id,
        "/admin/presets/{id}": IMPORTED_PRESET,
    }


async def session(state: AppState, *, admin: bool = False) -> str:
    """The cookie value of a new session of the reference person, or with `admin` of another
    who also holds the administration role."""
    settings = state.settings
    roles = [settings.user_role, *settings.dev_role_list]
    return await state.sessions.create(
        sub="specimen-admin" if admin else settings.dev_user_sub,
        name="Bea Beispiel" if admin else settings.dev_user_name,
        email="bea@musterfirma.example" if admin else settings.dev_user_email,
        roles=[*roles, settings.admin_role] if admin else roles,
        tokens=None,
    )


def audit_pages(
    ids: dict[str, str],
    pages: Path = PAGES,
    *,
    elsewhere: frozenset[str] = frozenset(),
    admin: bool = False,
) -> list[str]:
    """The paths of the pages that need no neighbouring module, placeholders filled from `ids`:
    those of the person `admin` with `admin`, all others without.

    `ids` maps a path prefix with its placeholder (`/c/{id}`) to the value; states without a
    path (no_access) and the paths in `elsewhere` (pages another module took over) are left out.
    """
    part = yaml.safe_load(pages.read_text(encoding="utf-8"))
    paths = []
    for page in part["pages"]:
        path = page.get("path")
        if path is None or page["needs_neighbours"] or path in elsewhere:
            continue
        if (page["person"] == ADMIN_PERSON) != admin:
            continue
        for prefix, value in ids.items():
            if path.startswith(prefix):
                path = value.join(path.split("{id}", 1))
        if "{" in path:
            raise ValueError(f"no value for the placeholder of {page['path']}")
        paths.append(path)
    return paths


def storage_state(name: str, value: str) -> dict[str, Any]:
    """A Playwright storage state that carries the session cookie for HOST."""
    cookie = {
        "name": name,
        "value": value,
        "domain": HOST,
        "path": "/",
        "expires": -1,
        "httpOnly": True,
        "secure": False,
        "sameSite": "Lax",
    }
    return {"cookies": [cookie], "origins": []}


async def write_file(path: Path, text: str) -> None:
    target = anyio.Path(path)
    await target.parent.mkdir(parents=True, exist_ok=True)
    await target.write_text(text, encoding="utf-8")


# --- the headers nginx adds in production ----------------------------------------------------


def nginx_maps(template: str) -> dict[str, list[tuple[str, str]]]:
    """The `map` blocks of an nginx configuration by the variable they set: their entries
    (pattern, value) in order, quotes removed."""
    maps: dict[str, list[tuple[str, str]]] = {}
    for variable, body in re.findall(r"^map \S+ (\$\w+) \{\n(.*?)^\}$", template, re.M | re.S):
        entries = []
        for line in body.splitlines():
            words = shlex.split(line, comments=True)
            if words:
                key, value = words
                entries.append((key, value.removesuffix(";")))
        maps[variable] = entries
    return maps


def nginx_value(entries: Sequence[tuple[str, str]], value: str) -> str:
    """What an nginx `map` with `entries` sets for `value`: an exact entry first, then the
    first regular expression that matches (its named groups filled into the result), else
    `default`."""
    for key, result in entries:
        if key == value and key != "default" and not key.startswith("~"):
            return result
    for key, result in entries:
        if not key.startswith("~"):
            continue
        flags = re.IGNORECASE if key.startswith("~*") else 0
        # PCRE's (?<name>...) is (?P<name>...) in Python.
        pattern = re.sub(r"\(\?<(\w+)>", r"(?P<\1>", key.removeprefix("~*").removeprefix("~"))
        found = re.search(pattern, value, flags)
        if found is not None:
            return _fill_groups(result, found)
    return dict(entries).get("default", "")


def _fill_groups(result: str, found: re.Match[str]) -> str:
    """`result` with the variables named like a group of `found` replaced by its text."""
    groups = found.groupdict()
    return re.sub(
        r"\$(\w+)",
        lambda name: (groups[name[1]] or "") if name[1] in groups else name[0],
        result,
    )


def nginx_headers(issuer: str, template: Path = NGINX) -> dict[str, str]:
    """The Content-Security-Policy and Referrer-Policy nginx in work-web adds to an answer that
    carries none (the maps `$work_csp` and `$work_referrer_policy` for an empty upstream
    header), with `$work_idp_origin` filled from `issuer` as nginx fills it from
    WORK_OIDC_ISSUER."""
    maps = nginx_maps(template.read_text(encoding="utf-8"))
    origin = nginx_value(maps["$work_idp_origin"], issuer)
    policy = nginx_value(maps["$work_csp"], "").replace("$work_idp_origin", origin)
    referrer = nginx_value(maps["$work_referrer_policy"], "")
    if not policy or not referrer or "$" in policy:
        raise ValueError(f"{template}: no document policy without upstream headers")
    return {"Content-Security-Policy": policy, "Referrer-Policy": referrer}


class NginxHeaders:
    """Adds `headers` to every answer that carries none of the same name, as nginx's
    `add_header` with those maps does: work-bff's own policy (the page after signing out, the
    logo) stands where it set one."""

    def __init__(self, app: ASGIApp, headers: Mapping[str, str]) -> None:
        self.app = app
        self.headers = [
            (name.lower().encode("latin-1"), value.encode("latin-1"))
            for name, value in headers.items()
        ]

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: ASGIMessage) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {bytes(name).lower() for name, _ in headers}
                missing = [(name, value) for name, value in self.headers if name not in present]
                message = {**message, "headers": [*headers, *missing]}
            await send(message)

        await self.app(scope, receive, send_with_headers)


def build_app(
    folder: Path,
    port: int,
    storage: Path,
    *,
    pages: Path | None = None,
    admin_storage: Path | None = None,
    admin_pages: Path | None = None,
    manifest: Path = DIST / ".vite" / "manifest.json",
    assets: Path = DIST / "assets",
) -> FastAPI:
    """work-bff with the seeded person; the storage state (and the page list) is written once
    it has started."""
    settings = server_settings(folder, port, manifest)
    app = create_app(settings)
    started = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with started(app):
            state: AppState = app.state.work
            ids = await seed(state, folder)
            if pages is not None:
                # Pages papaia Me took over are Me's: work-bff only answers 308 there.
                elsewhere = frozenset(
                    f"/{which}" for which in ("settings", "profile") if me_page(state, which)
                )
                paths = audit_pages(ids, elsewhere=elsewhere)
                await write_file(pages, "".join(f"{path}\n" for path in paths))
            if admin_pages is not None:
                paths = audit_pages(ids, admin=True)
                await write_file(admin_pages, "".join(f"{path}\n" for path in paths))
            if admin_storage is not None:
                name = state.settings.session_cookie_name
                data = storage_state(name, await session(state, admin=True))
                await write_file(admin_storage, json.dumps(data, indent=2) + "\n")
            data = storage_state(state.settings.session_cookie_name, await session(state))
            await write_file(storage, json.dumps(data, indent=2) + "\n")
            yield

    app.router.lifespan_context = lifespan
    # In the images nginx serves the build and adds the policy; here work-bff does.
    app.mount("/assets", StaticFiles(directory=assets), name="assets")
    app.add_middleware(NginxHeaders, headers=nginx_headers(settings.oidc_issuer))
    return app


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("port", type=int, help="the port on 127.0.0.1 (1024 to 65535)")
    parser.add_argument(
        "--storage-state",
        type=Path,
        default=ROOT / ".pk" / "storage-state.json",
        help="where to write the Playwright storage state",
    )
    parser.add_argument(
        "--pages",
        type=Path,
        help="where to write the paths of the pages for pk-audit, one per line",
    )
    parser.add_argument(
        "--admin-storage-state",
        type=Path,
        help="where to write the storage state of the person with the administration role",
    )
    parser.add_argument(
        "--admin-pages",
        type=Path,
        help="where to write the paths of the pages of that person, one per line",
    )
    args = parser.parse_args(argv)
    if not 1024 <= args.port <= 65535:
        parser.error("the port must be between 1024 and 65535")
    with tempfile.TemporaryDirectory(prefix="work-specimen-") as folder:
        app = build_app(
            Path(folder),
            args.port,
            args.storage_state,
            pages=args.pages,
            admin_storage=args.admin_storage_state,
            admin_pages=args.admin_pages,
        )
        uvicorn.run(app, host=HOST, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
