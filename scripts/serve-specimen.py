#!/usr/bin/env python3
"""Test server of the workplace for the kit's browser checks (pk-conform, pk-audit).

The checks open `/_kit/specimen` and the pages of `ui/pages.yaml` in a browser. This script runs
work-bff for them on 127.0.0.1 at the port given: SQLite in a temporary folder, the development
sign-in of one fixed person (the kit's reference person "Anna Beispiel"), fixed synthetic
conversations, the kit's reference catalogue with its test branding, the front end's build
(`npm run build`) under `/assets/` and the kit's files from the installed wheel. It writes a
Playwright storage state with the person's session for the checks' `--storage-state`:

    npm run build
    uv run --frozen --project src/work-bff python scripts/serve-specimen.py 8411 \\
        --storage-state .pk/storage-state.json

For local checks only: whoever reaches the port acts as that person.
"""

from __future__ import annotations

import argparse
import json
import secrets
import tempfile
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import timedelta
from importlib.resources import files
from pathlib import Path
from typing import Any

import anyio
import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from work_bff.config import Settings
from work_bff.db import Conversation, utcnow
from work_bff.main import create_app
from work_bff.state import AppState

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "src" / "work-web" / "dist"
HOST = "127.0.0.1"
REFERENCE = files("papaia_kit") / "_data" / "contract" / "shell" / "inputs"
# The person's conversations by age: one in each of the panel's day groups.
CONVERSATIONS = (
    ("Angebot Musterfirma", timedelta(minutes=5)),
    ("Fragen zur Reisekostenabrechnung", timedelta(days=1)),
    ("Protokoll Teamrunde", timedelta(days=3)),
    ("Vorlage Kundenanschreiben", timedelta(days=30)),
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


def server_settings(folder: Path, port: int, manifest: Path) -> Settings:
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
        # No model service: the checked pages ask none.
        litellm_url="http://127.0.0.1:9",
        litellm_api_key="none",
    )


async def seed(state: AppState) -> str:
    """The person's conversations; returns the cookie value of a new session of the person."""
    settings = state.settings
    now = utcnow()
    async with state.db.sessionmaker() as db, db.begin():
        for title, age in CONVERSATIONS:
            db.add(
                Conversation(
                    owner=settings.dev_user_sub,
                    title=title,
                    created_at=now - age,
                    updated_at=now - age,
                )
            )
    return await state.sessions.create(
        sub=settings.dev_user_sub,
        name=settings.dev_user_name,
        email=settings.dev_user_email,
        roles=[settings.user_role, *settings.dev_role_list],
        tokens=None,
    )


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


def build_app(
    folder: Path,
    port: int,
    storage: Path,
    *,
    manifest: Path = DIST / ".vite" / "manifest.json",
    assets: Path = DIST / "assets",
) -> FastAPI:
    """work-bff with the seeded person; the storage state is written once it has started."""
    app = create_app(server_settings(folder, port, manifest))
    started = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with started(app):
            state: AppState = app.state.work
            cookie = await seed(state)
            data = storage_state(state.settings.session_cookie_name, cookie)
            target = anyio.Path(storage)
            await target.parent.mkdir(parents=True, exist_ok=True)
            await target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            yield

    app.router.lifespan_context = lifespan
    # In the images nginx serves the build; here work-bff does.
    app.mount("/assets", StaticFiles(directory=assets), name="assets")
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
    args = parser.parse_args(argv)
    if not 1024 <= args.port <= 65535:
        parser.error("the port must be between 1024 and 65535")
    with tempfile.TemporaryDirectory(prefix="work-specimen-") as folder:
        app = build_app(Path(folder), args.port, args.storage_state)
        uvicorn.run(app, host=HOST, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
