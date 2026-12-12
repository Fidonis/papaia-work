"""`POST /internal/lifecycle` for the core: a listener of its own, https with a required client
certificate, so the caller is known from the verified certificate (the main listener's server
does not hand the client certificate to the application).

The kit's `LifecycleHandler` serves the request: `erasure-replay` applies the journal,
`post-restore` ends the sessions of the backup. Only the caller `papaia-lifecycle` is served;
the name comes from the certificate's DNS names or common name. One request at a time is
applied (the kit's handler holds a lock); the TLS handshake runs in the request's thread.
"""

from __future__ import annotations

import json
import logging
import socket
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Any

from papaia_kit.correlation import CORRELATION_HEADER, correlation_id_from_headers

from work_bff.tls import MINIMUM_VERSION

if TYPE_CHECKING:
    from work_bff.erasure.journal import WorkErasure

logger = logging.getLogger(__name__)

PATH = "/internal/lifecycle"
CALLER = "papaia-lifecycle"
# The kit refuses a body above 1 KiB; one byte more is read to tell.
_MAX_BODY = 1025
_TIMEOUT = 30.0


def client_context(cert_file: str, key_file: str, client_ca_file: str) -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = MINIMUM_VERSION
    context.load_cert_chain(cert_file, key_file)
    context.load_verify_locations(cafile=client_ca_file)
    context.verify_mode = ssl.CERT_REQUIRED
    return context


def caller_of(cert: dict[str, Any] | None) -> str | None:
    """The caller's name from a verified certificate: `papaia-lifecycle` if the certificate
    names it, otherwise its first name (which the handler refuses)."""
    if not cert:
        return None
    names = [value for kind, value in cert.get("subjectAltName", ()) if kind == "DNS"]
    for rdn in cert.get("subject", ()):
        names += [value for key, value in rdn if key == "commonName"]
    if CALLER in names:
        return CALLER
    return names[0] if names else None


class _Handler(BaseHTTPRequestHandler):
    server: _Server
    protocol_version = "HTTP/1.1"
    timeout = _TIMEOUT

    def log_message(self, format: str, *args: Any) -> None:
        logger.debug("lifecycle listener: " + format, *args)

    def _answer(self, status: int, body: dict[str, Any], headers: dict[str, str]) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        kind = "application/problem+json" if status >= 400 else "application/json"
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)
        self.close_connection = True

    def do_POST(self) -> None:
        # The body first: closing with unread bytes would reset the connection before the
        # answer arrives.
        length = self.headers.get("Content-Length")
        size = int(length) if length is not None and length.isdigit() else 0
        body = self.rfile.read(min(size, _MAX_BODY))
        if self.path != PATH:
            self._answer(404, {"status": 404}, {})
            return
        connection = self.connection
        cert = connection.getpeercert() if isinstance(connection, ssl.SSLSocket) else None
        caller = caller_of(cert)
        correlation_id = correlation_id_from_headers(list(self.headers.items()))
        status, answer, headers = self.server.erasure.handle_lifecycle(
            body, caller=caller, correlation_id=correlation_id
        )
        headers.setdefault(CORRELATION_HEADER, correlation_id)
        self._answer(status, answer, headers)

    def do_GET(self) -> None:
        self._answer(405, {"status": 405}, {"Allow": "POST"})


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self, address: tuple[str, int], context: ssl.SSLContext, erasure: WorkErasure
    ) -> None:
        self.context = context
        self.erasure = erasure
        super().__init__(address, _Handler)

    def finish_request(self, request: Any, client_address: Any) -> None:
        # The handshake in the request's thread: a slow client never holds up the others.
        if not isinstance(request, socket.socket):
            return
        request.settimeout(_TIMEOUT)
        try:
            wrapped = self.context.wrap_socket(request, server_side=True)
        except (ssl.SSLError, OSError):
            return
        super().finish_request(wrapped, client_address)


class LifecycleListener:
    def __init__(
        self,
        erasure: WorkErasure,
        *,
        host: str,
        port: int,
        cert_file: str,
        key_file: str,
        client_ca_file: str,
    ) -> None:
        context = client_context(cert_file, key_file, client_ca_file)
        self._server = _Server((host, port), context, erasure)
        self._thread = threading.Thread(
            target=self._server.serve_forever, name="lifecycle-listener", daemon=True
        )

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    def start(self) -> None:
        self._thread.start()
        logger.info("lifecycle listener on port %d (client certificate required)", self.port)

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)
