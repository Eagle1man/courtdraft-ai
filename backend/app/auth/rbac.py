"""RBAC-зависимости: admin / lawyer / viewer.

При AUTH_MODE=off зависимости возвращают None и ничего не запрещают —
текущий интерфейс и A25 продолжают работать без токенов.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import cast

from fastapi import HTTPException, Request, status

from app.config import Settings
from app.services.case_service import db, session_scope

from .access import auth_enabled
from .jwt import InvalidTokenError, decode_token
from .service import AuthService


@dataclass(frozen=True)
class Principal:
    user_id: uuid.UUID
    username: str
    role: str


def _settings(request: Request) -> Settings:
    cfg = getattr(request.app.state, "settings", None)
    if cfg is None:
        raise HTTPException(status_code=500, detail="конфигурация приложения недоступна")
    return cast(Settings, cfg)


async def get_principal(request: Request) -> Principal | None:
    """Вернуть пользователя из Bearer access-токена или None в off-режиме."""
    cfg = _settings(request)
    if not auth_enabled(cfg):
        return None
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Нужен токен доступа",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        payload = decode_token(header.split(None, 1)[1].strip(), cfg, expected="access")
    except InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Недействительный токен",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    async with session_scope(db.factory) as session:
        user = await AuthService(session).get_user(uuid.UUID(str(payload["sub"])))
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Пользователь не активен",
        )
    return Principal(user_id=user.id, username=user.username, role=user.role)


def require_roles(*roles: str) -> Callable[[Request], Awaitable[Principal | None]]:
    """Фабрика зависимостей: в off-режиме доступен каждый, в local — только роли."""

    async def dependency(request: Request) -> Principal | None:
        principal = await get_principal(request)
        if principal is not None and principal.role not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Недостаточно прав",
            )
        return principal

    return dependency


require_admin = require_roles("admin")
