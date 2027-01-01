"""What the workplace keeps about one person, as rows: who holds a subject, the erasure of a
person with all data, and the deletions that journal entries name.

Nothing here imports the kit's journal, so the module API and the tests use it on every
platform. Object references of journal entries (`object_ref`) name the object, never its
content:

- `category:<category>:<cutoff>[:<receipt>]`: the person's rows of a category created up to
  `cutoff` (`YYYYMMDDTHHMMSS.ffffffZ`, UTC), with the receipt of papaia Me if there is one;
- `conversation:<id>`, `analysis:<id>`, `mail_account:<id>[:<receipt>]`,
  `tool_sign_in:<server id>`, `preset:<id>` (one of their own): one object of the person;
- `message:<id>:<cutoff>`: the message and every later one of its conversation, removed when the
  person edited it at `cutoff`; nothing once the message itself was edited at or after that;
- `conversations:<id>.<id>…`: up to `GROUP_SIZE` conversations of the person, deleted together
  by their age (`work_bff.retention`), those of analyses and mailboxes included. Several in one
  line, as every line written makes the kit read the whole journal again;
- `person:<correlation id>` (kind `erase_subject`): every row of the person.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select, true, union, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from work_bff.db import (
    Analysis,
    Conversation,
    ConversationPreset,
    DashboardLayout,
    MailAccount,
    MailConversation,
    McpAccessGrant,
    McpAccessRequest,
    McpCredential,
    McpPersonDefault,
    McpServer,
    McpTool,
    MeReceipt,
    MeRequest,
    Message,
    PendingAction,
    Preference,
    Preset,
    Project,
    TraceDebugCentral,
    TraceDebugOwn,
    WebSession,
    as_utc,
)
from work_bff.engine.prompts import held_context
from work_bff.engine.turns import derive_title
from work_bff.erasure.applied import MODULE
from work_bff.mail.service import remove_accounts
from work_bff.projects import delete_file, delete_project

__all__ = ["MODULE"]

# Categories of the storage declaration (`me/exposes.yaml`), in its order: the receipt of the
# erasure of a person names each of them once.
CATEGORIES = (
    "conversations",
    "analyses",
    "mail_accounts",
    "tool_sign_ins",
    "tool_choices",
    "tool_access",
    "presets",
    "projects",
    "settings",
    "sessions",
    "audit_outbox",
    "me_requests",
    "deletion_receipts",
)
# Kept by the erasure of a person: the rows wait for their delivery to papaia-audit, which keeps
# the audit trail as evidence.
KEPT_CATEGORIES = {"audit_outbox": "legal_obligation"}

# Categories one entry may name: those of papaia Me and of the workplace's "delete all".
ERASABLE_CATEGORIES = ("conversations", "analyses", "mail_accounts")

# Conversations of an analysis belong to the analysis; the category "conversations" holds the
# others, as the workplace's own "Alle Gespräche löschen" does.
OWN_CONVERSATIONS = Conversation.id.not_in(select(Analysis.conversation_id))

# Six conversation ids and the prefix still fit the 256 characters of an object reference.
GROUP_SIZE = 6

_CUTOFF_FORMAT = "%Y%m%dT%H%M%S.%fZ"
_ID = r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}"
_REF = re.compile(
    rf"(?P<type>category|conversation|analysis|mail_account|tool_sign_in|preset|project"
    rf"|project_file|person|message)"
    rf":(?P<id>{_ID})(?::(?P<cutoff>[0-9]{{8}}T[0-9]{{6}}\.[0-9]{{6}}Z))?(?::(?P<receipt>{_ID}))?"
)
_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_GROUP = re.compile(rf"conversations:(?P<ids>{_UUID}(?:\.{_UUID}){{0,{GROUP_SIZE - 1}}})")


def cutoff(moment: datetime) -> str:
    """`moment` in the form of an object reference."""
    return moment.astimezone(UTC).strftime(_CUTOFF_FORMAT)


def _parse_cutoff(text: str) -> datetime:
    return datetime.strptime(text, _CUTOFF_FORMAT).replace(tzinfo=UTC)


def category_ref(category: str, moment: datetime, receipt_id: str | None = None) -> str:
    if category not in ERASABLE_CATEGORIES:
        raise ValueError(f"unknown category {category!r}")
    ref = f"category:{category}:{cutoff(moment)}"
    return f"{ref}:{receipt_id}" if receipt_id else ref


def object_ref(kind: str, object_id: str, receipt_id: str | None = None) -> str:
    """`conversation`, `analysis`, `mail_account`, `tool_sign_in`, `preset`, `project` or
    `project_file` with the object's id."""
    ref = f"{kind}:{object_id}"
    if receipt_id:
        ref = f"{ref}:{receipt_id}"
    parsed = _REF.fullmatch(ref)
    if parsed is None or parsed["type"] in ("category", "person", "message") or parsed["cutoff"]:
        raise ValueError(f"not an object reference: {kind}")
    return ref


