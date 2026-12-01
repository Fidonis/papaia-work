"""Entry point: `papaia-work-bff` or `python -m work_bff`."""

from __future__ import annotations

import uvicorn

from work_bff.config import get_settings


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
    )


if __name__ == "__main__":
    main()
