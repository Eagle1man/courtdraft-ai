from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta

_TOKEN_BYTES = 32
_CSRF_BYTES = 16


def generate_session_token() -> str:
    return secrets.token_urlsafe(_TOKEN_BYTES)


def generate_csrf_token() -> str:
    return secrets.token_urlsafe(_CSRF_BYTES)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def tokens_equal(a: str, b: str) -> bool:
    return hmac.compare_digest(a or "", b or "")


def expires_at(hours: int) -> datetime:
    return datetime.now(UTC) + timedelta(hours=max(1, int(hours)))