def message_ref(message_id: str, moment: datetime) -> str:
    """The removal from a message on, when the person edited it at `moment`."""
    ref = f"message:{message_id}:{cutoff(moment)}"
    if _REF.fullmatch(ref) is None:
        raise ValueError("not a message id for an object reference")
    return ref


def conversations_ref(ids: Sequence[str]) -> str:
    """One to `GROUP_SIZE` conversations of one person, deleted together."""
    ref = "conversations:" + ".".join(ids)
    if _GROUP.fullmatch(ref) is None:
        raise ValueError("not conversation ids for one object reference")
    return ref


def person_ref(correlation_id: str) -> str:
    """The object reference of the erasure of a person, named by its request."""
    ref = f"person:{correlation_id}"
    if _REF.fullmatch(ref) is None:
        raise ValueError("not a correlation id for an object reference")
    return ref


@dataclass(frozen=True, slots=True)
class Ref:
    type: str
    id: str
    before: datetime | None = None
    receipt_id: str | None = None
    # Of `conversations`: the conversations named.
    ids: tuple[str, ...] = ()


def parse_ref(text: str) -> Ref:
    """The object reference of an entry of this module; ValueError for any other form."""
    group = _GROUP.fullmatch(text)
    if group is not None:
        return Ref("conversations", "", ids=tuple(group["ids"].split(".")))
    parsed = _REF.fullmatch(text)
    if parsed is None:
        raise ValueError("unknown object reference")
    kind = parsed["type"]
    before = _parse_cutoff(parsed["cutoff"]) if parsed["cutoff"] else None
    if kind == "category" and (before is None or parsed["id"] not in ERASABLE_CATEGORIES):
        raise ValueError("a category reference needs a known category and its cutoff")
    if kind == "message" and before is None:
        raise ValueError("a message reference needs its cutoff")
    if kind not in ("category", "message") and before is not None:
        raise ValueError("only a category or message reference carries a cutoff")
    return Ref(kind, parsed["id"], before, parsed["receipt"])


# --- subjects ----------------------------------------------------------------------------------

# Every column that holds a person's subject. The first group are the person's own rows; the
# second names the person as the administrator who decided something about other rows.
OWN_SUBJECT_COLUMNS: tuple[Any, ...] = (
    Conversation.owner,
    Analysis.owner,
    Preference.sub,
    DashboardLayout.sub,
    MailAccount.owner,
    MailConversation.owner,
    McpAccessGrant.sub,
    McpAccessRequest.sub,
    McpCredential.sub,
    McpPersonDefault.sub,
    PendingAction.owner,
    Preset.owner,
    Project.owner,
    TraceDebugOwn.owner,
    WebSession.sub,
    MeRequest.sub,
    MeReceipt.sub,
)
ADMIN_SUBJECT_COLUMNS: tuple[Any, ...] = (
    McpServer.approved_by,
    McpTool.approved_by,
    McpAccessGrant.granted_by,
    McpAccessRequest.decided_by,
    TraceDebugCentral.requested_by,
    TraceDebugCentral.approved_by,
    TraceDebugCentral.ended_by,
)


async def subjects(db: AsyncSession) -> set[str]:
    """Every subject work-db holds a row of, or names as a deciding administrator."""
    query = union(*(select(column) for column in (*OWN_SUBJECT_COLUMNS, *ADMIN_SUBJECT_COLUMNS)))
    return {value for value in await db.scalars(query) if value}


# --- deletions ---------------------------------------------------------------------------------


@dataclass(slots=True)
class Erased:
    """What one deletion removed: the number per category and removed mailboxes."""

    counts: dict[str, int] = field(default_factory=dict)
    mail_account_ids: list[str] = field(default_factory=list)

    def add(self, category: str, count: int) -> None:
        self.counts[category] = self.counts.get(category, 0) + count

    @property
    def total(self) -> int:
        return sum(self.counts.values())


def _rows(result: Any) -> int:
    return int(getattr(result, "rowcount", 0) or 0)


def _created(column: Any, before: datetime | None) -> ColumnElement[bool]:
    return column <= before if before is not None else true()


