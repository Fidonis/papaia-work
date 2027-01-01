"""Mail of the signed-in person: accounts, folders, messages, sending, summaries and drafts.

Folder, message and attachment ids are the protocol's own, wrapped into opaque path segments
(URL-safe base64), because IMAP folder names hold slashes and spaces.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging
import re
import secrets
from datetime import UTC, date, datetime
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from papaia_kit.authz import Effect

from work_bff import preferences, trace_debug
from work_bff.api.schemas import (
    DeletedCount,
    MailAccountIn,
    MailAccountList,
    MailAccountOut,
    MailAccountPatch,
    MailAssistIn,
    MailAssistOut,
    MailConversationOut,
    MailFlagsPatch,
    MailFolderList,
    MailSendIn,
    MailSendOut,
    MailServerIn,
    MailServerOut,
    MailView,
    OAuthStart,
)
from work_bff.auth.deps import CurrentPrincipal
from work_bff.auth.sessions import Principal
from work_bff.correlation import request_correlation_id
from work_bff.db import MailAccount, as_utc, utcnow
from work_bff.engine.classes import highest
from work_bff.engine.llm import LLMError
from work_bff.engine.prompts import PersonalNotes, system_prompt
from work_bff.erasure import journaled
from work_bff.erasure.person import category_ref, object_ref
from work_bff.errors import Path, Source, WorkError, translate
from work_bff.guard import audited, require_model, require_route_class
from work_bff.mail import assist
from work_bff.mail.model import (
    Mailbox,
    MailError,
    MessageDetail,
    MessagePage,
    Outgoing,
)
from work_bff.mail.service import MailService, capabilities
from work_bff.mail.settings import AccountSecrets, AccountSettings, ServerSettings
from work_bff.state import AppState, get_state

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/mail", tags=["mail"])
State = Annotated[AppState, Depends(get_state)]

_OAUTH_TTL = 600
_REF = re.compile(r"[A-Za-z0-9_-]{1,2800}")


def ref(value: str) -> str:
    return base64.urlsafe_b64encode(value.encode("utf-8")).decode("ascii").rstrip("=")


def unref(value: str) -> str:
    if not _REF.fullmatch(value):
        raise MailError("not_found", status=404)
    try:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError) as exc:
        raise MailError("not_found", status=404) from exc


def _service(state: AppState) -> MailService:
    if state.mail is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="mail_disabled")
    return state.mail


def _out(account: MailAccount) -> MailAccountOut:
    settings = AccountSettings.model_validate(account.settings)

    def server(value: ServerSettings | None) -> MailServerOut | None:
        if value is None:
            return None
        return MailServerOut(
            host=value.host, port=value.port, security=value.security, username=value.username
        )

    return MailAccountOut(
        id=account.id,
        kind=account.kind,  # type: ignore[arg-type]
        label=account.label,
        address=account.address,
        sender_name=account.sender_name,
        capabilities=capabilities(account.kind, settings),
        incoming=server(settings.incoming),
        outgoing=server(settings.outgoing),
        outgoing_same_login=settings.outgoing_same_login,
        save_sent=settings.save_sent,
        created_at=as_utc(account.created_at),
    )


async def _open(
    state: AppState, principal: Principal, account_id: str
) -> tuple[MailService, MailAccount, Mailbox]:
    service = _service(state)
    account = await service.account(principal.sub, account_id)
    return service, account, service.mailbox(account)


# --- accounts -------------------------------------------------------------------------------


@router.get("/accounts", response_model=MailAccountList)
async def list_accounts(principal: CurrentPrincipal, state: State) -> MailAccountList:
    accounts = await _service(state).accounts(principal.sub)
    return MailAccountList(items=[_out(a) for a in accounts])


def _server(value: MailServerIn) -> ServerSettings:
    return ServerSettings(
        host=value.host, port=value.port, security=value.security, username=value.username
    )


def _same_login(old: ServerSettings | None, new: ServerSettings) -> bool:
    """A stored password only goes to the server and user it was entered for."""
    return (
        old is not None
        and old.host == new.host
        and old.username.casefold() == new.username.casefold()
    )


def _configure(
    service: MailService,
    body: MailAccountIn,
    stored: AccountSecrets | None = None,
    previous: AccountSettings | None = None,
) -> tuple[AccountSettings, AccountSecrets]:
    """Settings and secrets of an IMAP or POP3 account.

    An empty password keeps the stored one, as long as server and user name stay the same.
    """
    service.policy.check(body.incoming.host, body.incoming.port, body.incoming.security)
    incoming = _server(body.incoming)
    if not incoming.username:
        incoming.username = body.address
    password = body.incoming.password
    old_incoming = previous.incoming if previous is not None else None
    if not password and stored and _same_login(old_incoming, incoming):
        password = stored.password
    if not password:
        raise MailError("password_missing", status=422)
    outgoing = None
    outgoing_password = ""
    if body.outgoing is not None:
        service.policy.check(body.outgoing.host, body.outgoing.port, body.outgoing.security)
        outgoing = _server(body.outgoing)
        if body.outgoing_same_login:
            outgoing.username = incoming.username
        else:
            outgoing_password = body.outgoing.password
            if (
                not outgoing_password
                and stored
                and previous is not None
                and not previous.outgoing_same_login
                and _same_login(previous.outgoing, outgoing)
            ):
                outgoing_password = stored.outgoing_password
    settings = AccountSettings(
        incoming=incoming,
        outgoing=outgoing,
        outgoing_same_login=body.outgoing_same_login,
        save_sent=body.save_sent and body.kind == "imap",
    )
    return settings, AccountSecrets(password=password, outgoing_password=outgoing_password)


def _setup_failed(exc: MailError) -> WorkError:
    """While an account is saved, a connection failure means the server details are wrong."""
    return WorkError.of(Source.MAIL, exc.code, Path.SETUP, detail=exc.detail, status=exc.status)


@router.post("/accounts", response_model=MailAccountOut, status_code=status.HTTP_201_CREATED)
async def create_account(
    body: MailAccountIn, principal: CurrentPrincipal, state: State
) -> MailAccountOut:
    """Signs in to the servers first; an account that cannot sign in is not stored."""
    service = _service(state)
    try:
        settings, secrets_ = _configure(service, body)
        account = await service.create(
            owner=principal.sub,
            kind=body.kind,
            label=body.label,
            address=body.address,
            sender_name=body.sender_name or principal.name,
            settings=settings,
            secrets=secrets_,
        )
    except MailError as exc:
        raise _setup_failed(exc) from exc
    return _out(account)


@router.put("/accounts/{account_id}", response_model=MailAccountOut)
async def replace_account(
    account_id: str, body: MailAccountIn, principal: CurrentPrincipal, state: State
) -> MailAccountOut:
    service = _service(state)
    account = await service.account(principal.sub, account_id)
    if account.kind != body.kind:
        raise MailError("kind_mismatch", status=422)
    try:
        stored = service.secrets(account)
    except MailError:
        stored = None
    previous = AccountSettings.model_validate(account.settings)
    try:
        settings, secrets_ = _configure(service, body, stored, previous)
        updated = await service.replace(
            account,
            label=body.label,
            address=body.address,
            sender_name=body.sender_name or principal.name,
            settings=settings,
            secrets=secrets_,
        )
    except MailError as exc:
        raise _setup_failed(exc) from exc
    return _out(updated)


@router.patch("/accounts/{account_id}", response_model=MailAccountOut)
async def patch_account(
    account_id: str, body: MailAccountPatch, principal: CurrentPrincipal, state: State
) -> MailAccountOut:
    service = _service(state)
    account = await service.account(principal.sub, account_id)
    return _out(await service.rename(account, label=body.label, sender_name=body.sender_name))


@router.delete(
    "/accounts/{account_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[
        audited(
            "delete_mail_account", Effect.DELETE, object_type="mail_account", param="account_id"
        )
    ],
)
async def delete_account(
    account_id: str, principal: CurrentPrincipal, state: State, request: Request
) -> Response:
    service = _service(state)
    account = await service.account(principal.sub, account_id)
    journal_seq = await journaled(
        state.erasure,
        object_ref("mail_account", account.id),
        principal.sub,
        correlation_id=request_correlation_id(request),
    )
    await service.remove(principal.sub, account.id, journal_seq=journal_seq)
    await trace_debug.drop_deleted(state)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "/accounts",
    response_model=DeletedCount,
    dependencies=[audited("delete_all_mail_accounts", Effect.DELETE)],
)
async def delete_all_accounts(
    principal: CurrentPrincipal, state: State, request: Request
) -> DeletedCount:
    service = _service(state)
    journal_seq = None
    if await service.accounts(principal.sub):
        journal_seq = await journaled(
            state.erasure,
            category_ref("mail_accounts", datetime.now(UTC)),
            principal.sub,
            correlation_id=request_correlation_id(request),
        )
    deleted = await service.remove_all(principal.sub, journal_seq=journal_seq)
    await trace_debug.drop_deleted(state)
    return DeletedCount(deleted=deleted)


# --- outlook.com ----------------------------------------------------------------------------


@router.post("/oauth/microsoft", response_model=OAuthStart)
async def microsoft_start(
    principal: CurrentPrincipal, state: State, response: Response
) -> OAuthStart:
    """Starts the sign-in at Microsoft; the browser follows the returned address."""
    service = _service(state)
    if service.microsoft is None:
        raise MailError("outlook_not_configured", status=404)
    authorization = service.microsoft.authorization()
    pending = state.crypto.encrypt_json(
        {
            "state": authorization.state,
            "verifier": authorization.code_verifier,
            # Bound to this browser session: a code from someone else's sign-in is refused.
            "session": principal.session_id_hash,
        }
    )
    response.set_cookie(
        state.settings.mail_oauth_cookie_name,
        pending,
        max_age=_OAUTH_TTL,
        path="/",
        secure=state.settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )
    return OAuthStart(url=authorization.url)


@router.get("/oauth/microsoft/callback", include_in_schema=False)
async def microsoft_callback(
    request: Request, state: State, code: str | None = None, error: str | None = None
) -> Response:
    settings = state.settings
    cookie = settings.mail_oauth_cookie_name

    def back(result: str) -> Response:
        target = f"/connections?mail={quote(result)}"
        if result != "connected":
            # A failure travels as its envelope code with the correlation id of this request.
            target += f"&ref={quote(request_correlation_id(request))}"
        response = RedirectResponse(target, status_code=303)
        response.delete_cookie(cookie, path="/")
        return response

    def not_completed(reason: str) -> Response:
        logger.info(
            "outlook.com sign-in not completed: %s correlation_id=%s",
            reason,
            request_correlation_id(request),
        )
        return back(translate(Source.HTTP, reason).code)

    principal = await state.sessions.resolve(request.cookies.get(settings.session_cookie_name))
    if principal is None:
        return RedirectResponse("/auth/login?next=/connections", status_code=303)
    service = state.mail
    if service is None or service.microsoft is None or settings.user_role not in principal.roles:
        return back(translate(Source.MAIL, "outlook_not_configured").code)
    if error:
        logger.info("outlook.com sign-in returned error=%s", error)
        return not_completed("cancelled")
    raw = request.cookies.get(cookie)
    pending = state.crypto.decrypt_json(raw, ttl=_OAUTH_TTL) if raw else None
    returned_state = request.query_params.get("state")
    if not pending or not code or not returned_state:
        return not_completed("expired")
    if not secrets.compare_digest(str(pending.get("state", "")), returned_state):
        return not_completed("invalid")
    if not secrets.compare_digest(str(pending.get("session", "")), principal.session_id_hash):
        return not_completed("invalid")
    try:
        tokens = await service.microsoft.exchange(code, str(pending.get("verifier", "")))
        profile = await service.microsoft.profile(tokens.access_token)
        await service.connect_microsoft(principal.sub, tokens, profile)
    except MailError as exc:
        logger.info(
            "outlook.com account could not be connected: %s %s correlation_id=%s",
            exc.code,
            exc.detail,
            request_correlation_id(request),
        )
        return back(translate(Source.MAIL, exc.code).code)
    return back("connected")


# --- reading --------------------------------------------------------------------------------


@router.get("/accounts/{account_id}/folders", response_model=MailFolderList)
async def folders(account_id: str, principal: CurrentPrincipal, state: State) -> MailFolderList:
    _, _, box = await _open(state, principal, account_id)
    found = await box.folders()
    return MailFolderList(items=[f.model_copy(update={"id": ref(f.id)}) for f in found])


_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")


@router.get("/accounts/{account_id}/folders/{folder_id}/messages", response_model=MessagePage)
async def messages(
    account_id: str,
    folder_id: str,
    principal: CurrentPrincipal,
    state: State,
    page: Annotated[int, Query(ge=0, le=100_000)] = 0,
    unread: bool = False,
    q: Annotated[str, Query(max_length=200)] = "",
) -> MessagePage:
    service, _, box = await _open(state, principal, account_id)
    query = _CONTROL.sub(" ", q).strip()
    if query and not box.capabilities.search:
        raise MailError("search_not_supported", status=400)
    result = await box.messages(
        unref(folder_id),
        page=page,
        page_size=service.settings.mail_page_size,
        unread_only=unread,
        query=query,
    )
    result.items = [m.model_copy(update={"id": ref(m.id)}) for m in result.items]
    return result


def _detail_out(message: MessageDetail) -> MessageDetail:
    return message.model_copy(
        update={
            "id": ref(message.id),
            "attachments": [a.model_copy(update={"id": ref(a.id)}) for a in message.attachments],
        }
    )


@router.get(
    "/accounts/{account_id}/folders/{folder_id}/messages/{message_id}",
    response_model=MessageDetail,
)
async def message(
    account_id: str,
    folder_id: str,
    message_id: str,
    principal: CurrentPrincipal,
    state: State,
    mark_read: bool = True,
) -> MessageDetail:
    _, _, box = await _open(state, principal, account_id)
    found = await box.message(unref(folder_id), unref(message_id), mark_read=mark_read)
    return _detail_out(found)


@router.patch(
    "/accounts/{account_id}/folders/{folder_id}/messages/{message_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def patch_message(
    account_id: str,
    folder_id: str,
    message_id: str,
    body: MailFlagsPatch,
    principal: CurrentPrincipal,
    state: State,
) -> Response:
    _, _, box = await _open(state, principal, account_id)
    await box.set_unread(unref(folder_id), unref(message_id), body.unread)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _disposition(name: str) -> str:
    fallback = re.sub(r"[^A-Za-z0-9._ -]+", "_", name).strip() or "attachment"
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(name, safe='')}"


@router.get(
    "/accounts/{account_id}/folders/{folder_id}/messages/{message_id}/attachments/{attachment_id}"
)
async def attachment(
    account_id: str,
    folder_id: str,
    message_id: str,
    attachment_id: str,
    principal: CurrentPrincipal,
    state: State,
) -> Response:
    """Always a download: a file from a mail never renders inside the workplace's origin."""
    _, _, box = await _open(state, principal, account_id)
    found = await box.attachment(unref(folder_id), unref(message_id), unref(attachment_id))
    return Response(
        content=found.data,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": _disposition(found.name),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


# --- sending --------------------------------------------------------------------------------


@router.post(
    "/accounts/{account_id}/send",
    response_model=MailSendOut,
    dependencies=[
        audited("send_mail", Effect.SEND, object_type="mail_account", param="account_id")
    ],
)
async def send(
    account_id: str, body: MailSendIn, principal: CurrentPrincipal, state: State
) -> MailSendOut:
    """Sends what the person wrote and confirmed in the workplace (concept §7.4)."""
    _, account, box = await _open(state, principal, account_id)
    if not box.capabilities.send:
        raise MailError("send_not_configured", status=409)
    reply_to = None
    if body.reply_to is not None:
        reply_to = (unref(body.reply_to.folder_id), unref(body.reply_to.message_id))
    outgoing = Outgoing(
        from_name=account.sender_name,
        from_address=account.address,
        to=body.to,
        cc=body.cc,
        bcc=body.bcc,
        subject=body.subject,
        body=body.body,
    )
    refused = await box.send(outgoing, reply_to)
    # The workplace's record of a write: who and how many, never addresses or content.
    logger.info(
        "mail sent from account %s to %d recipients (%d refused)",
        account.id,
        len(outgoing.recipients),
        len(refused),
    )
    return MailSendOut(
        sent_at=utcnow(), recipients=len(outgoing.recipients) - len(refused), refused=refused
    )


# --- summary and reply draft ----------------------------------------------------------------


@router.post(
    "/accounts/{account_id}/folders/{folder_id}/messages/{message_id}/assist",
    response_model=MailAssistOut,
)
async def assist_message(
    account_id: str,
    folder_id: str,
    message_id: str,
    body: MailAssistIn,
    principal: CurrentPrincipal,
    state: State,
) -> MailAssistOut:
    """A summary or a reply draft from this one mail; the text goes back to the person only."""
    _, account, box = await _open(state, principal, account_id)
    found = await box.message(unref(folder_id), unref(message_id), mark_read=False)
    personal = await preferences.load(state.db.sessionmaker, principal.sub)
    try:
        offered = await state.llm.models()
        if body.model is not None and body.model not in offered:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="model_not_allowed")
        model = body.model or (
            personal.default_model
            if personal.default_model in offered
            else await state.llm.default_model()
        )
        # Read before the answer is made: a failing model list must not lose it.
        shown = await state.llm.shown_name(model) if model else ""
    except LLMError as exc:
        raise WorkError.of(Source.LLM, exc.code, Path.MODEL_LIST, detail=exc.detail) from exc
    if not model:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="no_model")
    # The mail and what the person adds (the hint, the notes for the model).
    data_class = highest([state.settings.text_class, state.settings.mail_data_class])
    require_route_class(state, model, data_class)

    notes = personal.notes()
    if body.task == "reply" and notes is not None:
        # "How papaia should answer" is about answers to the person, not about their mail.
        notes = PersonalNotes(about_me=notes.about_me) or None
    system = system_prompt(
        name=state.settings.partner_name,
        locale=body.locale,
        override=state.settings.system_prompt,
        today=date.today(),
        notes=notes,
    )
    chat = assist.build(
        task=body.task,
        message=found,
        system=system,
        sender_name=account.sender_name or principal.name,
        locale=body.locale,
        hint=body.hint,
        limit=state.settings.mail_assist_chars,
    )
    parts: list[str] = []
    require_model(state)
    try:
        async for chunk in state.llm.stream_chat(
            model=model,
            messages=chat,
            user=state.crypto.pseudonym(principal.sub),
            data_class=data_class,
        ):
            parts.append(chunk.content)
    except LLMError as exc:
        raise WorkError.of(Source.LLM, exc.code, detail=exc.detail[:300]) from exc
    text = "".join(parts).strip()
    if not text:
        raise WorkError.of(Source.LLM, "model_empty")
    return MailAssistOut(text=text, model=shown)


