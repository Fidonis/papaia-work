"""Keeps work-db in step with the presets file of the core.

The file is looked at before presets are listed, opened or started, and read again when it
changed. A new preset arrives as "new" and is offered to nobody until an administrator enables
it. A later version of the source replaces the content only of a preset that is not enabled and
that nobody changed here; an enabled or a changed one is kept and the new version waits for the
administrator, who so has seen the instructions everybody gets. A preset the file no longer
names is hidden, never discarded: the core leaves one out while a tool of it is not declared, and
it returns with the same id. Without a file there are no presets; while the file cannot be read
or is invalid, the last good state stays.
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff.db import Preset, PresetVersion, new_id, utcnow
from work_bff.presets.model import FILE_MAX_BYTES, FilePreset, InvalidPresets, parse_file

logger = logging.getLogger(__name__)

# What is known of the file: (modified, size, inode), or why there is none.
_Signature = tuple[int, int, int] | str
_NEVER = "never read"
_MISSING = "missing"


class PresetSource:
    def __init__(self, path: str, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self._path = Path(path) if path else None
        self._sessionmaker = sessionmaker
        self._lock = asyncio.Lock()
        self._seen: _Signature = _NEVER

    async def refresh(self) -> None:
        """Take over a changed file. Never raises: the presets of work-db stay usable."""
        async with self._lock:
            try:
                signature = self._signature()
                if signature == self._seen:
                    return
                entries = self._read(signature)
                await _apply(self._sessionmaker, entries)
            except InvalidPresets as exc:
                # Read again only after the file changed.
                logger.warning("presets file is invalid, the last state is kept: %s", exc)
                self._seen = signature
            except Exception:
                logger.exception("presets could not be read, the last state is kept")
            else:
                self._seen = signature

    def _signature(self) -> _Signature:
        if self._path is None:
            return _MISSING
        try:
            found = os.stat(self._path)
        except FileNotFoundError:
            return _MISSING
        return (found.st_mtime_ns, found.st_size, found.st_ino)

    def _read(self, signature: _Signature) -> list[FilePreset]:
        if self._path is None or signature == _MISSING:
            return []
        with self._path.open("rb") as file:
            return parse_file(file.read(FILE_MAX_BYTES + 1))


async def _apply(sessionmaker: async_sessionmaker[AsyncSession], entries: list[FilePreset]) -> None:
    """Bring the imported presets of work-db in line with `entries`."""
    async with sessionmaker() as db, db.begin():
        # Held against a change of an administrator until the import is committed.
        imported = (
            select(Preset)
            .where(Preset.source_type != "manual", Preset.owner.is_(None))
            .with_for_update()
        )
        rows = {p.id: p for p in await db.scalars(imported)}
        known = {
            v.id: v
            for v in await db.scalars(
                select(PresetVersion).where(
                    PresetVersion.id.in_([p.source_version_id for p in rows.values()])
                )
            )
        }
        numbers = {
            preset_id: number
            for preset_id, number in await db.execute(
                select(PresetVersion.preset_id, func.max(PresetVersion.number)).group_by(
                    PresetVersion.preset_id
                )
            )
        }
        for entry in entries:
            row = rows.get(entry.id)
            if row is None:
                await _add(db, entry)
                continue
            if row.removed_at is not None:
                row.removed_at = None
                row.updated_at = utcnow()
            row.source_type, row.source_name = entry.source.type, entry.source.name
            content = entry.stored()
            source = known.get(row.source_version_id or "")
            if source is not None and (source.label, source.content) == (entry.version, content):
                continue
            version = PresetVersion(
                id=new_id(),
                preset_id=row.id,
                number=numbers.get(row.id, 0) + 1,
                label=entry.version,
                content=content,
            )
            db.add(version)
            current = await db.get(PresetVersion, row.current_version_id)
            # The content in use (only its version's name is new), or one nobody released
            # or changed here: the new version applies. Else it waits for the administrator.
            follows = (current is not None and current.content == content) or (
                row.state != "enabled" and row.current_version_id == row.base_version_id
            )
            row.source_version_id = version.id
            if follows:
                row.current_version_id = row.base_version_id = version.id
            row.updated_at = utcnow()
        named = {entry.id for entry in entries}
        for row in rows.values():
            if row.id not in named and row.removed_at is None:
                row.removed_at = utcnow()


async def _add(db: AsyncSession, entry: FilePreset) -> None:
    version_id = new_id()
    db.add(
        Preset(
            id=entry.id,
            source_type=entry.source.type,
            source_name=entry.source.name,
            state="new",
            roles=sorted(set(entry.roles)),
            current_version_id=version_id,
            source_version_id=version_id,
            base_version_id=version_id,
        )
    )
    await db.flush()
    db.add(
        PresetVersion(
            id=version_id,
            preset_id=entry.id,
            number=1,
            label=entry.version,
            content=entry.stored(),
        )
    )
