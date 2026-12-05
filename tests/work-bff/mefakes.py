"""papaia Me in tests: a realm key, person tokens for the audience papaia-work-me, the allow list
of the realm sync and a client of the module API."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable, Coroutine, Sequence
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Any

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from jwt.algorithms import RSAAlgorithm
from papaia_kit.authz import KeySet

from mailfakes import MAIL_KEY

ISSUER = "https://login.example.test/realms/papaia"
AUDIENCE = "papaia-work-me"
ME_CLIENT = "papaia-me"
BASE = "/api/me/settings"
DATA = "/api/me/data"
KID = "me-test-1"
# The dev person of the tests: the same person signs in to the workplace with a session.
PERSON = "dev-user"
SCHEMA: dict[str, Any] = json.loads(
    (files("papaia_kit") / "_data/schemas/me-contract.v2.schema.json").read_text(encoding="utf-8")
)
EXPORT_SCHEMA_FILE = (
    Path(__file__).resolve().parents[2] / "src/work-bff/work_bff/me/work-export-1.json"
)


class Realm:
    """Signs person tokens as the identity provider does for a token exchanged by papaia Me."""

    def __init__(self) -> None:
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public = json.loads(RSAAlgorithm.to_jwk(self.key.public_key()))
        public.update({"kid": KID, "alg": "RS256", "use": "sig"})
        self.keys = KeySet.from_jwks({"keys": [public]})

    def token(
        self,
        *,
        sub: str = PERSON,
        azp: str = ME_CLIENT,
        aud: str | list[str] = AUDIENCE,
        roles: Sequence[str] | Any = ("work-user",),
        auth_age: int = 0,
        issuer: str = ISSUER,
    ) -> str:
        now = int(time.time())
        claims = {
            "iss": issuer,
            "sub": sub,
            "sid": str(uuid.uuid4()),
            "azp": azp,
            "aud": aud,
            "typ": "Bearer",
            "iat": now,
            "exp": now + 300,
            "auth_time": now - auth_age,
            "roles": list(roles),
        }
        return jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": KID})


@cache
def realm() -> Realm:
    # One key for the whole run: generating RSA keys is slow.
    return Realm()


def allow_list(folder: Path, clients: dict[str, list[str]] | None = None) -> Path:
    path = folder / "azp-allowlist.json"
    released = clients if clients is not None else {ME_CLIENT: ["read", "write", "delete"]}
    path.write_text(json.dumps({"version": 1, "audiences": {AUDIENCE: released}}), encoding="utf-8")
    return path


def me_settings(folder: Path) -> dict[str, Any]:
    """Settings overrides that switch the module API on, with the mail module."""
    return {
        "me_allowlist_file": str(allow_list(folder)),
        "oidc_issuer": ISSUER,
        "mail_credentials_key": MAIL_KEY,
    }


def bearer(token: str | None = None, **headers: str) -> dict[str, str]:
    sent = {"Authorization": f"Bearer {token or realm().token()}"}
    sent.update(headers)
    return sent


def new_key() -> str:
    return f'"{uuid.uuid4()}"'


def shape(body: object, definition: str) -> None:
    """`body` has the shape of `$defs/<definition>` of the personal-area contract."""
    validator = Draft202012Validator({"$ref": f"#/$defs/{definition}", "$defs": SCHEMA["$defs"]})
    problems = [f"{list(e.absolute_path)} {e.message}" for e in validator.iter_errors(body)]
    assert problems == [], problems


def contract_error(response: httpx.Response, status: int, code: str) -> dict[str, Any]:
    """The contract's error body with `status` and `code`, never cached."""
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/problem+json"
    assert "no-store" in response.headers["cache-control"]
    body: dict[str, Any] = response.json()
    assert body["code"] == code, body
    assert body["correlation_id"] == response.headers["X-Papaia-Correlation-Id"]
    shape(body, "error")
    return body


def run(client: TestClient, work: Callable[[], Coroutine[Any, Any, Any]]) -> Any:
    """Run `work` on the event loop of the app (database rows a test needs)."""
    portal = client.portal
    assert portal is not None
    return portal.call(work)