async def erase_category(
    db: AsyncSession, category: str, sub: str, *, before: datetime | None = None
) -> Erased:
    """Delete the person's rows of a category in the open transaction; with `before` only the
    rows created up to that moment (the replay of an entry written at that moment)."""
    erased = Erased()
    if category == "conversations":
        result = await db.execute(
            delete(Conversation).where(
                Conversation.owner == sub,
                OWN_CONVERSATIONS,
                _created(Conversation.created_at, before),
            )
        )
        erased.add(category, _rows(result))
    elif category == "analyses":
        ids = list(
            await db.scalars(
                select(Analysis.conversation_id).where(
                    Analysis.owner == sub, _created(Analysis.created_at, before)
                )
            )
        )
        if ids:
            # The analysis goes with its conversation.
            await db.execute(delete(Conversation).where(Conversation.id.in_(ids)))
        erased.add(category, len(ids))
    elif category == "mail_accounts":
        account_ids = list(
            await db.scalars(
                select(MailAccount.id).where(
                    MailAccount.owner == sub, _created(MailAccount.created_at, before)
                )
            )
        )
        await remove_accounts(db, sub, account_ids)
        erased.add(category, len(account_ids))
        erased.mail_account_ids += account_ids
    else:
        raise ValueError(f"unknown category {category!r}")
    return erased


async def erase_preset(db: AsyncSession, preset_id: str, sub: str) -> int:
    """One preset of the person's own; returns the number removed. Its versions go with it, and
    with them the instructions of the conversations started with it (foreign keys). A write that
    still waits for a decision keeps the instructions of its step: they are taken out."""
    started = (
        select(ConversationPreset.conversation_id)
        .join(Preset, Preset.id == ConversationPreset.preset_id)
        .where(Preset.id == preset_id, Preset.owner == sub)
    )
    # Held, so that a decision taken at the same time waits.
    for action in await db.scalars(
        select(PendingAction).where(PendingAction.conversation_id.in_(started)).with_for_update()
    ):
        action.context = held_context(action.context or [], keep=False)[0]
    await db.flush()
    result = await db.execute(delete(Preset).where(Preset.id == preset_id, Preset.owner == sub))
    return _rows(result)


async def erase_object(db: AsyncSession, ref: Ref, sub: str) -> Erased:
    """Delete the one object `ref` names, if it is still there and the person's."""
    erased = Erased()
    if ref.type == "conversation":
        result = await db.execute(
            delete(Conversation).where(Conversation.id == ref.id, Conversation.owner == sub)
        )
        erased.add("conversations", _rows(result))
    elif ref.type == "conversations":
        result = await db.execute(
            delete(Conversation).where(Conversation.id.in_(ref.ids), Conversation.owner == sub)
        )
        erased.add("conversations", _rows(result))
    elif ref.type == "analysis":
        found = await db.scalar(
            select(Analysis.conversation_id).where(Analysis.id == ref.id, Analysis.owner == sub)
        )
        if found is not None:
            await db.execute(delete(Conversation).where(Conversation.id == found))
            erased.add("analyses", 1)
    elif ref.type == "mail_account":
        count = await remove_accounts(db, sub, [ref.id])
        erased.add("mail_accounts", count)
        if count:
            erased.mail_account_ids.append(ref.id)
    elif ref.type == "tool_sign_in":
        result = await db.execute(
            delete(McpCredential).where(McpCredential.server_id == ref.id, McpCredential.sub == sub)
        )
        erased.add("tool_sign_ins", _rows(result))
    elif ref.type == "preset":
        erased.add("presets", await erase_preset(db, ref.id, sub))
    elif ref.type == "project":
        erased.add("projects", await delete_project(db, ref.id, sub))
    elif ref.type == "project_file":
        erased.add("projects", await delete_file(db, ref.id, sub))
    elif ref.type == "message" and ref.before is not None:
        await _remove_from(db, sub, ref.id, ref.before)
    else:
        raise ValueError(f"no single object: {ref.type}")
    return erased


async def _remove_from(db: AsyncSession, sub: str, message_id: str, before: datetime) -> None:
    """Remove the message and every later one of its conversation, as the edit at `before` did.

    A message edited at or after `before` holds newer text and is kept, so an entry applied a
    second time removes nothing. The conversation stays, with its class.
    """
    found = (
        await db.execute(
            select(Message, Conversation)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(Message.id == message_id, Conversation.owner == sub)
        )
    ).first()
    if found is None:
        return
    message, conversation = found
    if message.edited_at is not None and as_utc(message.edited_at) >= before:
        return
    # A title taken from the removed text goes with it.
    earliest = await db.scalar(
        select(Message.id)
        .where(Message.conversation_id == conversation.id, Message.role == "user")
        .order_by(Message.position)
        .limit(1)
    )
    if earliest == message.id and conversation.title == derive_title(message.content):
        conversation.title = ""
    await db.execute(
        delete(Message).where(
            Message.conversation_id == conversation.id, Message.position >= message.position
        )
    )


