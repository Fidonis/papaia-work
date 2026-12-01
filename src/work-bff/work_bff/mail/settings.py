"""The stored settings of a mail account (`MailAccount.settings`), never holding a secret."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from work_bff.mail.net import Security


class ServerSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    host: str
    port: int
    security: Security = "ssl"
    username: str = ""


class AccountSettings(BaseModel):
    """IMAP and POP3 accounts: the incoming server and, for sending, an SMTP server."""

    model_config = ConfigDict(extra="ignore")

    incoming: ServerSettings | None = None
    outgoing: ServerSettings | None = None
    # The SMTP server signs in with the incoming server's user name and password.
    outgoing_same_login: bool = True
    # IMAP: file a copy of sent mail in the folder marked as "sent".
    save_sent: bool = True
    # outlook.com: the tenant the account was connected through.
    tenant: str | None = None


class AccountSecrets(BaseModel):
    """Decrypted content of `MailAccount.secrets`."""

    model_config = ConfigDict(extra="ignore")

    password: str = Field(default="", repr=False)
    outgoing_password: str = Field(default="", repr=False)
    access_token: str = Field(default="", repr=False)
    refresh_token: str = Field(default="", repr=False)
    access_expires_at: float = 0.0


Kind = Literal["imap", "pop3", "outlook"]
