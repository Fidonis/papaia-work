"""The kit's me-v2 suite against the module API for papaia Me, in-process.

`papaia-kit conformance me-v2` talks HTTP to a running test instance; here the suite's HTTP
goes through the test client instead, with tokens of the test realm for papaia-work-me.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from urllib.parse import urlsplit

from fastapi.testclient import TestClient
from papaia_kit.conformance.me_v2 import (
    ME_V2_CHECKS,
    Http,
    MeTarget,
    _Reply,
    load_me_declaration,
    run_me_v2_suite,
)

from mefakes import AUDIENCE, ME_CLIENT, me_settings, realm
from work_bff.me.declaration import DECLARATION_FILE


class ClientHttp(Http):
    """The suite's HTTP over the test client: no server, no network."""

    def __init__(self, client: TestClient) -> None:
        super().__init__()
        self._client = client

    def send(
        self, method: str, url: str, body: bytes | None, headers: Mapping[str, str], timeout: float
    ) -> _Reply:
        del timeout  # in-process: the test client has no network to wait for
        parts = urlsplit(url)
        path = f"{parts.path}?{parts.query}" if parts.query else parts.path
        response = self._client.request(method, path, content=body, headers=dict(headers))
        lowered = {name.lower(): value for name, value in response.headers.items()}
        return _Reply(response.status_code, lowered, response.content)


def test_the_module_api_passes_the_me_v2_suite(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    # No session: papaia Me calls with tokens only.
    client = make_client(me_keys=realm().keys, **me_settings(tmp_path))
    target = MeTarget(
        url="http://127.0.0.1/api/me/settings",
        declaration=load_me_declaration(DECLARATION_FILE),
        tokens=realm(),
        audience=AUDIENCE,
        azp=ME_CLIENT,
        roles=("work-user",),
    )

    result = run_me_v2_suite(target, http=ClientHttp(client))

    assert [case.name for case in result.cases] == list(ME_V2_CHECKS)
    assert [(case.name, case.failures) for case in result.failed] == []
    # Nothing of the declaration is left out of the suite: fresh sign-in and receipts apply.
    assert result.properties == ()
