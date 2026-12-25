"""Values of the declared groups for papaia Me: read, check, write and undo.

- `conversation`: the default model (runtime options: the organisation's default and the models
  the person may use), sending with Enter, the reasoning and the tools new conversations start
  with (runtime options: the approved MCP servers the person may use).
- `notes`: the notes for the model; `about_me` and `answer_style` are content of the person.
- `mail_accounts`: the person's mailboxes as a collection; papaia Me lists and deletes them,
  adding one stays in the workplace (Konten und Anmeldungen), where the servers and the sign-in
  are entered.

ETags are hashes of the values as answered, so every change by whatever route changes them.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from work_bff import preferences
from work_bff.db import MailAccount, McpPersonDefault, McpServer, as_utc
from work_bff.engine.llm import LLMError
from work_bff.mcp import builtin, websearch
from work_bff.mcp.service import McpService
from work_bff.me import declaration
from work_bff.me.access import MeActing, MeError, malformed
from work_bff.state import AppState

# The value of `default_model` for "the organisation's default" (stored as no model).
ORG_DEFAULT = "org-default"
MAX_OPTIONS = 64
TITLE_MAX = 80
# Seconds for the model list, from the lookup of the gateway's name to its answer. papaia Me gives
# a module two seconds for all its groups (ME_MODULE_TIMEOUT) and shows none of them after that;
# the limits of `LLMClient` are those of a chat.
MODELS_TIMEOUT = 1.0
_OPTION_VALUE = re.compile(r"[a-z0-9/][a-z0-9_./-]{0,254}")
# Plain text of the contract (`$defs/plain_text`): no control, zero-width or direction
# characters, no markup, no links.
_HIDDEN = re.compile("[\u0000-\u001f\u007f<>​-‏‪-‮⁠-⁤﻿]")
_NOT_PLAIN = re.compile(
    r"[A-Za-z][A-Za-z0-9+.-]*://|[Ww][Ww][Ww]\.|[Jj][Aa][Vv][Aa][Ss][Cc][Rr][Ii][Pp][Tt]:|\]\("
)
_ETAG_PREFIX = {"conversation": "c", "notes": "n", "mail_accounts": "m"}


def etag_of(prefix: str, value: object) -> str:
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return f'"{prefix}-{hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]}"'


def plain(text: str, limit: int) -> str | None:
    """`text` as plain text of at most `limit` characters; None when it cannot be one."""
    cleaned = " ".join(_HIDDEN.sub(" ", text).split())[:limit].strip()
    return cleaned if cleaned and not _NOT_PLAIN.search(cleaned) else None


def _title(text: str, fallback: str) -> dict[str, str]:
    shown = plain(text, TITLE_MAX) or fallback
    return {"de": shown, "en": shown}


def content_keys(group_id: str) -> set[str]:
    spec = declaration.group(group_id) or {}
    return {s["key"] for s in spec.get("settings", []) if s.get("content") is True}


def visible_group(state: AppState, group_id: str) -> dict[str, Any]:
    """The declared group, if the installation serves it; `404 unknown_group` otherwise."""
    spec = declaration.group(group_id)
    if spec is None or (group_id == "mail_accounts" and state.mail is None):
        raise MeError(404, "unknown_group", cause="group not served")
    return spec


# --- settings groups ---------------------------------------------------------------------------


@dataclass(slots=True)
class SettingsView:
    """A settings group as answered to one caller, with what a write checks against."""

    group_id: str
    values: dict[str, Any]
    runtime: dict[str, Any] | None = None
    # Allowed values of the keys with `options: runtime`.
    options: dict[str, list[Any]] = field(default_factory=dict)
    # The MCP servers behind `default_tools`.
    servers: list[McpServer] = field(default_factory=list)
    # Servers the installation keeps off in new conversations: a choice about them is not stored.
    fixed_off: frozenset[str] = frozenset()

    @property
    def etag(self) -> str:
        return etag_of(_ETAG_PREFIX[self.group_id], self.values)

    def state(self) -> dict[str, Any]:
        answer: dict[str, Any] = {"etag": self.etag, "values": self.values}
        if self.runtime is not None:
            answer["runtime"] = self.runtime
        return answer


async def _model_options(state: AppState, stored: str | None) -> list[dict[str, Any]]:
    try:
        async with asyncio.timeout(MODELS_TIMEOUT):
            offered = await state.llm.models()
            default = await state.llm.default_model()
            names = await state.llm.shown()
    except (LLMError, TimeoutError):
        # Without the model service: the default and the person's own choice stay possible. A write
        # takes no other model then, as nothing says that the person may use it.
        offered, default, names = ([stored] if stored else []), None, {}
    named = plain(names.get(default, default), 40) if default else None
    options: list[dict[str, Any]] = [
        {
            "value": ORG_DEFAULT,
            "title": {
                "de": f"Vorgabe der Organisation ({named})"
                if named
                else "Vorgabe der Organisation",
                "en": f"Organisation default ({named})" if named else "Organisation default",
            },
        }
    ]
    for model in offered:
        # Option values are lower case; models with other ids are not offered here.
        if model != ORG_DEFAULT and _OPTION_VALUE.fullmatch(model) and len(options) < MAX_OPTIONS:
            options.append({"value": model, "title": _title(names.get(model, model), "Modell")})
    return options


async def available_servers(state: AppState, acting: MeActing) -> list[McpServer]:
    """The approved MCP servers the person may use, as `McpService.apply_defaults` takes them."""
    if state.mcp is None:
        return []
    granted, _ = await state.mcp.granted(acting.sub)
    async with state.db.sessionmaker() as db:
        servers = list(
            await db.scalars(
                select(McpServer)
                .where(McpServer.state == "approved")
                .order_by(McpServer.title, McpServer.id)
            )
        )
    roles = sorted(acting.principal.roles)
    usable = [
        s
        for s in servers
        if McpService.offered(s)
        and McpService.allowed(s, roles, granted)
        and _OPTION_VALUE.fullmatch(s.id)
    ]
    return usable[:MAX_OPTIONS]


async def settings_view(state: AppState, acting: MeActing, group_id: str) -> SettingsView:
    current = await preferences.load(state.db.sessionmaker, acting.sub)
    if group_id == "notes":
        return SettingsView(
            group_id,
            {
                "notes_enabled": current.notes_enabled,
                "about_me": current.about_me,
                "answer_style": current.answer_style,
            },
        )
    models = await _model_options(state, current.default_model)
    model_values = [option["value"] for option in models]
    servers = await available_servers(state, acting)
    entry, default = state.settings.web_search_server, state.settings.web_search_default
    async with state.db.sessionmaker() as db:
        own = {
            row.server_id: row.on
            for row in await db.scalars(
                select(McpPersonDefault).where(McpPersonDefault.sub == acting.sub)
            )
        }
    model = current.default_model if current.default_model in model_values else ORG_DEFAULT
    return SettingsView(
        group_id,
        {
            "default_model": model,
            "send_on_enter": current.send_on_enter,
            "show_reasoning": current.show_reasoning,
            "default_tools": [s.id for s in servers if websearch.starts_on(s, own, entry, default)],
        },
        runtime={
            "options": {
                "default_model": models,
                "default_tools": [
                    {
                        "value": s.id,
                        "title": builtin.titles(s.id)
                        if builtin.is_builtin(s.id)
                        else _title(s.title, "Werkzeug"),
                    }
                    for s in servers
                ],
            }
        },
        options={"default_model": model_values, "default_tools": [s.id for s in servers]},
        servers=servers,
        fixed_off=frozenset(s.id for s in servers if websearch.off_in_new(s, entry, default)),
    )


def pointer(*parts: str | int) -> str:
    """A JSON Pointer (RFC 6901) into the request body, at most 200 characters."""
    escaped = "".join("/" + str(p).replace("~", "~0").replace("/", "~1") for p in parts)
    return escaped[:200]


def _error(code: str, *parts: str | int) -> dict[str, str]:
    return {"pointer": pointer(*parts), "code": code}


def _same(a: object, b: object) -> bool:
    # true is not 1: option values compare with their JSON type.
    return type(a) is type(b) and a == b


def _option_errors(
    key: str, spec: Mapping[str, Any], value: object, allowed: Sequence[Any]
) -> list[dict[str, str]]:
    if spec["type"] == "choice":
        if not isinstance(value, str | int | bool):
            return [_error("wrong_type", key)]
        return [] if any(_same(value, a) for a in allowed) else [_error("not_an_option", key)]
    if not isinstance(value, list):
        return [_error("wrong_type", key)]
    errors: list[dict[str, str]] = []
    seen: list[object] = []
    for index, item in enumerate(value):
        if not isinstance(item, str | int | bool):
            errors.append(_error("wrong_type", key, index))
        elif any(_same(item, s) for s in seen):
            errors.append(_error("duplicate", key, index))
        elif not any(_same(item, a) for a in allowed):
            errors.append(_error("not_an_option", key, index))
        seen.append(item)
    return errors


def _value_errors(
    key: str, spec: Mapping[str, Any], value: object, view: SettingsView
) -> list[dict[str, str]]:
    kind = spec["type"]
    if kind == "boolean":
        return [] if isinstance(value, bool) else [_error("wrong_type", key)]
    if kind in ("text", "multiline_text"):
        if not isinstance(value, str):
            return [_error("wrong_type", key)]
        return [_error("too_long", key)] if len(value) > spec["max_length"] else []
    options = spec["options"]
    allowed = view.options.get(key, []) if options == "runtime" else [o["value"] for o in options]
    return _option_errors(key, spec, value, allowed)


def checked(view: SettingsView, body: object) -> dict[str, Any]:
    """The body of a replace as the group's new values; `422 invalid` with the field errors."""
    if not isinstance(body, dict):
        raise malformed("body is not an object")
    spec = declaration.group(view.group_id) or {}
    fields = {s["key"]: s for s in spec.get("settings", [])}
    errors: list[dict[str, str]] = []
    for key, value in body.items():
        field_spec = fields.get(key)
        if field_spec is None:
            errors.append(_error("unknown_key", key))
        elif field_spec.get("editable", True) is False:
            errors.append(_error("read_only", key))
        else:
            errors.extend(_value_errors(key, field_spec, value, view))
    for key, field_spec in fields.items():
        if field_spec.get("editable", True) is not False and key not in body:
            errors.append(_error("required", key))
    if errors:
        raise MeError(422, "invalid", errors=errors[:64], cause="field errors")
    return {key: body[key] for key in fields if key in body}


