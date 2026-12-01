"""Connections to mail servers the person typed in.

work-bff connects to hosts named by people, so every connection goes through `NetPolicy`:
allowed hosts and ports, TLS unless the operator allows plain text, and no addresses in
private networks unless the operator allows them. The host is resolved once and the socket is
opened to exactly that address (no second lookup a changed DNS answer could redirect), while
TLS still checks the certificate against the host name.
"""

from __future__ import annotations

import imaplib
import ipaddress
import poplib
import smtplib
import socket
import ssl
from typing import Any, Literal

from work_bff.mail.model import MailError

Security = Literal["ssl", "starttls", "none"]

# Lines of HTML mail often exceed RFC 5322's 998 characters; poplib's default of 2048 would
# refuse such messages. imaplib already allows a million.
poplib._MAXLINE = 1_000_000  # type: ignore[attr-defined]


class NetPolicy:
    def __init__(
        self,
        *,
        ports: frozenset[int],
        hosts: tuple[str, ...] = (),
        allow_private: bool = False,
        allow_plaintext: bool = False,
        timeout: float = 20.0,
        ca_file: str | None = None,
    ) -> None:
        self.ports = ports
        self.hosts = hosts
        self.allow_private = allow_private
        self.allow_plaintext = allow_plaintext
        self.timeout = timeout
        self._ca_file = ca_file
        self._context: ssl.SSLContext | None = None

    def ssl_context(self) -> ssl.SSLContext:
        if self._context is None:
            context = ssl.create_default_context()
            if self._ca_file:
                context.load_verify_locations(cafile=self._ca_file)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            self._context = context
        return self._context

    def host_allowed(self, host: str) -> bool:
        if not self.hosts:
            return True
        host = host.lower().rstrip(".")
        for entry in self.hosts:
            if entry.startswith("."):
                if host.endswith(entry) or host == entry[1:]:
                    return True
            elif host == entry.rstrip("."):
                return True
        return False

    def check(self, host: str, port: int, security: Security) -> None:
        """The checks that need no network: run before saving an account."""
        if security == "none" and not self.allow_plaintext:
            raise MailError("plaintext_not_allowed", status=422)
        if port not in self.ports:
            raise MailError("port_not_allowed", str(port), status=422)
        if not self.host_allowed(host):
            raise MailError("host_not_allowed", host, status=422)

    def resolve(self, host: str, port: int, security: Security) -> str:
        """The address to connect to; every address the name resolves to must be allowed."""
        self.check(host, port, security)
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise MailError("host_unknown", host, status=422) from exc
        addresses = [str(info[4][0]) for info in infos]
        if not addresses:
            raise MailError("host_unknown", host, status=422)
        if not self.allow_private:
            for address in addresses:
                if not _is_public(address):
                    raise MailError("host_not_allowed", host, status=422)
        return addresses[0]


def _is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


# --- sockets to the resolved address --------------------------------------------------------


class PinnedIMAP4(imaplib.IMAP4):
    def __init__(self, host: str, port: int, *, address: str, timeout: float) -> None:
        self._pinned = address
        super().__init__(host, port, timeout=timeout)

    def _create_socket(self, timeout: float | None) -> socket.socket:
        return socket.create_connection((self._pinned, self.port), timeout)


class PinnedIMAP4SSL(imaplib.IMAP4_SSL):
    def __init__(
        self, host: str, port: int, *, address: str, context: ssl.SSLContext, timeout: float
    ) -> None:
        self._pinned = address
        super().__init__(host, port, ssl_context=context, timeout=timeout)

    def _create_socket(self, timeout: float | None) -> socket.socket:
        sock = socket.create_connection((self._pinned, self.port), timeout)
        context: ssl.SSLContext = self.ssl_context
        return context.wrap_socket(sock, server_hostname=self.host)


class PinnedPOP3(poplib.POP3):
    def __init__(self, host: str, port: int, *, address: str, timeout: float) -> None:
        self._pinned = address
        super().__init__(host, port, timeout=timeout)

    def _create_socket(self, timeout: float) -> socket.socket:
        return socket.create_connection((self._pinned, self.port), timeout)


class PinnedPOP3SSL(poplib.POP3_SSL):
    def __init__(
        self, host: str, port: int, *, address: str, context: ssl.SSLContext, timeout: float
    ) -> None:
        self._pinned = address
        super().__init__(host, port, context=context, timeout=timeout)

    def _create_socket(self, timeout: float) -> socket.socket:
        sock = socket.create_connection((self._pinned, self.port), timeout)
        context: ssl.SSLContext = self.context  # type: ignore[attr-defined]
        return context.wrap_socket(sock, server_hostname=self.host)


class PinnedSMTP(smtplib.SMTP):
    def __init__(self, host: str, port: int, *, address: str, timeout: float) -> None:
        self._pinned = address
        super().__init__(host, port, timeout=timeout)

    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        return socket.create_connection((self._pinned, port), timeout, self.source_address)


class PinnedSMTPSSL(smtplib.SMTP_SSL):
    def __init__(
        self, host: str, port: int, *, address: str, context: ssl.SSLContext, timeout: float
    ) -> None:
        self._pinned = address
        super().__init__(host, port, timeout=timeout, context=context)

    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        sock = socket.create_connection((self._pinned, port), timeout, self.source_address)
        # `host` is the name given to connect(); the certificate is checked against it.
        return self.context.wrap_socket(sock, server_hostname=host)


# --- errors ---------------------------------------------------------------------------------


def _text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    if isinstance(value, list | tuple):
        return " ".join(_text(v) for v in value)
    return str(value)


def translate(exc: BaseException) -> MailError:
    """A readable error for the person; the order matters (most are OSErrors)."""
    if isinstance(exc, MailError):
        return exc
    if isinstance(exc, ssl.SSLCertVerificationError):
        return MailError("tls_certificate", getattr(exc, "verify_message", "") or "", status=422)
    if isinstance(exc, ssl.SSLError):
        return MailError("tls_failed", exc.reason or "", status=502)
    if isinstance(exc, socket.gaierror):
        return MailError("host_unknown", status=422)
    if isinstance(exc, TimeoutError):
        return MailError("timeout", status=504)
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return MailError("auth_failed", _text(exc.smtp_error), status=422)
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        refused = ", ".join(sorted(exc.recipients))
        return MailError("recipients_refused", refused, status=422)
    if isinstance(exc, smtplib.SMTPSenderRefused):
        return MailError("sender_refused", _text(exc.smtp_error), status=422)
    if isinstance(exc, smtplib.SMTPNotSupportedError):
        return MailError("starttls_unsupported", status=422)
    if isinstance(exc, smtplib.SMTPResponseException):
        return MailError("send_failed", _text(exc.smtp_error), status=502)
    if isinstance(exc, smtplib.SMTPException):
        return MailError("send_failed", str(exc), status=502)
    if isinstance(exc, imaplib.IMAP4.abort):
        return MailError("connection_lost", str(exc), status=502)
    if isinstance(exc, imaplib.IMAP4.error):
        return MailError("protocol_error", str(exc), status=502)
    if isinstance(exc, poplib.error_proto):
        return MailError("protocol_error", _text(exc.args), status=502)
    if isinstance(exc, UnicodeError):
        return MailError("protocol_error", "unexpected characters", status=502)
    if isinstance(exc, OSError):
        return MailError("connect_failed", exc.strerror or "", status=502)
    return MailError("protocol_error", type(exc).__name__, status=502)
