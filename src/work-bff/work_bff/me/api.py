"""The module API for papaia Me (personal-area contract, version 2).

`{base}` = `/api/me/settings`:

- `GET {base}`: every group the person may use, with its ETag (settings: values and runtime
  options; collections: the count). Without the workplace's role no group is listed.
- `PUT {base}/{group}`: replace a settings group (`If-Match`, `Idempotency-Key`); the answer
  carries an undo token for 15 s.
- `GET {base}/mail_accounts/items` and `POST {base}/mail_accounts/items/{id}/delete`.
- `POST {base}/undo`: undo a replace.

Data: `GET /api/me/data/summary`, `GET /api/me/data/export` (fresh sign-in) and
`POST /api/me/data/{conversations|analyses|mail-accounts}/erase` (fresh sign-in, receipt).

Every write runs in this order: the check chain, the group, `If-Match` (428), the key (400), the
body, the key's claim (a repeat answers the first answer), the platform halt (503), the ETag
(412), the values (422), then the write with its audit row and its stored answer in one
transaction.
"""

from __future__ import annotations

import re
import secrets
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi import Request as HttpRequest
from fastapi.responses import JSONResponse
from papaia_kit.authz import Effect

from work_bff import trace_debug
from work_bff.audit import operation_event
from work_bff.db import MailAccount, MeReceipt
from work_bff.erasure import JournalWriteError, journaled
from work_bff.erasure import person as erasure_ref
from work_bff.erasure.applied import store_applied
from work_bff.mail.service import remove_accounts
from work_bff.me import data, groups
from work_bff.me.access import (
    NO_STORE,
    MeActing,
    MeError,
    MeGate,
    malformed,
    problem,
    require_fresh,
)
from work_bff.me.declaration import BASE_PATH, DATA_PATH, MODULE
from work_bff.me.idempotency import (
    Claim,
    Stored,
    body_hash,
    claim,
    complete,
    idempotency_key,
    json_body,
    release,
)
from work_bff.state import AppState, get_state

router = APIRouter(tags=["papaia Me"])
State = Annotated[AppState, Depends(get_state)]

_UNDO_TOKEN = re.compile(r"[A-Za-z0-9_-]{16,256}")
_PAGE_TOKEN = re.compile(r"[0-9]{1,9}")
# The path segment of each data category's erasure endpoint.
_CATEGORY_PATHS = {
    "conversations": "conversations",
    "analyses": "analyses",
    "mail-accounts": "mail_accounts",
}


def install(app: FastAPI) -> None:
    app.include_router(router)

    @app.exception_handler(MeError)
    async def _me_error(request: HttpRequest, exc: MeError) -> JSONResponse:
        return problem(request, exc)


def _gate(state: AppState) -> MeGate:
    """The module API, or not found while it is off (no `WORK_ME_ALLOWLIST_FILE`)."""
    if state.me is None:
        raise HTTPException(404, detail="not_found")
    return state.me


def _answer(body: dict[str, Any], status: int = 200, etag: str | None = None) -> JSONResponse:
    headers = dict(NO_STORE)
    if etag is not None:
        headers["ETag"] = etag
    return JSONResponse(body, status_code=status, headers=headers)


def _if_match(request: HttpRequest) -> str:
    value = (request.headers.get("if-match") or "").strip()
    # `If-Match: *` is not accepted: every write follows a read.
    if not value or value == "*":
        raise MeError(428, "precondition_required", cause="If-Match missing")
    return value


def _operation_id(source_seq: int) -> str:
    return f"op-{source_seq}"


def _receipt_id() -> str:
    return f"rcpt-{secrets.token_hex(8)}"


async def _journal(state: AppState, acting: MeActing, object_ref: str) -> int | None:
    """The journal line of a deletion through papaia Me, before its transaction; the receipt
    goes there. None while the journal is off: the receipt stays in work-db."""
    try:
        return await journaled(
            state.erasure, object_ref, acting.sub, correlation_id=acting.request.correlation_id
        )
    except JournalWriteError:
        raise MeError(
            503,
            "maintenance",
            module_code="PK-UPSTREAM-001",
            headers={"Retry-After": "60"},
            cause="erasure journal not writable",
        ) from None


def _replayed(stored: Stored) -> JSONResponse:
    etag = stored.body.get("etag")
    return _answer(stored.body, stored.status, etag if isinstance(etag, str) else None)


# --- settings ----------------------------------------------------------------------------------


