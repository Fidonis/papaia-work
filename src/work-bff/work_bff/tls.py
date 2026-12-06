"""work-bff's TLS listener (`WORK_TLS_CERT_FILE`, `WORK_TLS_KEY_FILE`) and the client side of the
image's health check (`work_bff.healthcheck`)."""

from __future__ import annotations

import ssl

# The papaia core's proxy speaks TLS 1.3 to module services; nothing older is offered.
MINIMUM_VERSION = ssl.TLSVersion.TLSv1_3


class TlsConfigError(ValueError):
    """A certificate or a key work-bff cannot listen with; the message names the setting."""


def _no_passphrase() -> str:
    raise TlsConfigError(
        "WORK_TLS_KEY_FILE is encrypted: work-bff reads a key without a passphrase"
    )


def server_context(cert_file: str, key_file: str) -> ssl.SSLContext:
    """The context of the listener. TlsConfigError when a file cannot be read by the user the
    process runs as, or when the two are not a certificate and its key."""
    for name, path in (("WORK_TLS_CERT_FILE", cert_file), ("WORK_TLS_KEY_FILE", key_file)):
        try:
            with open(path, "rb"):
                pass
        except OSError as exc:
            raise TlsConfigError(f"{name} ({path}) cannot be read: {exc.strerror}") from None
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = MINIMUM_VERSION
    try:
        context.load_cert_chain(cert_file, key_file, password=_no_passphrase)
    except ssl.SSLError as exc:
        raise TlsConfigError(
            "WORK_TLS_CERT_FILE and WORK_TLS_KEY_FILE are not a PEM certificate and its key "
            f"({exc.reason or exc})"
        ) from None
    return context


def probe_context(cert_file: str) -> ssl.SSLContext:
    """The client context of the health check, which calls the own listener on the loopback
    address: it trusts the certificate the listener was given (with its chain) and no other, and
    checks no name, because the certificate names the service, not the loopback address."""
    context = ssl.create_default_context(cafile=cert_file)
    context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    context.check_hostname = False
    context.minimum_version = MINIMUM_VERSION
    return context
