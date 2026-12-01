"""Keys derived from WORK_SECRET_KEY (token encryption, session hashes, pseudonyms) and the
box for mail credentials, which has keys of its own (WORK_MAIL_CREDENTIALS_KEY)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from typing import Any

from cryptography.fernet import Fernet, InvalidToken, MultiFernet


class Crypto:
    def __init__(self, secret_key: str) -> None:
        root = secret_key.encode("utf-8")
        self._fernet = Fernet(base64.urlsafe_b64encode(_derive(root, b"session-tokens")))
        self._pseudonym_key = _derive(root, b"litellm-user")

    def encrypt_json(self, data: dict[str, Any]) -> str:
        return self._fernet.encrypt(json.dumps(data).encode("utf-8")).decode("ascii")

    def decrypt_json(self, token: str, *, ttl: int | None = None) -> dict[str, Any] | None:
        try:
            raw = self._fernet.decrypt(token.encode("ascii"), ttl=ttl)
        except (InvalidToken, ValueError):
            return None
        value = json.loads(raw)
        return value if isinstance(value, dict) else None

    def pseudonym(self, sub: str) -> str:
        """Stable id of a person for LiteLLM budgets; the subject itself never leaves."""
        digest = hmac.new(self._pseudonym_key, sub.encode("utf-8"), hashlib.sha256)
        return "work-" + digest.hexdigest()[:32]


class SecretBox:
    """Encrypts long-lived secrets: the passwords and tokens of mail accounts, and the provider
    tokens and keys of MCP servers.

    Its keys are separate from WORK_SECRET_KEY, so rotating the session key does not lose the
    accounts. The first key encrypts; every key decrypts. `purpose` separates the boxes, so a
    value of one can never be opened by another even when the operator reuses a key.
    """

    def __init__(self, keys: list[str], purpose: bytes = b"mail-credentials") -> None:
        if not keys:
            raise ValueError("SecretBox needs at least one key")
        self._fernet = MultiFernet(
            [Fernet(base64.urlsafe_b64encode(_derive(k.encode("utf-8"), purpose))) for k in keys]
        )

    def encrypt_json(self, data: dict[str, Any]) -> str:
        return self._fernet.encrypt(json.dumps(data).encode("utf-8")).decode("ascii")

    def decrypt_json(self, token: str) -> dict[str, Any] | None:
        try:
            raw = self._fernet.decrypt(token.encode("ascii"))
        except (InvalidToken, ValueError):
            return None
        value = json.loads(raw)
        return value if isinstance(value, dict) else None


def _derive(root: bytes, purpose: bytes) -> bytes:
    return hmac.new(root, purpose, hashlib.sha256).digest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def tokens_equal(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))