@router.get(BASE_PATH)
async def read_groups(request: HttpRequest, state: State) -> JSONResponse:
    me = _gate(state)
    acting = await me.check(request, "read_settings", Effect.READ, role_required=False)
    answered: dict[str, Any] = {}
    if me.user_role in acting.principal.roles:
        for group_id in ("conversation", "notes"):
            answered[group_id] = (await groups.settings_view(state, acting, group_id)).state()
        if state.mail is not None:
            accounts = await groups.mail_accounts(state, acting.sub)
            answered["mail_accounts"] = {
                "etag": groups.collection_etag(accounts),
                "count": len(accounts),
            }
    return _answer({"contract": 2, "module": MODULE, "groups": answered})


@router.put(BASE_PATH + "/{group_id}")
async def replace_group(group_id: str, request: HttpRequest, state: State) -> JSONResponse:
    me = _gate(state)
    acting = await me.check(request, "replace_settings", Effect.WRITE, role_required=True)
    spec = groups.visible_group(state, group_id)
    if spec.get("kind", "settings") != "settings":
        raise MeError(405, "not_allowed_now", cause="PUT on a collection")
    if_match = _if_match(request)
    key = idempotency_key(request)
    body = await json_body(request, required=True)
    claimed = Claim(acting.sub, "PUT", request.url.path, key, body_hash(body))
    stored = await claim(state.db.sessionmaker, claimed)
    if stored is not None:
        return await _replayed_settings(state, acting, group_id, stored)
    try:
        await me.require_running(acting)
        view = await groups.settings_view(state, acting, group_id)
        if if_match != view.etag:
            raise MeError(412, "stale", etag=view.etag, cause="old ETag")
        values = groups.checked(view, body)
        async with state.db.sessionmaker() as db, db.begin():
            new_values, changed = await groups.write(db, view, acting.sub, values)
            seq = await state.audit.record(
                db,
                operation_event(
                    acting.principal,
                    acting.request,
                    object_ref={"type": "settings_group", "id": group_id},
                    detail=_changed_detail(changed),
                ),
            )
            new_etag = groups.SettingsView(group_id, new_values).etag
            result: dict[str, Any] = {"etag": new_etag, "values": new_values}
            if view.runtime is not None:
                result["runtime"] = view.runtime
            result["operation_id"] = _operation_id(seq)
            await complete(db, claimed, 200, _without_content(group_id, result))
    except Exception:
        await release(state.db.sessionmaker, claimed)
        raise
    result["undo_token"] = me.undo.add(acting.sub, group_id, new_etag, view.values)
    return _answer(result, etag=new_etag)


def _changed_detail(changed: list[str]) -> dict[str, Any]:
    """Group and keys of a write, never values."""
    detail: dict[str, Any] = {"count": len(changed)}
    if changed:
        detail["objects"] = changed
    return detail


def _without_content(group_id: str, result: dict[str, Any]) -> dict[str, Any]:
    hidden = groups.content_keys(group_id)
    values = {k: v for k, v in result["values"].items() if k not in hidden}
    return {**result, "values": values}


async def _replayed_settings(
    state: AppState, acting: MeActing, group_id: str, stored: Stored
) -> JSONResponse:
    """The first answer again; content values come from the current state while the group is
    unchanged since (they were never stored)."""
    hidden = groups.content_keys(group_id)
    if stored.status == 200 and hidden:
        view = await groups.settings_view(state, acting, group_id)
        if view.etag == stored.body.get("etag"):
            values = dict(stored.body.get("values") or {})
            values.update({k: view.values[k] for k in hidden})
            return _replayed(Stored(stored.status, {**stored.body, "values": values}))
    return _replayed(stored)


