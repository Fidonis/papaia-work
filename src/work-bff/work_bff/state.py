"""Objects shared by all requests, created once at start-up."""

from __future__ import annotations

import asyncio
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from fastapi import Request
from papaia_kit.catalog import ServicesReader
from papaia_kit.halt import HaltGuard

from work_bff.audit import WorkAudit
from work_bff.auth.keeper import SessionKeeper
from work_bff.auth.oidc import OIDCClient
from work_bff.auth.sessions import SessionStore
from work_bff.config import Settings
from work_bff.db import Database
from work_bff.engine.llm import LLMClient
from work_bff.engine.memory import PlatformMemory
from work_bff.engine.turns import TurnLocks
from work_bff.files.extract import Extractor
from work_bff.files.index import Embeddings, Indexer
from work_bff.frame.assets import WebAssets
from work_bff.mail.service import MailService
from work_bff.mcp.service import McpService
from work_bff.me.access import MeGate
from work_bff.presets.source import PresetSource
from work_bff.ratings import RatingSender
from work_bff.security import Crypto
from work_bff.trace_deletions import DeletionSender
from work_bff.tracing import Tracer
from work_bff.widgets import WidgetService

if TYPE_CHECKING:
    # The journal imports the kit's erasure journal, which needs Linux.
    from work_bff.erasure.journal import WorkErasure
    from work_bff.frame.platform_prefs import PlatformPreferences


@dataclass(slots=True)
class AppState:
    settings: Settings
    db: Database
    crypto: Crypto
    sessions: SessionStore
    llm: LLMClient
    oidc: OIDCClient | None
    turn_locks: TurnLocks
    # The outbox of audit rows (papaia-kit) and the reader of the platform halt.
    audit: WorkAudit
    halt: HaltGuard
    # The front end's files every document links (the Vite manifest, or Vite's dev server).
    web: WebAssets
    # The extraction service of the core for the files of conversations.
    extractor: Extractor
    # Keeps the presets of work-db in step with the core's file (WORK_PRESETS_FILE).
    presets: PresetSource
    # Refreshes sessions with the identity provider; None with the dev sign-in.
    # The embedding model of the file search, and the worker that makes the vectors.
    embeddings: Embeddings
    indexer: Indexer
    keeper: SessionKeeper | None = None
    # None while the mail module is off (no WORK_MAIL_CREDENTIALS_KEY).
    mail: MailService | None = None
    # MCP servers of the installation and external servers (concept W2).
    mcp: McpService | None = None
    # The start page widgets of the platform catalogue, read through `mcp`.
    widgets: WidgetService | None = None
    # The platform catalogue (WORK_MCP_DIRECTORY_FILE) as the kit reads it: the MCP directory's
    # source and the branding of the frame; None without a catalogue path.
    catalog: ServicesReader | None = None
    # The module API for papaia Me; None while it is off (no WORK_ME_ALLOWLIST_FILE).
    me: MeGate | None = None
    # The erasure journal and its start gate; None while it is off (no WORK_ERASURE_KEY_FILE).
    erasure: WorkErasure | None = None
    # Language, appearance and time zone from the core service prefs; None while it is off
    # (no WORK_PREFS_URL): the frame keeps them in work-db.
    prefs: PlatformPreferences | None = None
    # The memory of the platform (WORK_MEMORY_KEY_FILE).
    memory: PlatformMemory | None = None
    # Starts the trace of each answer; does nothing without WORK_TRACES_URL.
    tracer: Tracer = field(default_factory=Tracer)
    # Passes the ratings of answers on; None without a receiver for them (WORK_RATINGS_SECRET_FILE).
    ratings: RatingSender | None = None
    # Deletes traces at the receiver; None without a secret for it (WORK_DELETIONS_SECRET_FILE).
    deletions: DeletionSender | None = None
    # Two ratings of one answer are stored and passed on in the same order.
    ratings_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # One change of its mode at a time (`work_bff.trace_mode`).
    trace_mode_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # One upload at a time takes its room in work-db (`files.store.add`).
    files_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # Uploads each person has in work (`api/files.py`).
    uploads: Counter[str] = field(default_factory=Counter)
    # One new preset of a person at a time is counted against their limit (`api/own_presets.py`).
    own_presets_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # Two new projects of one person do not both take the last place.
    projects_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # Recordings and parts of answers each person has in work (`api/voice.py`).
    dictations: Counter[str] = field(default_factory=Counter)
    readings: Counter[str] = field(default_factory=Counter)
    # The files each person is keeping among their own documents or taking out again, and the
    # tasks that keep one, which go on when the person leaves the page (`api/files.py`).
    keeping: dict[str, set[str]] = field(default_factory=dict)
    background: set[asyncio.Task[None]] = field(default_factory=set)


def get_state(request: Request) -> AppState:
    state: AppState = request.app.state.work
    return state