async def erase_person(db: AsyncSession, sub: str) -> Erased:
    """Delete every row of the person in the open transaction.

    Where the person is named as the administrator who approved a server or a tool, granted
    access or decided a request, the name is removed and the decision kept. The rows of the
    audit outbox stay until their delivery (`KEPT_CATEGORIES`).
    """
    erased = Erased()
    for category in ERASABLE_CATEGORIES:
        part = await erase_category(db, category, sub)
        erased.add(category, part.counts.get(category, 0))
        erased.mail_account_ids += part.mail_account_ids
    # What is left of the person's conversations: those of mailboxes whose account is gone.
    result = await db.execute(delete(Conversation).where(Conversation.owner == sub))
    erased.add("conversations", _rows(result))
    for model in (MailConversation, PendingAction):
        result = await db.execute(delete(model).where(model.owner == sub))
        erased.add("conversations" if model is PendingAction else "mail_accounts", _rows(result))
    tables: tuple[tuple[str, Any], ...] = (
        ("tool_sign_ins", McpCredential),
        ("tool_choices", McpPersonDefault),
        ("tool_access", McpAccessRequest),
        ("tool_access", McpAccessGrant),
        ("settings", Preference),
        ("settings", DashboardLayout),
        ("sessions", WebSession),
        ("me_requests", MeRequest),
        ("deletion_receipts", MeReceipt),
    )
    for category, model in tables:
        result = await db.execute(delete(model).where(model.sub == sub))
        erased.add(category, _rows(result))
    # Presets private to the person; their versions go with them.
    result = await db.execute(delete(Preset).where(Preset.owner == sub))
    erased.add("presets", _rows(result))
    # The person's projects; their files and the chats' membership go with them.
    result = await db.execute(delete(Project).where(Project.owner == sub))
    erased.add("projects", _rows(result))
    # Debug of their own conversations.
    result = await db.execute(delete(TraceDebugOwn).where(TraceDebugOwn.owner == sub))
    erased.add("settings", _rows(result))
    await db.execute(
        update(TraceDebugCentral).where(TraceDebugCentral.requested_by == sub).values(reason=None)
    )
    for named, name in (
        (TraceDebugCentral.requested_by, TraceDebugCentral.requested_by_name),
        (TraceDebugCentral.approved_by, TraceDebugCentral.approved_by_name),
    ):
        await db.execute(update(TraceDebugCentral).where(named == sub).values({name.key: None}))
    for column in (
        McpServer.approved_by,
        McpTool.approved_by,
        McpAccessRequest.decided_by,
        TraceDebugCentral.requested_by,
        TraceDebugCentral.approved_by,
        TraceDebugCentral.ended_by,
    ):
        await db.execute(update(column.class_).where(column == sub).values({column.key: None}))
    await db.execute(
        update(McpAccessGrant).where(McpAccessGrant.granted_by == sub).values(granted_by="")
    )
    return erased


async def apply_ref(db: AsyncSession, kind: str, text: str, sub: str) -> Erased:
    """Apply one journal entry of this module to the person `sub` in the open transaction."""
    ref = parse_ref(text)
    if kind == "erase_subject":
        if ref.type != "person":
            raise ValueError("erase_subject names a person")
        return await erase_person(db, sub)
    if kind != "erase" or ref.type == "person":
        raise ValueError(f"no deletion of this module: {kind}")
    if ref.type == "category":
        return await erase_category(db, ref.id, sub, before=ref.before)
    return await erase_object(db, ref, sub)


# --- receipts of version 0.1.0 -----------------------------------------------------------------


def receipt_ref(receipt: MeReceipt) -> str | None:
    """The entry a receipt kept in work-db becomes; None for a receipt of an unknown form."""
    created = receipt.created_at
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    try:
        if receipt.kind == "erase" and receipt.target in ERASABLE_CATEGORIES:
            return category_ref(receipt.target, created, receipt.receipt_id)
        group, _, item = receipt.target.partition("/")
        if receipt.kind == "delete" and group == "mail_accounts" and item:
            return object_ref("mail_account", item, receipt.receipt_id)
    except ValueError:
        return None
    return None