@router.post(BASE_PATH + "/undo")
async def undo(request: HttpRequest, state: State) -> JSONResponse:
    me = _gate(state)
    acting = await me.check(request, "undo_settings", Effect.WRITE, role_required=True)
    key = idempotency_key(request)
    body = await json_body(request, required=True)
    token = body.get("undo_token") if isinstance(body, dict) else None
    if not isinstance(token, str) or not _UNDO_TOKEN.fullmatch(token) or len(body) != 1:
        raise malformed("not an undo request")
    claimed = Claim(acting.sub, "POST", request.url.path, key, body_hash(body))
    stored = await claim(state.db.sessionmaker, claimed)
    if stored is not None:
        return _replayed(stored)
    try:
        await me.require_running(acting)
        entry = me.undo.take(token, acting.sub)
        if entry is None:
            raise MeError(409, "undo_expired", cause="undo token unknown, used or expired")
        view = await groups.settings_view(state, acting, entry.group_id)
        if view.etag != entry.etag_after:
            raise MeError(412, "stale", etag=view.etag, cause="changed since the write")
        async with state.db.sessionmaker() as db, db.begin():
            _, changed = await groups.write(db, view, acting.sub, entry.previous)
            seq = await state.audit.record(
                db,
                operation_event(
                    acting.principal,
                    acting.request,
                    object_ref={"type": "settings_group", "id": entry.group_id},
                    detail=_changed_detail(changed),
                ),
            )
            result = {"operation_id": _operation_id(seq)}
            await complete(db, claimed, 200, result)
    except Exception:
        await release(state.db.sessionmaker, claimed)
        raise
    return _answer(result)


# --- the collection of mail accounts -----------------------------------------------------------


def _collection(state: AppState, group_id: str) -> dict[str, Any]:
    spec = groups.visible_group(state, group_id)
    if spec.get("kind") != "collection":
        raise MeError(404, "unknown_operation", cause="not a collection")
    return spec


def _limit(raw: str | None) -> int:
    if raw is None:
        return 20
    if not raw.isdigit() or not 1 <= int(raw) <= 100:
        raise malformed("limit must be 1 to 100")
    return int(raw)


@router.get(BASE_PATH + "/{group_id}/items")
async def list_items(group_id: str, request: HttpRequest, state: State) -> JSONResponse:
    me = _gate(state)
    acting = await me.check(request, "list_mail_accounts", Effect.READ, role_required=True)
    _collection(state, group_id)
    query = request.query_params
    limit = _limit(query.get("limit"))
    token = query.get("page_token")
    if token is not None and not _PAGE_TOKEN.fullmatch(token):
        raise malformed("unknown page_token")
    search = query.get("q")
    if search is not None and not 2 <= len(search) <= 64:
        raise malformed("q must be 2 to 64 characters")
    accounts = await groups.mail_accounts(state, acting.sub)
    shown = accounts
    if search is not None:
        needle = search.casefold()
        shown = [
            a
            for a in accounts
            if any(needle in text.casefold() for text in groups.item_fields(a).values())
        ]
    start = int(token) if token is not None else 0
    page = shown[start : start + limit]
    more = start + limit < len(shown)
    return _answer(
        {
            "etag": groups.collection_etag(accounts),
            "items": [groups.item(a) for a in page],
            "next_page_token": str(start + limit) if more else None,
        }
    )


@router.post(BASE_PATH + "/{group_id}/items")
async def create_item(group_id: str, request: HttpRequest, state: State) -> JSONResponse:
    """Adding a mailbox stays in the workplace, where its servers and sign-in are entered."""
    me = _gate(state)
    await me.check(request, "create_mail_account", Effect.WRITE, role_required=True)
    _collection(state, group_id)
    raise MeError(404, "unknown_operation", cause="create is not declared")


@router.post(BASE_PATH + "/{group_id}/delete_all")
async def delete_all(group_id: str, request: HttpRequest, state: State) -> JSONResponse:
    me = _gate(state)
    await me.check(request, "delete_mail_accounts", Effect.DELETE, role_required=True)
    _collection(state, group_id)
    raise MeError(404, "unknown_operation", cause="delete_all is not declared")


