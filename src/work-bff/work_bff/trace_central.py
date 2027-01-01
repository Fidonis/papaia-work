"""Debug for all conversations of the workplace: a release of the traces (`work_bff.tracing`) an
administrator asks for with a reason.

Who releases it follows `approvals.four_eyes`, the one four-eyes setting of the platform, through
papaia-kit: while it is on, always in the security profile `kritis`, and whenever it cannot be read,
a second person with the role WORK_CONFIRM_ROLE. While it is off the administrator alone, which the
audit row marks. What one person released alone ends once the setting is on.

It ends by hand, after 7 days (3 when the workplace was just installed), or with a change of the
trace mode; `off` allows none. Only answers that begin after the release belong to it.

**Not in use yet**: see `NOTICE_SHOWN`.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import timedelta
from functools import partial
from typing import Literal

from fastapi import HTTPException, status
from papaia_kit.authz import Effect
from papaia_kit.catalog import Catalog, ServicesReader, four_eyes_required, review_decision
from papaia_kit.correlation import new_correlation_id
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff import tracing
from work_bff.audit import WRITER, operation_event, service_event
from work_bff.auth.sessions import Principal
from work_bff.config import Settings
from work_bff.db import TraceDebugCentral, as_utc, new_id
from work_bff.errors import Target, WorkError
from work_bff.guard import Acting, acting_as, require_effect
from work_bff.migrations.model import schema_version
from work_bff.state import AppState
from work_bff.tracing import Release, Tracer

logger = logging.getLogger(__name__)

# The workplace does not yet tell everybody in it that debug is on, and without that it must not
# run: it has no API, no page and no effect, also where work-db holds a release. Not a setting, so
# that no installation switches it on by itself; the change that adds the notice sets it to True.
NOTICE_SHOWN: bool = False

LASTS = timedelta(days=7)
# How long the workplace counts as just installed, and how long debug lasts that begins then.
INSTALLATION = timedelta(days=3)
# Room for a receiver whose clock is behind: it takes no end beyond 7 days.
RESERVE_SECONDS = 60
WATCH_SECONDS = 30.0

# A request nobody decides on lapses; the reason is forgotten so long after the end.
OPEN = timedelta(days=7)
REASON_KEPT = timedelta(days=90)

Ended = Literal["declined", "lapsed", "hand", "expired", "four_eyes", "unreadable", "mode"]


@dataclass(frozen=True, slots=True)
class Rights:
    """What a person may do here by their roles."""

    request: bool
    approve: bool

    @property
    def any(self) -> bool:
        return self.request or self.approve


def delivered(settings: Settings) -> bool:
    """Whether an installation could have it: one with a receiver, once the notice exists."""
    return NOTICE_SHOWN and bool(settings.traces_url)


def has_role(settings: Settings) -> bool:
    """The second person has a role of their own. Otherwise every administrator, or everybody, could
    be one, and there is no central debug."""
    role = settings.confirm_role.strip()
    return bool(role) and role not in (settings.admin_role, settings.user_role)


def usable(settings: Settings) -> bool:
    return delivered(settings) and has_role(settings)


def rights(state: AppState, principal: Principal) -> Rights:
    """None at all while there is no central debug."""
    there = usable(state.settings)
    return Rights(
        request=there and state.settings.admin_role in principal.roles,
        approve=there and state.settings.confirm_role in principal.roles,
    )


# --- the setting of the platform ---------------------------------------------------------------


def _valid(reader: ServicesReader | None, *, now: bool) -> Catalog | None:
    """The platform catalogue as the file says it. The reader goes on with the last valid one when
    the file cannot be used; whose approval counts is not decided by that. `now`: looks at the file,
    otherwise at most every 30 s."""
    if reader is None:
        return None
    catalog = reader.refresh() if now else reader.get()
    return catalog if reader.status.ok else None


def four_eyes(reader: ServicesReader | None, *, now: bool = False) -> bool:
    return four_eyes_required(_valid(reader, now=now))


# --- the release in effect ---------------------------------------------------------------------


def _hold(
    tracer: Tracer, reader: ServicesReader | None, row: TraceDebugCentral, settings: Settings
) -> None:
    if row.expires_at is None:
        return

    def four_eyes_on(*, now: bool) -> str:
        catalog = _valid(reader, now=now)
        if catalog is None:
            return "unreadable"
        return "four_eyes" if four_eyes_required(catalog) else ""

    release = Release(
        row.id,
        "central",
        row.expires_at,
        # As it was released, and never more than the setting allows now.
        "personal" if row.max_class == settings.central_max_class == "personal" else "internal",
        # Asked for each span, from what was read within 30 s, and anew before content is sent.
        against=partial(four_eyes_on, now=False) if row.self_approved else str,
        against_now=partial(four_eyes_on, now=True) if row.self_approved else str,
    )
    tracer.releases[row.id] = release


def standing(tracer: Tracer) -> Release | None:
    for release in list(tracer.releases.values()):
        if release.scope == "central" and tracer.standing(release.id) is not None:
            return release
    return None


async def _pending(db: AsyncSession) -> TraceDebugCentral | None:
    """The request that waits or the release that has not ended; there is one at most."""
    query = select(TraceDebugCentral).where(TraceDebugCentral.ended_at.is_(None))
    found: TraceDebugCentral | None = await db.scalar(query)
    return found


async def restore(
    sessionmaker: async_sessionmaker[AsyncSession],
    tracer: Tracer,
    reader: ServicesReader | None,
    settings: Settings,
) -> None:
    """Puts the stored release into effect, before the first trace."""
    if settings.traces_url and settings.traces_central_max_class.strip() not in (
        "",
        "internal",
        "personal",
    ):
        logger.error("WORK_TRACES_CENTRAL_MAX_CLASS is neither internal nor personal: internal")
    if not delivered(settings):
        return
    if not has_role(settings):
        logger.error(
            "no debug of all conversations: WORK_CONFIRM_ROLE must be a role of its own, other "
            "than WORK_ADMIN_ROLE and WORK_USER_ROLE"
        )
        return
    async with sessionmaker() as db:
        row = await _pending(db)
    if row is not None and row.period == tracer.period:
        _hold(tracer, reader, row, settings)


def _ended(state: AppState, row: TraceDebugCentral) -> Ended | None:
    """Why it has ended by itself; None while it has not."""
    if row.expires_at is None:
        if row.period != state.tracer.period:
            return "mode"
        return "lapsed" if as_utc(row.requested_at) + OPEN <= tracing.moment() else None
    if state.tracer.standing(row.id) is not None:
        return None
    found = state.tracer.ended.pop(row.id, "")
    if found == "four_eyes":
        return "four_eyes"
    if found == "unreadable":
        return "unreadable"
    return "expired" if found or row.expires_at <= tracing.clock() else "mode"


async def _settle(state: AppState) -> None:
    """Writes down that a release has ended by itself, or a request has lapsed, with its audit row.
    The effect of a release ended before, with `Tracer.standing`. Called with the lock held."""
    async with state.db.sessionmaker() as db, db.begin():
        row = await _pending(db)
        ended = _ended(state, row) if row is not None else None
        if row is None or ended is None:
            return
        row.ended, row.ended_at = ended, tracing.moment()
        released = row.expires_at is not None
        event = service_event(
            WRITER,
            operation=f"end_central_debug_{ended}" if released else "lapse_central_debug",
            effect="write",
            correlation_id=new_correlation_id(),
            object_ref=_ref(row),
        )
        await state.audit.record(db, event)


async def settle_overdue(state: AppState) -> None:
    """Where there is no central debug (any more), for example without a receiver, nothing else ends
    what was left open, and its reason would never be forgotten. Ends what its time has run out of;
    a release that could still come back stays. Called with the lock held."""
    if usable(state.settings):
        return
    async with state.db.sessionmaker() as db:
        row = await _pending(db)
    if row is not None and (row.expires_at is None or row.expires_at <= tracing.clock()):
        await _settle(state)


async def forget(db: AsyncSession) -> None:
    """The reasons of what ended long ago. The request stays, as the record of who released it."""
    old = tracing.moment() - REASON_KEPT
    await db.execute(
        update(TraceDebugCentral)
        .where(TraceDebugCentral.ended_at <= old, TraceDebugCentral.reason.is_not(None))
        .values(reason=None)
    )


async def keeps_reasons(db: AsyncSession) -> bool:
    """Also of what has not ended yet: the clean-up goes on until then."""
    query = select(TraceDebugCentral.id).where(TraceDebugCentral.reason.is_not(None))
    return await db.scalar(query.limit(1)) is not None


async def tidy(state: AppState) -> None:
    async with state.trace_mode_lock:
        _valid(state.catalog, now=True)
        await _settle(state)


async def watch(state: AppState) -> None:
    """Notices the end of a release also while nobody uses the workplace."""

    async def once() -> bool:
        await tidy(state)
        return True

    await tracing.repeat(once, WATCH_SECONDS, "debug of all conversations")


# --- what people do ------------------------------------------------------------------------------


def _conflict(code: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail=code)


def _ref(row: TraceDebugCentral) -> dict[str, str]:
    return {"type": "trace_debug", "id": row.id}


async def _record(
    state: AppState,
    db: AsyncSession,
    acting: Acting,
    row: TraceDebugCentral,
    detail: dict[str, bool] | None = None,
) -> None:
    """The audit row. It does not hold the reason, which is free text."""
    event = operation_event(
        acting.principal, acting.request, object_ref=_ref(row), detail=detail or None
    )
    await state.audit.record(db, event)


async def _length(db: AsyncSession) -> timedelta:
    """Shorter when the workplace was just installed: when its database was made."""
    made = await db.scalar(select(func.min(schema_version.c.applied_at)))
    if made is None:
        return LASTS
    age = tracing.clock() - as_utc(made).timestamp()
    return INSTALLATION if age < INSTALLATION.total_seconds() else LASTS


async def _release(
    state: AppState, db: AsyncSession, row: TraceDebugCentral, principal: Principal, *, alone: bool
) -> None:
    """Sets the end and the highest class it shows, once and for all."""
    row.approved_by, row.approved_by_name = principal.sub, principal.name
    row.approved_at, row.self_approved = tracing.moment(), alone
    length = int((await _length(db)).total_seconds())
    row.expires_at = tracing.clock() + length - RESERVE_SECONDS
    row.max_class = state.settings.central_max_class


def _need_traces(state: AppState) -> None:
    if not state.tracer.records(state.tracer.period):
        raise _conflict("traces_off")


async def request(state: AppState, principal: Principal, reason: str) -> None:
    """Asks for it. While one person is enough, it is released with that."""
    asking = await require_effect(state, principal, "request_central_debug", Effect.WRITE)
    await asyncio.shield(asyncio.create_task(_request(state, principal, asking, reason)))


async def _request(state: AppState, principal: Principal, asking: Acting, reason: str) -> None:
    async with state.trace_mode_lock:
        _need_traces(state)
        catalog = _valid(state.catalog, now=True)
        await _settle(state)
        decision = review_decision(catalog, submitter=principal.sub, approver=principal.sub)
        row = TraceDebugCentral(
            id=new_id(),
            reason=reason,
            requested_by=principal.sub,
            requested_by_name=principal.name,
            requested_at=tracing.moment(),
            period=state.tracer.period,
        )
        approving = None
        if decision.allowed:
            approving = await require_effect(
                state, principal, "approve_central_debug", Effect.WRITE
            )
        async with state.db.sessionmaker() as db, db.begin():
            if await _pending(db) is not None:
                raise _conflict("debug_pending")
            db.add(row)
            await _record(state, db, asking, row)
            if approving is not None:
                await _release(state, db, row, principal, alone=True)
                await _record(state, db, approving, row, dict(decision.audit_detail))
        if approving is not None:
            _hold(state.tracer, state.catalog, row, state.settings)


async def approve(state: AppState, principal: Principal, request_id: str) -> None:
    acting = await require_effect(state, principal, "approve_central_debug", Effect.WRITE)
    await asyncio.shield(asyncio.create_task(_approve(state, principal, acting, request_id)))


async def _approve(state: AppState, principal: Principal, acting: Acting, request_id: str) -> None:
    allowed = rights(state, principal)
    async with state.trace_mode_lock:
        _need_traces(state)
        catalog = _valid(state.catalog, now=True)
        await _settle(state)
        refused: str | None = None
        async with state.db.sessionmaker() as db, db.begin():
            row = await db.get(TraceDebugCentral, request_id)
            if row is None or row.ended_at is not None or row.expires_at is not None:
                raise _conflict("debug_decided")
            if row.requested_by is None:
                # Erased: that the approving person is another one cannot be told any more.
                raise _conflict("debug_decided")
            own = row.requested_by == principal.sub
            if not (allowed.approve or (own and allowed.request)):
                raise HTTPException(status.HTTP_403_FORBIDDEN, detail="missing_role")
            decision = review_decision(catalog, submitter=row.requested_by, approver=principal.sub)
            refused = decision.error_code
            if refused is not None:
                event = operation_event(
                    acting.principal,
                    acting.request,
                    result="denied",
                    object_ref=_ref(row),
                    error_code=refused,
                )
                await state.audit.record(db, event)
            else:
                await _release(state, db, row, principal, alone=decision.self_approval)
                await _record(state, db, acting, row, dict(decision.audit_detail))
        if refused is not None:
            raise WorkError(Target(refused, 403), internal="debug:own_request")
        _hold(state.tracer, state.catalog, row, state.settings)


async def end(state: AppState, principal: Principal) -> None:
    """Ends the release at once, also for answers under way; turns down a request that waits.
    Possible while the platform is halted, as ending anything."""
    async with state.trace_mode_lock:
        await _settle(state)
        async with state.db.sessionmaker() as db:
            row = await _pending(db)
    if row is None:
        return
    operation = "end_central_debug" if row.expires_at is not None else "decline_central_debug"
    acting = await acting_as(state, principal, operation, Effect.WRITE)
    await asyncio.shield(asyncio.create_task(_end(state, principal, acting, row.id, operation)))


async def _end(
    state: AppState, principal: Principal, acting: Acting, request_id: str, operation: str
) -> None:
    async with state.trace_mode_lock:
        async with state.db.sessionmaker() as db, db.begin():
            row = await _pending(db)
            if row is None or row.id != request_id:
                return
            if (row.expires_at is not None) != (operation == "end_central_debug"):
                # Released meanwhile: nobody means to end what they have not seen.
                raise _conflict("debug_decided")
            row.ended = "hand" if row.expires_at is not None else "declined"
            row.ended_at, row.ended_by = tracing.moment(), principal.sub
            await _record(state, db, acting, row)
        state.tracer.releases.pop(request_id, None)
        await state.tracer.recheck()


async def waits_for(state: AppState, principal: Principal) -> bool:
    """A request waits that this person can release as the second one."""
    if not rights(state, principal).approve:
        return False
    row = await latest(state)
    if row is None or row.ended_at is not None or row.expires_at is not None:
        return False
    return row.requested_by is not None and row.requested_by != principal.sub


async def latest(state: AppState) -> TraceDebugCentral | None:
    """The newest request, whatever became of it."""
    await tidy(state)
    async with state.db.sessionmaker() as db:
        # Of two within one second, the one that has not ended.
        query = select(TraceDebugCentral).order_by(
            TraceDebugCentral.requested_at.desc(), TraceDebugCentral.ended_at.is_(None).desc()
        )
        found: TraceDebugCentral | None = await db.scalar(query.limit(1))
    return found
