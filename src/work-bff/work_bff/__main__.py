"""Entry point: `papaia-work-bff` or `python -m work_bff`."""

from __future__ import annotations

import ssl
from collections.abc import Callable

import uvicorn

from work_bff.config import get_settings
from work_bff.tls import TlsConfigError, server_context

ContextFactory = Callable[[uvicorn.Config, Callable[[], ssl.SSLContext]], ssl.SSLContext]


def _tls(files: tuple[str, str] | None) -> ContextFactory | None:
    """The listener's context, built before the server starts, so that a certificate or key
    it cannot use stops the start with a message naming the setting."""
    if files is None:
        return None
    try:
        context = server_context(*files)
    except TlsConfigError as exc:
        raise SystemExit(f"papaia-work-bff: {exc}") from None
    return lambda _config, _default: context


def main() -> None:
    settings = get_settings()
    uvicorn.run(
        "work_bff.main:create_app",
        factory=True,
        host=settings.listen_host,
        port=settings.listen_port,
        proxy_headers=True,
        forwarded_allow_ips=settings.forwarded_allow_ips,
        log_level=settings.log_level.lower(),
        ssl_context_factory=_tls(settings.tls_files),
    )


if __name__ == "__main__":
    main()
