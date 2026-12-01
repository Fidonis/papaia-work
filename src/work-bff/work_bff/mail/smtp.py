"""Sending through SMTP (RFC 5321) for IMAP and POP3 accounts."""

from __future__ import annotations

import base64
import contextlib
import smtplib
from email.message import EmailMessage

import anyio

from work_bff.mail.model import MailError, Outgoing
from work_bff.mail.net import NetPolicy, PinnedSMTP, PinnedSMTPSSL, translate
from work_bff.mail.settings import ServerSettings


def connect(server: ServerSettings, password: str, policy: NetPolicy) -> smtplib.SMTP:
    address = policy.resolve(server.host, server.port, server.security)
    conn: smtplib.SMTP
    if server.security == "ssl":
        conn = PinnedSMTPSSL(
            server.host,
            server.port,
            address=address,
            context=policy.ssl_context(),
            timeout=policy.timeout,
        )
        conn.ehlo()
    else:
        conn = PinnedSMTP(server.host, server.port, address=address, timeout=policy.timeout)
        conn.ehlo()
        if server.security == "starttls":
            if not conn.has_extn("starttls"):
                with contextlib.suppress(Exception):
                    conn.close()
                raise MailError("starttls_unsupported", status=422)
            conn.starttls(context=policy.ssl_context())
            conn.ehlo()
    if server.username:
        try:
            _login(conn, server.username, password)
        except Exception:
            with contextlib.suppress(Exception):
                conn.close()
            raise
    return conn


def _login(conn: smtplib.SMTP, username: str, password: str) -> None:
    if (username + password).isascii():
        conn.login(username, password)
        return
    # smtplib encodes credentials as ASCII; AUTH PLAIN carries UTF-8 (RFC 4616).
    if "plain" not in conn.esmtp_features.get("auth", "").lower():
        raise MailError("auth_failed", "UTF-8 credentials need AUTH PLAIN", status=422)
    token = base64.b64encode(f"\0{username}\0{password}".encode()).decode("ascii")
    code, reply = conn.docmd("AUTH", f"PLAIN {token}")
    if code != 235:
        raise smtplib.SMTPAuthenticationError(code, reply)


def _check(server: ServerSettings, password: str, policy: NetPolicy) -> None:
    conn = connect(server, password, policy)
    with contextlib.suppress(Exception):
        conn.quit()


def _send(
    server: ServerSettings,
    password: str,
    policy: NetPolicy,
    mime: EmailMessage,
    message: Outgoing,
) -> list[str]:
    """Sends and returns the recipients the server refused while accepting others."""
    conn = connect(server, password, policy)
    try:
        refused = conn.send_message(
            mime, from_addr=message.from_address, to_addrs=message.recipients
        )
    finally:
        with contextlib.suppress(Exception):
            conn.quit()
    return sorted(refused)


async def check(server: ServerSettings, password: str, policy: NetPolicy) -> None:
    def call() -> None:
        try:
            _check(server, password, policy)
        except Exception as exc:
            raise translate(exc) from exc

    await anyio.to_thread.run_sync(call)


async def send(
    server: ServerSettings,
    password: str,
    policy: NetPolicy,
    mime: EmailMessage,
    message: Outgoing,
) -> list[str]:
    def call() -> list[str]:
        try:
            return _send(server, password, policy, mime, message)
        except Exception as exc:
            raise translate(exc) from exc

    return await anyio.to_thread.run_sync(call)