# --- the conversation beside the mailbox ----------------------------------------------------


@router.post("/accounts/{account_id}/conversation", response_model=MailConversationOut)
async def account_conversation(
    account_id: str, principal: CurrentPrincipal, state: State
) -> MailConversationOut:
    """The conversation beside this mailbox, created on first use."""
    service = _service(state)
    account = await service.account(principal.sub, account_id)
    title = f"Post · {account.label or account.address}"[:200]
    return MailConversationOut(conversation_id=await service.conversation(account, title))


def _default_folder(kind: str) -> str:
    # IMAP and POP3 call the inbox INBOX; Graph knows the well-known name "inbox".
    return "inbox" if kind == "outlook" else "INBOX"


async def mail_context(
    state: AppState, owner: str, conversation_id: str, view: MailView | None, locale: str
) -> str | None:
    """The mailbox text for the conversation beside a mailbox, else None.

    Reads the open folder's newest messages (headers only) and the open message as the person;
    a mailbox that cannot be read becomes a note for the model, not a failed step.
    """
    service = state.mail
    if service is None:
        return None
    account = await service.account_of_conversation(owner, conversation_id)
    if account is None:
        return None
    folder = _default_folder(account.kind)
    message_id: str | None = None
    problem: str | None = None
    try:
        if view is not None and view.folder_id:
            folder = unref(view.folder_id)
        if view is not None and view.message_id:
            message_id = unref(view.message_id)
    except MailError:
        message_id = None
    folder_name = (view.folder_name.strip() if view is not None else "") or folder
    page: MessagePage | None = None
    message: MessageDetail | None = None
    try:
        box = service.mailbox(account)
        listing = box.messages(
            folder,
            page=0,
            page_size=service.settings.mail_page_size,
            unread_only=False,
            query="",
        )
        if message_id is not None:
            page, message = await asyncio.gather(
                listing, box.message(folder, message_id, mark_read=False)
            )
        else:
            page = await listing
    except MailError as exc:
        logger.info(
            "mailbox of account %s not readable for the conversation: %s", account.id, exc.code
        )
        problem = exc.code
    return assist.mailbox_context(
        account=account.label or account.address,
        folder=folder_name,
        page=page,
        message=message,
        problem=problem,
        locale=locale,
        limit=service.settings.mail_assist_chars,
    )


async def mail_hint(state: AppState, owner: str, locale: str) -> str | None:
    """For other conversations: where the person talks about their mail."""
    if state.mail is None or not await state.mail.has_accounts(owner):
        return None
    return assist.mail_hint(locale)
