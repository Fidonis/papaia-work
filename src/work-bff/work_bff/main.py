"""Application factory."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Collection
from contextlib import asynccontextmanager
from functools import partial

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from papaia_kit.authz import KeyProvider
from papaia_kit.catalog import ServicesReader
from papaia_kit.halt import PlatformHalted
from papaia_kit.ui.prefs import JsonTransport, PreferencesClient

from work_bff import __version__, retention, trace_central, trace_debug, trace_deletions, trace_mode
from work_bff.api import (
    analyses,
    catalog_widgets,
    conversations,
    debug,
    files,
    frame,
    mail,
    mcp,
    mcp_admin,
    me,
    meta,
    telemetry,
    voice,
)
from work_bff.api import (
    own_presets as own_presets_api,
)
from work_bff.api import (
    presets as presets_api,
)
from work_bff.api import preview as preview_api
from work_bff.api import (
    projects as projects_api,
)
from work_bff.api import results as results_api
from work_bff.audit import WorkAudit
from work_bff.auth import routes as auth_routes
from work_bff.auth.keeper import SessionKeeper
from work_bff.auth.oidc import OIDCClient
from work_bff.auth.sessions import SessionStore
from work_bff.config import Settings, get_settings
from work_bff.correlation import CorrelationMiddleware
from work_bff.db import Database
from work_bff.engine.llm import LLMClient
from work_bff.engine.memory import PlatformMemory
from work_bff.engine.turns import TurnLocks, recover_interrupted
from work_bff.erasure.gate import ErasureGateMiddleware
from work_bff.error_handlers import install as install_error_handlers
from work_bff.files import store as file_store
from work_bff.files.extract import Extractor
from work_bff.files.index import Embeddings, Indexer
from work_bff.frame import documents
from work_bff.frame import routes as frame_routes
from work_bff.frame.assets import load_web_assets
from work_bff.frame.platform_prefs import TIMEOUT as PREFS_TIMEOUT
from work_bff.frame.platform_prefs import PlatformPreferences
from work_bff.frame.preferences import LocalPreferences
from work_bff.guard import make_guard
from work_bff.mail.service import MailService
from work_bff.mcp.net import Resolver
from work_bff.mcp.service import McpService
from work_bff.me import api as me_api
from work_bff.me.access import MeGate
from work_bff.presets.source import PresetSource
from work_bff.ratings import open_ratings
from work_bff.security import Crypto
from work_bff.state import AppState
from work_bff.tracing import OFF, open_tracer
from work_bff.widgets import WidgetService

logger = logging.getLogger("work_bff")


def create_app(
    settings: Settings | None = None,
    *,
    llm_transport: httpx.AsyncBaseTransport | None = None,
    oidc_transport: httpx.AsyncBaseTransport | None = None,
    mail_transport: httpx.AsyncBaseTransport | None = None,
    mcp_transport: httpx.AsyncBaseTransport | None = None,
    mcp_resolver: Resolver | None = None,
    exchange_transport: httpx.BaseTransport | None = None,
    me_keys: KeyProvider | None = None,
    prefs_transport: JsonTransport | None = None,
    extract_transport: httpx.AsyncBaseTransport | None = None,
    traces_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    """The application. `me_keys` replaces the realm keys of papaia Me's tokens and
    `prefs_transport` the calls to the core service prefs (tests)."""
    settings = settings or get_settings()
    logging.basicConfig(
        level=settings.log_level.upper(), format="%(levelname)s %(name)s %(message)s"
    )
    # One line per model request would bury the useful log lines.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    # At DEBUG the SQLite driver logs every statement with its values, the person's messages and
    # search terms among them.
    logging.getLogger("aiosqlite").setLevel(logging.INFO)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Before anything else: without the front end's files no document can be written.
        web = load_web_assets(settings)
        db = Database(settings.database_url)
        await db.migrate()
        # Files uploaded and never sent.
        await file_store.sweep(db.sessionmaker)
        extractor = Extractor(settings.extract_url, transport=extract_transport)
        if not extractor.configured:
            logger.info("WORK_EXTRACT_URL is not set: conversations take text files only")
        crypto = Crypto(settings.secret_key)
        audit = WorkAudit(settings, db.engine)
        await audit.start()
        halt = make_guard()
        poller = halt.start_polling() if halt.enabled else None
        llm = LLMClient(
            base_url=settings.litellm_url,
            api_key=settings.litellm_api_key,
            timeout=settings.llm_timeout,
            quiet_errors=bool(settings.traces_url),
            allowlist=settings.model_allowlist,
            default_model=settings.default_model,
            # An embedding model is never a model to talk to.
            not_chat=("papaia-embed", settings.embedding_model),
            cache_seconds=settings.models_cache_seconds,
            transport=llm_transport,
            names_file=settings.model_names_file,
        )
        # One reader of the platform catalogue for the MCP directory, the frame
        # and the four-eyes setting.
        catalog = (
            ServicesReader(settings.mcp_directory_file) if settings.mcp_directory_file else None
        )
        tracer = open_tracer(
            settings.traces_url,
            settings.traces_ca_file,
            settings.traces_secret_file,
            lambda: llm.configured,
            transport=traces_transport,
        )
        # Asked before content of debug is sent.
        tracer.kept = partial(trace_debug.kept, db.sessionmaker)
        tracer.halted = lambda: app.state.work.halt.halted()
        await trace_mode.restore(db.sessionmaker, tracer, settings)
        await trace_debug.restore(db.sessionmaker, tracer)
        await trace_central.restore(db.sessionmaker, tracer, catalog, settings)
        ratings = open_ratings(
            tracer,
            settings.traces_url,
            settings.traces_ca_file,
            settings.ratings_secret_file,
            transport=traces_transport,
        )

        async def wanted_traces(trace_ids: Collection[str]) -> Collection[str]:
            going_on = await trace_mode.adopt(db.sessionmaker, tracer, settings)
            if not going_on or tracer.mode == OFF:
                return ()
            return await trace_deletions.wanted(db.sessionmaker, trace_ids)

        if tracer.sender is not None:
            tracer.sender.wanted = wanted_traces
        if ratings is not None:
            ratings.wanted = wanted_traces
        deletions = await trace_deletions.open_deletions(
            db.sessionmaker,
            tracer,
            settings.traces_url,
            settings.traces_ca_file,
            settings.deletions_secret_file,
            transport=traces_transport,
        )
        recovered = await recover_interrupted(db.sessionmaker, tracer)
        if recovered:
            logger.info("marked %d interrupted answers as stopped", recovered)
        oidc = None
        if settings.auth_mode == "oidc":
            oidc = OIDCClient(
                issuer=settings.oidc_issuer,
                client_id=settings.oidc_client_id,
                client_secret=settings.oidc_client_secret,
                redirect_uri=settings.redirect_uri,
                scope=settings.oidc_scope,
                ca_file=settings.oidc_ca_file,
                transport=oidc_transport,
            )
        else:
            logger.warning(
                "WORK_AUTH_MODE=dev: everybody is signed in as %r without an identity provider. "
                "Never use this outside local development.",
                settings.dev_user_sub,
            )
        mail_service = None
        if settings.mail_enabled:
            mail_service = MailService(
                settings=settings, sessionmaker=db.sessionmaker, transport=mail_transport
            )
        else:
            logger.info("mail module off: WORK_MAIL_CREDENTIALS_KEY is not set")
        sessions = SessionStore(
            db.sessionmaker,
            crypto,
            max_age=settings.session_max_age,
            idle_timeout=settings.session_idle_timeout,
        )
        keeper = SessionKeeper(sessions, oidc) if oidc is not None else None
        mcp_service = McpService(
            settings=settings,
            sessionmaker=db.sessionmaker,
            sessions=sessions,
            keeper=keeper,
            oidc=oidc,
            transport=mcp_transport,
            resolver=mcp_resolver,
            exchange_transport=exchange_transport,
            catalog=catalog,
        )
        # A person's exchanged tokens and tool lists go with each session that ends.
        sessions.on_end(mcp_service.signed_out)
        await mcp_service.start()
        widget_service = WidgetService(mcp_service, catalog)
        sessions.on_end(widget_service.forget)
        erasure = None
        listener = None
        stop_watch = asyncio.Event()
        watch = None
        restored = False
        if settings.erasure_key_file:
            # Imported here: the kit's journal locks with fcntl (Linux).
            from work_bff.erasure.journal import WorkErasure

            async def stop_traces() -> None:
                nonlocal restored
                restored = True
                # Asked before the start was through: it is made up for below.
                if (work := getattr(app.state, "work", None)) is not None:
                    await trace_mode.stop(work)

            erasure = WorkErasure(
                settings,
                sessionmaker=db.sessionmaker,
                audit=audit,
                forget=mail_service.forget if mail_service is not None else None,
                stop_traces=stop_traces,
            )
            await erasure.open()
            watch = asyncio.create_task(erasure.watch(stop_watch))
            if settings.lifecycle_port:
                from work_bff.erasure.listener import LifecycleListener

                listener = LifecycleListener(
                    erasure,
                    host=settings.listen_host,
                    port=settings.lifecycle_port,
                    cert_file=settings.tls_cert_file or "",
                    key_file=settings.tls_key_file or "",
                    client_ca_file=settings.lifecycle_client_ca_file,
                )
                listener.start()
        else:
            logger.info("erasure journal off: WORK_ERASURE_KEY_FILE is not set")
        me_gate = None
        if settings.me_allowlist_file:
            me_gate = MeGate(
                settings, audit=audit, sessionmaker=db.sessionmaker, halt=halt, keys=me_keys
            )
        else:
            logger.info("module API for papaia Me off: WORK_ME_ALLOWLIST_FILE is not set")
        prefs = None
        if settings.prefs_url and mcp_service.exchange is not None:
            prefs = PlatformPreferences(
                client=PreferencesClient(
                    settings.prefs_url, transport=prefs_transport, timeout=PREFS_TIMEOUT
                ),
                exchange=mcp_service.exchange,
                sessions=sessions,
                keeper=keeper,
                audit=audit,
                sessionmaker=db.sessionmaker,
                fallback=LocalPreferences(db.sessionmaker, time_zone=settings.time_zone),
                azp=settings.oidc_client_id,
                cookie_domain=settings.cookie_domain,
            )
            # The values held for a session go with it.
            sessions.on_end(prefs.forget)
        else:
            logger.info("preferences in work-db: WORK_PREFS_URL is not set")
        presets = PresetSource(settings.presets_file, db.sessionmaker)
        await presets.refresh()
        embeddings = Embeddings(llm, settings=settings, catalog=catalog, halt=halt)
        indexer = Indexer(
            db.sessionmaker,
            embeddings,
            pseudonym=crypto.pseudonym,
            # Not while halted or behind the erasure journal: nothing is written then.
            may_write=lambda: (
                settings.file_search == "on"
                and not halt.halted()
                and (erasure is None or erasure.gate.background_allowed())
            ),
        )
        indexing = asyncio.create_task(indexer.watch())
        sweeper = None
        stop_sweep = asyncio.Event()
        if settings.retention_days:

            def may_delete() -> bool:
                # Not while stopping, halted or behind the erasure journal: a deletion then
                # would mark a restored database as replayed.
                return (
                    not stop_sweep.is_set()
                    and not halt.halted()
                    and (erasure is None or erasure.gate.background_allowed())
                )

            expire = partial(
                retention.expire,
                db.sessionmaker,
                days=settings.retention_days,
                erasure=erasure,
                audit=audit,
                may_go_on=may_delete,
            )
            sweeper = asyncio.create_task(retention.watch(expire, stop_sweep))
        app.state.work = AppState(
            settings=settings,
            db=db,
            crypto=crypto,
            sessions=sessions,
            llm=llm,
            oidc=oidc,
            turn_locks=TurnLocks(max_age=settings.llm_timeout + 60),
            audit=audit,
            halt=halt,
            web=web,
            extractor=extractor,
            presets=presets,
            embeddings=embeddings,
            indexer=indexer,
            keeper=keeper,
            mail=mail_service,
            mcp=mcp_service,
            widgets=widget_service,
            catalog=catalog,
            me=me_gate,
            erasure=erasure,
            prefs=prefs,
            memory=PlatformMemory(settings.memory_key_file, sessions, keeper, mcp_service.exchange),
            tracer=tracer,
            ratings=ratings,
            deletions=deletions,
        )
        if restored:
            await trace_mode.stop(app.state.work)
        watching = [
            asyncio.create_task(trace_debug.watch(app.state.work)),
            asyncio.create_task(trace_mode.watch(app.state.work)),
        ]
        if trace_central.usable(settings):
            # Also what ended while the workplace was down.
            await trace_central.tidy(app.state.work)
            watching.append(asyncio.create_task(trace_central.watch(app.state.work)))
        try:
            yield
        finally:
            for watcher in watching:
                watcher.cancel()
            await asyncio.gather(*watching, return_exceptions=True)
            # A file still being kept is left to the search server; its audit row is written
            # before the outbox closes.
            keeping = tuple(app.state.work.background)
            for task in keeping:
                task.cancel()
            await asyncio.gather(*keeping, return_exceptions=True)
            # The running step ends first: it writes to the journal, work-db and the outbox.
            # The indexer is cancelled rather than waited for: a request to the model may
            # hang, and what it stored batch by batch is gone on from.
            indexing.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await indexing
            stop_sweep.set()
            if sweeper is not None:
                await sweeper
            if listener is not None:
                listener.stop()
            stop_watch.set()
            if watch is not None:
                await watch
            if poller is not None:
                poller.stop()
            await audit.aclose()
            await mcp_service.aclose()
            await llm.aclose()
            await extractor.aclose()
            if mail_service is not None:
                await mail_service.aclose()
            if oidc is not None:
                await oidc.aclose()
            if ratings is not None:
                await ratings.aclose()
            if deletions is not None:
                await deletions.aclose()
            await tracer.aclose()
            await db.dispose()

    app = FastAPI(
        title="papaia-work BFF",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url="/api/v1/openapi.json",
    )
    # Inside the correlation id: a refusal of the start gate carries the request's id.
    app.add_middleware(ErasureGateMiddleware)
    app.add_middleware(CorrelationMiddleware)
    app.include_router(meta.router)
    app.include_router(me.router)
    app.include_router(catalog_widgets.router)
    app.include_router(auth_routes.router)
    app.include_router(conversations.router)
    app.include_router(files.router)
    app.include_router(results_api.router)
    app.include_router(voice.router)
    app.include_router(analyses.router)
    app.include_router(mail.router)
    app.include_router(mcp.router)
    app.include_router(mcp_admin.router)
    app.include_router(presets_api.router)
    app.include_router(own_presets_api.router)
    app.include_router(telemetry.router)
    app.include_router(debug.router)
    app.include_router(projects_api.router)
    app.include_router(preview_api.router)
    me_api.install(app)
    app.include_router(frame.router)
    app.include_router(frame_routes.router)
    # Last: every GET of a path no other route takes is a document.
    app.include_router(documents.router)
    install_error_handlers(app)

    @app.exception_handler(PlatformHalted)
    async def _halted(_request: Request, exc: PlatformHalted) -> JSONResponse:
        # The kit's envelope PK-HALT-001 (HTTP 503) with the request's correlation id.
        return JSONResponse(
            exc.envelope.to_dict(),
            status_code=exc.status,
            headers=exc.envelope.http_headers(),
            media_type="application/problem+json",
        )

    return app
