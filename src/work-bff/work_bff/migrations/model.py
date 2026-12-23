"""A migration of work-db, the version table and the errors that stop the start."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import Column, Connection, DateTime, MetaData, String, Table

VERSION_TABLE = "schema_version"

version_metadata = MetaData()
# One row per applied revision; the highest one is the version of the database.
schema_version = Table(
    VERSION_TABLE,
    version_metadata,
    Column("revision", String(64), primary_key=True),
    Column("applied_at", DateTime(timezone=True), nullable=False),
)


@dataclass(frozen=True)
class Migration:
    """One step of the schema. `apply` runs in the step's transaction, on both engines."""

    revision: str
    title: str
    apply: Callable[[Connection], None]


class MigrationError(Exception):
    """The schema of work-db could not be brought to this image's version; names the revision."""

    def __init__(self, revision: str, message: str) -> None:
        super().__init__(message)
        self.revision = revision


class SchemaTooNewError(MigrationError):
    """work-db carries a revision this image does not know: a newer image migrated it."""
