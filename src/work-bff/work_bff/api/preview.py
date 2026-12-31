"""The document the HTML preview runs in (docs/adr/0002-html-preview.md).

The front end frames it without an origin (`sandbox="allow-scripts"`) and hands it the page a
model wrote. It cannot be the page itself or a `srcdoc` or `blob:` frame: those inherit the
policy of the workplace, which refuses the inline styles of a page. This document has a policy of
its own: inline styles and `data:` pictures, no request anywhere, and no script but its own,
which is named by its hash. It holds no data of anyone, so it needs no sign-in.
"""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter(prefix="/api/v1/preview", tags=["preview"])

_SCRIPT = Path(__file__).with_name("preview_frame.js").read_bytes().replace(b"\r\n", b"\n")
_DIGEST = base64.b64encode(hashlib.sha256(_SCRIPT).digest()).decode()
_DOCUMENT = (
    b'<!DOCTYPE html>\n<html><head><meta charset="utf-8"><title>Preview</title></head>\n'
    b"<body><script>" + _SCRIPT + b"</script></body></html>\n"
)

# `sandbox` holds also where someone opens the address itself.
POLICY = (
    "sandbox allow-scripts; default-src 'none'; "
    f"script-src 'sha256-{_DIGEST}'; style-src 'unsafe-inline'; "
    "img-src data:; media-src data:; font-src data:; "
    "form-action 'none'; base-uri 'none'; frame-ancestors 'self'"
)


@router.get("/frame", response_class=HTMLResponse, include_in_schema=False)
async def frame() -> HTMLResponse:
    return HTMLResponse(
        _DOCUMENT,
        headers={
            "Content-Security-Policy": POLICY,
            "X-DNS-Prefetch-Control": "off",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Cache-Control": "no-store",
        },
    )
