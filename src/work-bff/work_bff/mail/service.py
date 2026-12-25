"""Mail accounts of a person in work-db, and the mailbox that serves one request."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable

import httpx
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from work_bff.config import Settings
from work_bff.db import (
    Conversation,
    MailAccount,
    MailConversation,
    MailSeen,
    new_id,
    utcnow,
)
from work_bff.erasure.applied import store_applied
from work_bff.mail.graph import GraphMailbox, TokenProvider
from work_bff.mail.imap import ImapMailbox
from work_bff.mail.microsoft import MicrosoftOAuth, Profile, TokenSet
from work_bff.mail.model import Capabilities, Mailbox, MailError
from work_bff.mail.net import NetPolicy
from work_bff.mail.pop3 import Pop3Mailbox
from work_bff.mail.settings import AccountSecrets, AccountSettings, Kind
from work_bff.mcp.builtin import start_file_search
from work_bff.security import SecretBox

logger = logging.getLogger(__name__)

MailboxFactory = Callable[[MailAccount, AccountSecrets], Mailbox]

# Refresh an access token this long before it expires.
_TOKEN_MARGIN = 120.0
_FORGET_CHUNK = 500


def capabilities(kind: str, settings: AccountSettings) -> Capabilities:
    """What an account can do, known without connecting."""
    if kind == "outlook":
        return GraphMailbox.capabilities
    can_send = settings.outgoing is not None
    if kind == "pop3":
        return Capabilities(folders=False, search=False, server_flags=False, send=can_send)
    return Capabilities(folders=True, search=True, server_flags=True, send=can_send)


class SeenStore:
    """POP3 read marks of one account (`mail_seen`)."""

    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], account_id: str) -> None:
        self._db = sessionmaker
        self._account = account_id

    async def seen(self) -> set[str]:
        async with self._db() as db:
            rows = await db.scalars(
                select(MailSeen.uid).where(MailSeen.account_id == self._account)
            )
            return set(rows)

    async def mark(self, uids: list[str], seen: bool) -> None:
        async with self._db() as db, db.begin():
            if seen:
                existing = set(
                    await db.scalars(
                        select(MailSeen.uid).where(
                            MailSeen.account_id == self._account, MailSeen.uid.in_(uids)
                        )
                    )
                )
                for uid in dict.fromkeys(uids):
                    if uid not in existing:
                        db.add(MailSeen(account_id=self._account, uid=uid[:255]))
            else:
                await db.execute(
                    delete(MailSeen).where(
                        MailSeen.account_id == self._account, MailSeen.uid.in_(uids)
                    )
                )

    async def forget_except(self, present: set[str]) -> None:
        stale = sorted((await self.seen()) - present)
        for start in range(0, len(stale), _FORGET_CHUNK):
            chunk = stale[start : start + _FORGET_CHUNK]
            async with self._db() as db, db.begin():
                await db.execute(
                    delete(MailSeen).where(
                        MailSeen.account_id == self._account, MailSeen.uid.in_(chunk)
                    )
                )


async def remove_accounts(db: AsyncSession, owner: str, account_ids: list[str]) -> int:
    """Remove mail accounts of `owner` in the open transaction; the conversations beside the
    mailboxes go with them. Returns the number of accounts removed."""
    if not account_ids:
        return 0
    conversation_ids = list(
        await db.scalars(
            select(MailConversation.conversation_id).where(
                MailConversation.account_id.in_(account_ids), MailConversation.owner == owner
            )
        )
    )
    if conversation_ids:
        await db.execute(delete(Conversation).where(Conversation.id.in_(conversation_ids)))
    result = await db.execute(
        delete(MailAccount).where(MailAccount.id.in_(account_ids), MailAccount.owner == owner)
    )
    return int(getattr(result, "rowcount", 0) or 0)


class MailService:
    def __init__(
        self,
        *,
        settings: Settings,
        sessionmaker: async_sessionmaker[AsyncSession],
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self._db = sessionmaker
        self._box = SecretBox(settings.mail_keys)
        # Microsoft's endpoints only; never a host a person typed in.
        self._http = httpx.AsyncClient(
            timeout=httpx.Timeout(settings.mail_timeout, connect=10.0),
            transport=transport,
            follow_redirects=False,
        )
        self.policy = NetPolicy(
            ports=settings.mail_port_set,
            hosts=settings.mail_host_list,
            allow_private=settings.mail_allow_private_hosts,
            allow_plaintext=settings.mail_allow_plaintext,
            timeout=settings.mail_timeout,
            ca_file=settings.mail_ca_file,
        )
        self.microsoft: MicrosoftOAuth | None = None
        if settings.mail_outlook_enabled:
            self.microsoft = MicrosoftOAuth(
                http=self._http,
                client_id=settings.mail_microsoft_client_id,
                client_secret=settings.mail_microsoft_client_secret,
                tenant=settings.mail_microsoft_tenant,
                redirect_uri=settings.microsoft_redirect_uri,
            )
        self._refresh_locks: dict[str, asyncio.Lock] = {}
        # Tests replace this with mailboxes that need no server.
        self.mailbox_factory: MailboxFactory = self._mailbox

    async def aclose(self) -> None:
        await self._http.aclose()

    # --- accounts ---------------------------------------------------------------------------

    async def accounts(self, owner: str) -> list[MailAccount]:
        async with self._db() as db:
            rows = await db.scalars(
                select(MailAccount)
                .where(MailAccount.owner == owner)
                .order_by(MailAccount.created_at)
            )
            return list(rows)

    async def account(self, owner: str, account_id: str) -> MailAccount:
        async with self._db() as db:
            account = await db.scalar(
                select(MailAccount).where(MailAccount.id == account_id, MailAccount.owner == owner)
            )
        if account is None:
            raise MailError("not_found", status=404)
        return account

    def secrets(self, account: MailAccount) -> AccountSecrets:
        data = self._box.decrypt_json(account.secrets) if account.secrets else None
        if data is None:
            # Another WORK_MAIL_CREDENTIALS_KEY, or a damaged row: the person enters it again.
            logger.warning("mail account %s: stored credentials cannot be read", account.id)
            raise MailError("credentials_unreadable", status=409)
        return AccountSecrets.model_validate(data)

    def mailbox(self, account: MailAccount, secrets: AccountSecrets | None = None) -> Mailbox:
        return self.mailbox_factory(account, secrets or self.secrets(account))

    async def _count(self, owner: str) -> int:
        async with self._db() as db:
            count = await db.scalar(
                select(func.count()).select_from(MailAccount).where(MailAccount.owner == owner)
            )
        return int(count or 0)

    async def create(
        self,
        *,
        owner: str,
        kind: Kind,
        label: str,
        address: str,
        sender_name: str,
        settings: AccountSettings,
        secrets: AccountSecrets,
        check: bool = True,
    ) -> MailAccount:
        if await self._count(owner) >= self.settings.mail_max_accounts:
            raise MailError("too_many_accounts", str(self.settings.mail_max_accounts), status=429)
        account = MailAccount(
            id=new_id(),
            owner=owner,
            kind=kind,
            label=label,
            address=address,
            sender_name=sender_name,
            settings=settings.model_dump(),
            secrets="",
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        if check:
            await self.mailbox(account, secrets).check()
        account.secrets = self._box.encrypt_json(secrets.model_dump())
        async with self._db() as db, db.begin():
            db.add(account)
        logger.info("mail account %s added (%s)", account.id, kind)
        return account

    async def replace(
        self,
        account: MailAccount,
        *,
        label: str,
        address: str,
        sender_name: str,
        settings: AccountSettings,
        secrets: AccountSecrets,
        check: bool = True,
    ) -> MailAccount:
        candidate = MailAccount(
            id=account.id,
            owner=account.owner,
            kind=account.kind,
            label=label,
            address=address,
            sender_name=sender_name,
            settings=settings.model_dump(),
            secrets="",
            created_at=account.created_at,
            updated_at=utcnow(),
        )
        if check:
            await self.mailbox(candidate, secrets).check()
        async with self._db() as db, db.begin():
            stored = await db.get(MailAccount, account.id)
            if stored is None or stored.owner != account.owner:
                raise MailError("not_found", status=404)
            stored.label = label
            stored.address = address
            stored.sender_name = sender_name
            stored.settings = candidate.settings
            stored.secrets = self._box.encrypt_json(secrets.model_dump())
            stored.updated_at = candidate.updated_at
        return await self.account(account.owner, account.id)

    async def rename(
        self, account: MailAccount, *, label: str | None, sender_name: str | None
    ) -> MailAccount:
        async with self._db() as db, db.begin():
            stored = await db.get(MailAccount, account.id)
            if stored is None or stored.owner != account.owner:
                raise MailError("not_found", status=404)
            if label is not None:
                stored.label = label
            if sender_name is not None:
                stored.sender_name = sender_name
            stored.updated_at = utcnow()
        return await self.account(account.owner, account.id)

    async def remove(self, owner: str, account_id: str, *, journal_seq: int | None = None) -> None:
        async with self._db() as db, db.begin():
            removed = await remove_accounts(db, owner, [account_id])
            await store_applied(db, journal_seq)
        if not removed:
            raise MailError("not_found", status=404)
        self.forget([account_id])
        logger.info("mail account %s removed", account_id)

    async def remove_all(self, owner: str, *, journal_seq: int | None = None) -> int:
        async with self._db() as db, db.begin():
            ids = list(await db.scalars(select(MailAccount.id).where(MailAccount.owner == owner)))
            await remove_accounts(db, owner, ids)
            await store_applied(db, journal_seq)
        self.forget(ids)
        return len(ids)

    def forget(self, account_ids: list[str]) -> None:
        """Drop what is kept in memory for removed accounts (also after a removal through
        papaia Me, which works on the tables alone)."""
        for account_id in account_ids:
            self._refresh_locks.pop(account_id, None)

    # --- the conversation beside the mailbox ------------------------------------------------

    async def conversation(self, account: MailAccount, title: str) -> str:
        """The id of the account's conversation, created on first use."""
        for _attempt in (0, 1):
            async with self._db() as db:
                link = await db.get(MailConversation, account.id)
                if link is not None:
                    return link.conversation_id
            try:
                async with self._db() as db, db.begin():
                    conversation = Conversation(id=new_id(), owner=account.owner, title=title)
                    db.add(conversation)
                    await db.flush()
                    db.add(
                        MailConversation(
                            account_id=account.id,
                            conversation_id=conversation.id,
                            owner=account.owner,
                        )
                    )
                    await start_file_search(db, conversation.id, account.owner)
                return conversation.id
            except IntegrityError:
                continue  # created by a parallel request: read it again
        raise MailError("conversation_failed", status=409)

    async def account_of_conversation(self, owner: str, conversation_id: str) -> MailAccount | None:
        async with self._db() as db:
            return await db.scalar(
                select(MailAccount)
                .join(MailConversation, MailConversation.account_id == MailAccount.id)
                .where(
                    MailConversation.conversation_id == conversation_id,
                    MailConversation.owner == owner,
                    MailAccount.owner == owner,
                )
            )

    async def has_accounts(self, owner: str) -> bool:
        return await self._count(owner) > 0

    async def _store_secrets(self, account_id: str, secrets: AccountSecrets) -> None:
        async with self._db() as db, db.begin():
            stored = await db.get(MailAccount, account_id)
            if stored is not None:
                stored.secrets = self._box.encrypt_json(secrets.model_dump())

    # --- outlook.com ------------------------------------------------------------------------

    async def connect_microsoft(
        self, owner: str, tokens: TokenSet, profile: Profile
    ) -> MailAccount:
        """A new outlook.com account, or fresh tokens for one the person connected before."""
        if self.microsoft is None:
            raise MailError("outlook_not_configured", status=409)
        secrets = AccountSecrets(
            access_token=tokens.access_token,
            refresh_token=tokens.refresh_token,
            access_expires_at=tokens.expires_at,
        )
        for account in await self.accounts(owner):
            if account.kind == "outlook" and account.address.lower() == profile.address.lower():
                await self._store_secrets(account.id, secrets)
                return account
        return await self.create(
            owner=owner,
            kind="outlook",
            label="",
            address=profile.address,
            sender_name=profile.name,
            settings=AccountSettings(tenant=self.microsoft.tenant),
            secrets=secrets,
            check=False,
        )

    def _token_provider(self, account: MailAccount, secrets: AccountSecrets) -> TokenProvider:
        current = [secrets]

        async def token(force: bool) -> str:
            held = current[0]
            if (
                not force
                and held.access_token
                and held.access_expires_at > time.time() + _TOKEN_MARGIN
            ):
                return held.access_token
            if self.microsoft is None:
                raise MailError("outlook_not_configured", status=409)
            lock = self._refresh_locks.setdefault(account.id, asyncio.Lock())
            async with lock:
                # Another request may have refreshed while this one waited.
                fresh = self.secrets(await self.account(account.owner, account.id))
                if (
                    fresh.access_token
                    and fresh.access_token != held.access_token
                    and fresh.access_expires_at > time.time() + _TOKEN_MARGIN
                ):
                    current[0] = fresh
                    return fresh.access_token
                tokens = await self.microsoft.refresh(fresh.refresh_token or held.refresh_token)
                renewed = AccountSecrets(
                    access_token=tokens.access_token,
                    refresh_token=tokens.refresh_token,
                    access_expires_at=tokens.expires_at,
                )
                await self._store_secrets(account.id, renewed)
                current[0] = renewed
                return renewed.access_token

        return token

    # --- mailboxes --------------------------------------------------------------------------

    def _mailbox(self, account: MailAccount, secrets: AccountSecrets) -> Mailbox:
        max_bytes = self.settings.mail_max_message_bytes
        if account.kind == "outlook":
            return GraphMailbox(
                http=self._http,
                token=self._token_provider(account, secrets),
                max_message_bytes=max_bytes,
            )
        settings = AccountSettings.model_validate(account.settings)
        if settings.incoming is None:
            raise MailError("not_configured", status=409)
        outgoing_password = (
            secrets.password if settings.outgoing_same_login else secrets.outgoing_password
        )
        if account.kind == "imap":
            return ImapMailbox(
                incoming=settings.incoming,
                password=secrets.password,
                outgoing=settings.outgoing,
                outgoing_password=outgoing_password,
                save_sent=settings.save_sent,
                policy=self.policy,
                max_message_bytes=max_bytes,
            )
        if account.kind == "pop3":
            return Pop3Mailbox(
                incoming=settings.incoming,
                password=secrets.password,
                outgoing=settings.outgoing,
                outgoing_password=outgoing_password,
                policy=self.policy,
                max_message_bytes=max_bytes,
                flags=SeenStore(self._db, account.id),
            )
        raise MailError("not_configured", status=409)