async def write(
    db: AsyncSession, view: SettingsView, sub: str, values: Mapping[str, Any]
) -> tuple[dict[str, Any], list[str]]:
    """Store `values` of the group in the open transaction; return the values as answered and
    the names of the changed keys (`<group>.<key>`)."""
    current = await preferences.stored(db, sub)
    if view.group_id == "notes":
        update = {key: values[key] for key in ("notes_enabled", "about_me", "answer_style")}
        new_values = dict(update)
    else:
        model = values["default_model"]
        update = {
            "default_model": None if model == ORG_DEFAULT else model,
            "send_on_enter": values["send_on_enter"],
            "show_reasoning": values["show_reasoning"],
        }
        wanted = set(values["default_tools"]) - view.fixed_off
        chosen = {
            row.server_id: row.on
            for row in await db.scalars(select(McpPersonDefault).where(McpPersonDefault.sub == sub))
        }
        for server in view.servers:
            if server.id in view.fixed_off:
                continue  # the installation decides: the person's choice stays as it was
            on = server.id in wanted
            if chosen.get(server.id) == on:
                # Their choice stays, also where it says what the administrator's default says:
                # a server set to off is never chosen automatically.
                continue
            await db.execute(
                delete(McpPersonDefault).where(
                    McpPersonDefault.sub == sub, McpPersonDefault.server_id == server.id
                )
            )
            # Only a choice that differs from the administrator's default is the person's own.
            if on != server.default_on:
                db.add(McpPersonDefault(sub=sub, server_id=server.id, on=on))
        new_values = {
            "default_model": model,
            "send_on_enter": values["send_on_enter"],
            "show_reasoning": values["show_reasoning"],
            "default_tools": [s.id for s in view.servers if s.id in wanted],
        }
    await preferences.store(db, sub, current.model_copy(update=update))
    changed = [
        f"{view.group_id}.{key}" for key in new_values if new_values[key] != view.values.get(key)
    ]
    return new_values, changed


# --- the collection of mail accounts -----------------------------------------------------------


async def mail_accounts(state: AppState, sub: str) -> list[MailAccount]:
    async with state.db.sessionmaker() as db:
        return list(
            await db.scalars(
                select(MailAccount)
                .where(MailAccount.owner == sub)
                .order_by(MailAccount.created_at, MailAccount.id)
            )
        )


def item_fields(account: MailAccount) -> dict[str, str]:
    return {
        "name": (account.label.strip() or account.address)[:80],
        "address": account.address[:254],
    }


def item_etag(account: MailAccount) -> str:
    stamp = as_utc(account.updated_at).isoformat()
    return etag_of("i", [account.id, account.label, account.address, stamp])


def item(account: MailAccount) -> dict[str, Any]:
    return {
        "id": account.id,
        "etag": item_etag(account),
        "state": "active",
        "fields": item_fields(account),
        "operations": ["delete"],
    }


def collection_etag(accounts: Sequence[MailAccount]) -> str:
    return etag_of(_ETAG_PREFIX["mail_accounts"], [item_etag(a) for a in accounts])
