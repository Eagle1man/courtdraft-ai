"""HS256-токены для AUTH_MODE=local.

Секрет берётся только из настроек (.env); access и refresh различаются
полем `typ`, поэтому refresh нельзя подсунуть вместо access. В off-режиме
функции не вызываются — роутеры работает без токенов.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt

from app.config import Settings
from app.models.entities import User


class InvalidTokenError(ValueError):
    """Токен недействителен или не того типа."""


def _secret(settings: Settings) -> str:
    # Ни в коем случае не падать обратно на `secret_key`: это публичная
    # константа репозитория, и токен с любым sub можно было бы подписать.
    value = (settings.session_secret or "").strip()
    if len(value) < 32:
        raise RuntimeError(
            "Для AUTH_MODE=local нужен SESSION_SECRET длиной не менее 32 символов"
        )
    return value


def issue_access(user: User, settings: Settings) -> tuple[str, int]:
    ttl = max(1, settings.jwt_access_ttl_min)
    now = datetime.now(UTC)
    payload = {
        "sub": str(user.id),
        "username": user.username,
        "role": user.role,
        "typ": "access",
        "jti": uuid.uuid4().hex,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=ttl)).timestamp()),
    }
    return jwt.encode(payload, _secret(settings), algorithm="HS256"), ttl * 60


def issue_refresh(user: User, settings: Settings) -> str:
    now = datetime.now(UTC)
    payload = {
        "sub": str(user.id),
        "typ": "refresh",
        "jti": uuid.uuid4().hex,
        "iat": int(now.timestamp()),
        "exp": int(
            (now + timedelta(hours=max(1, settings.jwt_refresh_ttl_hours))).timestamp()
        ),
    }
    # PyJWT приходит без type-маркера, поэтому encode() для mypy — Any.
    # Приводим явно: иначе strict-режим ругается на возврат Any как str.
    return str(jwt.encode(payload, _secret(settings), algorithm="HS256"))


def decode_token(token: str, settings: Settings, *, expected: str) -> dict[str, Any]:
    if not token:
        raise InvalidTokenError("нет токена")
    try:
        payload: dict[str, Any] = jwt.decode(
            token,
            _secret(settings),
            algorithms=["HS256"],
            options={"require": ["exp", "iat", "sub", "jti", "typ"]},
        )
    except jwt.PyJWTError as exc:
        raise InvalidTokenError("недействительный токен") from exc
    if payload.get("typ") != expected:
        raise InvalidTokenError("не тот тип токена")
    try:
        uuid.UUID(str(payload["sub"]))
    except ValueError as exc:
        raise InvalidTokenError("неверный subject") from exc
    return payload