@router.post(BASE_PATH + "/{group_id}/items/{item_id}/{operation}")
async def item_operation(
    group_id: str, item_id: str, operation: str, request: HttpRequest, state: State
) -> JSONResponse:
    me = _gate(state)
    acting = await me.check(request, "delete_mail_account", Effect.DELETE, role_required=True)
    spec = _collection(state, group_id)
    if operation not in spec.get("operations", []) or operation != "delete":
        raise MeError(404, "unknown_operation", cause="operation not declared")
    if_match = _if_match(request)
    key = idempotency_key(request)
    body = await json_body(request, required=False)
    claimed = Claim(acting.sub, "POST", request.url.path, key, body_hash(body))
    stored = await claim(state.db.sessionmaker, claimed)
    if stored is not None:
        return _replayed(stored)
    try:
        await me.require_running(acting)
        async with state.db.sessionmaker() as db:
            account = await db.get(MailAccount, item_id)
        if account is None or account.owner != acting.sub:
            raise MeError(404, "unknown_item", cause="no such mail account of the person")
        current = groups.item_etag(account)
        if if_match != current:
            raise MeError(412, "stale", etag=current, cause="old item ETag")
        receipt_id = _receipt_id()
        journal_seq = await _journal(
            state, acting, erasure_ref.object_ref("mail_account", item_id, receipt_id)
        )
        async with state.db.sessionmaker() as db, db.begin():
            await remove_accounts(db, acting.sub, [item_id])
            await store_applied(db, journal_seq)
            seq = await state.audit.record(
                db,
                operation_event(
                    acting.principal,
                    acting.request,
                    object_ref={"type": "mail_account", "id": item_id},
                    detail={"count": 1},
                ),
            )
            result: dict[str, Any] = {
                "operation_id": _operation_id(seq),
                "receipt_id": receipt_id,
                "deleted": 1,
            }
            if journal_seq is None:
                db.add(_receipt(acting, result, "delete", f"{group_id}/{item_id}"))
            await complete(db, claimed, 200, result)
    except Exception:
        await release(state.db.sessionmaker, claimed)
        raise
    await trace_debug.drop_deleted(state)
    if state.mail is not None:
        state.mail.forget([item_id])
    return _answer(result)


def _receipt(acting: MeActing, result: dict[str, Any], kind: str, target: str) -> MeReceipt:
    return MeReceipt(
        receipt_id=result["receipt_id"],
        sub=acting.sub,
        operation_id=result["operation_id"],
        kind=kind,
        target=target[:128],
        deleted=result["deleted"],
    )


# --- data --------------------------------------------------------------------------------------


@router.get(DATA_PATH + "/summary")
async def data_summary(request: HttpRequest, state: State) -> JSONResponse:
    me = _gate(state)
    acting = await me.check(request, "data_summary", Effect.READ, role_required=False)
    return _answer(await data.summary(state.db.sessionmaker, acting.sub))


@router.get(DATA_PATH + "/export")
async def data_export(request: HttpRequest, state: State) -> JSONResponse:
    """The person's own data with the content fields: a fresh sign-in is needed."""
    me = _gate(state)
    acting = await me.check(request, "export_data", Effect.READ, role_required=False)
    require_fresh(acting)
    # The token carries no name or address; papaia Me shows those from the person's account.
    person = {"sub": acting.sub, "name": None, "email": None}
    document = await data.export_document(
        state.db.sessionmaker, acting.sub, person=person, max_bytes=data.ME_EXPORT_MAX_BYTES
    )
    return _answer(document)


@router.post(DATA_PATH + "/{category_path}/erase")
async def data_erase(category_path: str, request: HttpRequest, state: State) -> JSONResponse:
    me = _gate(state)
    category = _CATEGORY_PATHS.get(category_path)
    operation = f"erase_{category}" if category is not None else "erase_data"
    acting = await me.check(request, operation, Effect.DELETE, role_required=False)
    if category is None:
        raise MeError(404, "unknown_operation", cause="no such category")
    require_fresh(acting)
    key = idempotency_key(request)
    body = await json_body(request, required=False)
    if body is not None and not isinstance(body, dict):
        raise malformed("not an erasure request")
    claimed = Claim(acting.sub, "POST", request.url.path, key, body_hash(body or {}))
    stored = await claim(state.db.sessionmaker, claimed)
    if stored is not None:
        return _replayed(stored)
    try:
        await me.require_running(acting)
        receipt_id = _receipt_id()
        journal_seq = await _journal(
            state, acting, erasure_ref.category_ref(category, datetime.now(UTC), receipt_id)
        )
        async with state.db.sessionmaker() as db, db.begin():
            deleted, account_ids = await data.erase(db, category, acting.sub)
            await store_applied(db, journal_seq)
            seq = await state.audit.record(
                db,
                operation_event(
                    acting.principal,
                    acting.request,
                    object_ref={"type": "data_category", "id": category},
                    detail={"count": deleted},
                ),
            )
            result: dict[str, Any] = {
                "receipt_id": receipt_id,
                "operation_id": _operation_id(seq),
                "mode": "self",
                "state": "done",
                "deleted": deleted,
            }
            if journal_seq is None:
                db.add(_receipt(acting, result, "erase", category))
            await complete(db, claimed, 200, result)
    except Exception:
        await release(state.db.sessionmaker, claimed)
        raise
    await trace_debug.drop_deleted(state)
    if state.mail is not None and account_ids:
        state.mail.forget(account_ids)
    return _answer(result)
