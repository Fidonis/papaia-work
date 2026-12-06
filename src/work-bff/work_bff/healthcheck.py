"""The image's health check: `python -m work_bff.healthcheck` asks work-bff's own port for
/healthz, over https while work-bff listens with TLS, and exits 0 on 200, 1 otherwise."""

from __future__ import annotations

import ssl
import sys

import httpx

from work_bff.config import get_settings
from work_bff.tls import probe_context


def probe(port: int, cert_file: str | None, *, timeout: float = 2.0) -> bool:
    """Whether the listener on 127.0.0.1:`port` answers /healthz with 200: plain HTTP without
    `cert_file`, otherwise https with exactly that certificate trusted."""
    verify: ssl.SSLContext | bool = True
    if cert_file:
        url, verify = f"https://127.0.0.1:{port}/healthz", probe_context(cert_file)
    else:
        url = f"http://127.0.0.1:{port}/healthz"
    try:
        # trust_env=False: no proxy from the environment between the check and its own port.
        response = httpx.get(url, timeout=timeout, verify=verify, trust_env=False)
    except httpx.HTTPError:
        return False
    return response.status_code == 200


def main() -> None:
    settings = get_settings()
    files = settings.tls_files
    sys.exit(0 if probe(settings.listen_port, files[0] if files else None) else 1)


if __name__ == "__main__":
    main()
