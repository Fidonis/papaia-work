"""work-bff's TLS listener: both settings or neither, a certificate and key it can use or a
stopped start, TLS 1.3 only, and the health check in both modes."""

from __future__ import annotations

import contextlib
import os
import socket
import ssl
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from pydantic import ValidationError

from tlsfakes import FakeCA, Issued
from work_bff import __main__ as entry
from work_bff import healthcheck
from work_bff.config import Settings
from work_bff.healthcheck import probe
from work_bff.tls import TlsConfigError, server_context

SECRET = "t" * 40


def _settings(**values: Any) -> Settings:
    return Settings(_env_file=None, secret_key=SECRET, auth_mode="dev", **values)  # type: ignore[call-arg]


@pytest.fixture
def bff(tmp_path: Path) -> Issued:
    return FakeCA().issue(tmp_path / "work-bff", "work-bff", "papaia-work-bff")


class _Health(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200 if self.path == "/healthz" else 404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:
        pass


@contextlib.contextmanager
def _listener(context: ssl.SSLContext | None) -> Iterator[int]:
    """A /healthz server on a free port of 127.0.0.1, with TLS when `context` is given."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Health)
    if context is not None:
        server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


# --- settings ----------------------------------------------------------------------------------


@pytest.mark.parametrize("given", ["tls_cert_file", "tls_key_file"])
def test_one_file_without_the_other_is_refused(given: str) -> None:
    with pytest.raises(ValidationError, match="WORK_TLS_CERT_FILE and WORK_TLS_KEY_FILE go"):
        _settings(**{given: "/run/papaia/tls/tls.crt"})


def test_both_files_switch_tls_on_and_empty_values_leave_it_off() -> None:
    on = _settings(tls_cert_file="/run/papaia/tls/tls.crt", tls_key_file="/run/papaia/tls/tls.key")
    assert on.tls_files == ("/run/papaia/tls/tls.crt", "/run/papaia/tls/tls.key")
    # docker compose passes unset variables as empty strings.
    assert _settings(tls_cert_file="", tls_key_file="").tls_files is None
    assert _settings().tls_files is None


# --- the listener's context --------------------------------------------------------------------


def test_the_listener_offers_tls_1_3_only(bff: Issued) -> None:
    context = server_context(str(bff.cert), str(bff.key))
    assert context.minimum_version is ssl.TLSVersion.TLSv1_3
    old = ssl.create_default_context(cafile=bff.ca)
    old.maximum_version = ssl.TLSVersion.TLSv1_2
    with _listener(context) as port, socket.create_connection(("127.0.0.1", port)) as raw:
        with pytest.raises(ssl.SSLError):
            old.wrap_socket(raw, server_hostname="work-bff")
    # A client that trusts the CA and checks the name gets through.
    client = ssl.create_default_context(cafile=bff.ca)
    with _listener(context) as port, socket.create_connection(("127.0.0.1", port)) as raw:
        with client.wrap_socket(raw, server_hostname="work-bff") as tls:
            assert tls.version() == "TLSv1.3"


@pytest.mark.parametrize("missing", ["WORK_TLS_CERT_FILE", "WORK_TLS_KEY_FILE"])
def test_a_file_that_is_not_there_is_named(bff: Issued, tmp_path: Path, missing: str) -> None:
    gone = str(tmp_path / "gone.pem")
    cert, key = (gone, str(bff.key)) if missing == "WORK_TLS_CERT_FILE" else (str(bff.cert), gone)
    with pytest.raises(TlsConfigError, match=rf"^{missing} .* cannot be read"):
        server_context(cert, key)


@pytest.mark.skipif(
    os.name == "nt" or os.geteuid() == 0, reason="file modes; root reads every file"
)
def test_a_key_the_user_cannot_read_is_named(bff: Issued) -> None:
    bff.key.chmod(0)
    with pytest.raises(TlsConfigError, match=r"^WORK_TLS_KEY_FILE .* cannot be read"):
        server_context(str(bff.cert), str(bff.key))


def test_the_key_of_another_certificate_is_refused(bff: Issued, tmp_path: Path) -> None:
    other = FakeCA().issue(tmp_path / "other", "work-bff")
    with pytest.raises(TlsConfigError, match="are not a PEM certificate and its key"):
        server_context(str(bff.cert), str(other.key))


def test_an_encrypted_key_is_refused(tmp_path: Path) -> None:
    locked = FakeCA().issue(tmp_path / "locked", "work-bff", passphrase=b"secret passphrase")
    with pytest.raises(TlsConfigError, match="WORK_TLS_KEY_FILE is encrypted"):
        server_context(str(locked.cert), str(locked.key))


# --- start-up ----------------------------------------------------------------------------------


@pytest.fixture
def runs(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: calls.append({"app": app, **kwargs}))
    return calls


def test_without_files_work_bff_serves_plain_http(
    monkeypatch: pytest.MonkeyPatch, runs: list[dict[str, Any]]
) -> None:
    monkeypatch.setattr(entry, "get_settings", lambda: _settings(listen_port=8000))
    entry.main([])
    assert len(runs) == 1
    assert runs[0]["ssl_context_factory"] is None
    assert (runs[0]["app"], runs[0]["port"]) == ("work_bff.main:create_app", 8000)
    entry.main(["serve"])
    # The running answers and the debug releases are held in one process (WEB_CONCURRENCY).
    assert {call["workers"] for call in runs} == {1}
    assert len(runs) == 2


def test_an_unknown_argument_stops_with_the_usage(
    monkeypatch: pytest.MonkeyPatch, runs: list[dict[str, Any]], capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(entry, "get_settings", lambda: _settings(listen_port=8000))
    for args in (["erasure-replya"], ["person-erase", "x"], ["serve", "now"]):
        with pytest.raises(SystemExit) as stopped:
            entry.main(args)
        assert stopped.value.code == 2
    assert "usage: papaia-work-bff [serve | erasure-replay" in capsys.readouterr().err
    assert runs == []


def test_with_both_files_uvicorn_gets_the_tls_1_3_context(
    monkeypatch: pytest.MonkeyPatch, runs: list[dict[str, Any]], bff: Issued
) -> None:
    settings = _settings(tls_cert_file=str(bff.cert), tls_key_file=str(bff.key))
    monkeypatch.setattr(entry, "get_settings", lambda: settings)
    entry.main([])
    context = runs[0]["ssl_context_factory"](None, None)
    assert isinstance(context, ssl.SSLContext)
    assert context.minimum_version is ssl.TLSVersion.TLSv1_3


def test_a_key_it_cannot_use_stops_the_start_with_the_settings_name(
    monkeypatch: pytest.MonkeyPatch, runs: list[dict[str, Any]], bff: Issued, tmp_path: Path
) -> None:
    gone = str(tmp_path / "gone.key")
    monkeypatch.setattr(
        entry, "get_settings", lambda: _settings(tls_cert_file=str(bff.cert), tls_key_file=gone)
    )
    with pytest.raises(SystemExit) as stopped:
        entry.main([])
    assert str(stopped.value.code).startswith(f"papaia-work-bff: WORK_TLS_KEY_FILE ({gone})")
    assert runs == []


def test_uvicorn_serves_https_with_tls_1_3_only(bff: Issued) -> None:
    context = server_context(str(bff.cert), str(bff.key))

    async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok\n"})

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    config = uvicorn.Config(
        app, lifespan="off", log_level="warning", ssl_context_factory=lambda _c, _d: context
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        assert server.started
        assert probe(port, str(bff.cert))
        assert not probe(port, None)
        # uvicorn drops a TLS 1.2 handshake without an alert, so the client sees the connection
        # end (an SSLEOFError, or a reset on some platforms) instead of a protocol version alert.
        old = ssl.create_default_context(cafile=bff.ca)
        old.maximum_version = ssl.TLSVersion.TLSv1_2
        with socket.create_connection(("127.0.0.1", port), timeout=5) as raw:
            with pytest.raises((ssl.SSLError, ConnectionResetError)):
                old.wrap_socket(raw, server_hostname="work-bff")
        client = ssl.create_default_context(cafile=bff.ca)
        with socket.create_connection(("127.0.0.1", port), timeout=5) as raw:
            with client.wrap_socket(raw, server_hostname="work-bff") as tls:
                assert tls.version() == "TLSv1.3"
    finally:
        server.should_exit = True
        thread.join(10)
        sock.close()


# --- health check ------------------------------------------------------------------------------


def test_the_health_check_trusts_the_listeners_certificate_only(
    bff: Issued, tmp_path: Path
) -> None:
    with _listener(server_context(str(bff.cert), str(bff.key))) as port:
        assert probe(port, str(bff.cert))
        # Plain HTTP to the TLS listener, and a certificate it was not given, both fail.
        assert not probe(port, None)
        assert not probe(port, str(FakeCA().issue(tmp_path / "other", "work-bff").cert))


def test_the_health_check_asks_a_plain_listener_over_http(bff: Issued) -> None:
    with _listener(None) as port:
        assert probe(port, None)
        assert not probe(port, str(bff.cert))


@pytest.mark.parametrize("healthy", [True, False])
def test_the_health_check_exits_with_the_probes_answer(
    monkeypatch: pytest.MonkeyPatch, bff: Issued, healthy: bool
) -> None:
    settings = _settings(listen_port=8123, tls_cert_file=str(bff.cert), tls_key_file=str(bff.key))
    asked: list[tuple[int, str | None]] = []

    def fake_probe(port: int, cert_file: str | None) -> bool:
        asked.append((port, cert_file))
        return healthy

    monkeypatch.setattr(healthcheck, "get_settings", lambda: settings)
    monkeypatch.setattr(healthcheck, "probe", fake_probe)
    with pytest.raises(SystemExit) as done:
        healthcheck.main()
    assert done.value.code == (0 if healthy else 1)
    assert asked == [(8123, str(bff.cert))]
