"""Аутентификация M5: bootstrap, login, refresh.

Все эндпоинты доступны только при AUTH_MODE=local. В off-режиме они
возвращают 409, чтобы не создавать иллюзию защиты и не ломать UI.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any, cast

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.audit.chain import append
from app.auth.access import auth_enabled
from app.auth.jwt import InvalidTokenError, decode_token, issue_access, issue_refresh
from app.auth.service import AuthService
from app.auth.sessions import expires_at, generate_csrf_token, hash_token
from app.config import Settings
from app.ratelimit import limiter
from app.services.case_service import db, session_scope

router = APIRouter(prefix="/api/auth", tags=["auth"])

# Один процесс: сериализуем bootstrap, чтобы два параллельных запроса не
# создали двух admin. Для нескольких воркеров нужен внешний locks/синглтон
# в БД — фиксируется как ограничение одиночного инстанса.
_BOOTSTRAP_LOCK = asyncio.Lock()


class CredentialsIn(BaseModel):
    username: str = Field(min_length=1, max_length=150)
    password: str = Field(min_length=1, max_length=200)


class BootstrapIn(CredentialsIn):
    display_name: str = Field(default="", max_length=200)


class RefreshIn(BaseModel):
    refresh_token: str = Field(min_length=1)


def _settings(request: Request) -> Settings:
    cfg = getattr(request.app.state, "settings", None)
    if cfg is None:
        raise HTTPException(status_code=500, detail="конфигурация приложения недоступна")
    return cast(Settings, cfg)


def _require_local(cfg: Settings) -> None:
    if not auth_enabled(cfg):
        raise HTTPException(status_code=409, detail="Аутентификация выключена (AUTH_MODE=off)")


@router.post("/bootstrap", status_code=status.HTTP_201_CREATED)
async def bootstrap(payload: BootstrapIn, request: Request) -> dict[str, Any]:
    cfg = _settings(request)
    _require_local(cfg)
    if not cfg.auth_allow_bootstrap_admin:
        raise HTTPException(status_code=403, detail="Bootstrap администратора запрещён")
    async with _BOOTSTRAP_LOCK, session_scope(db.factory) as session:
        service = AuthService(session)
        if await service.users_count() > 0:
            raise HTTPException(status_code=409, detail="Администратор уже создан")
        user = await service.create_user(
            username=payload.username,
            password=payload.password,
            display_name=payload.display_name,
            role="admin",
        )
        await session.commit()
    return {"username": user.username, "role": user.role}


@router.post("/login")
@limiter.limit("5/minute")
async def login(payload: CredentialsIn, request: Request) -> dict[str, Any]:
    cfg = _settings(request)
    _require_local(cfg)
    async with session_scope(db.factory) as session:
        service = AuthService(session)
        user = await service.authenticate(payload.username, payload.password)
        if user is None:
            await service.log_event(
                event_type="login", success=False, username=payload.username
            )
            await session.commit()
            raise HTTPException(status_code=401, detail="Неверные имя или пароль")
        access, expires_in = issue_access(user, cfg)
        refresh = issue_refresh(user, cfg)
        from app.models.entities import UserSession

        session.add(
            UserSession(
                user_id=user.id,
                token_hash=hash_token(refresh),
                csrf_token=generate_csrf_token(),
                expires_at=expires_at(cfg.jwt_refresh_ttl_hours),
                ip=(request.client.host if request.client else "")[:64],
                user_agent=request.headers.get("user-agent", "")[:300],
            )
        )
        await service.log_event(
            event_type="login", success=True, user_id=user.id, username=user.username
        )
        await session.commit()
        actor, role = user.username, user.role
    append(
        cfg.audit_log_path,
        actor=actor,
        role=role,
        action="auth.login",
        status=200,
    )
    return {
        "access_token": access,
        "refresh_token": refresh,
        "token_type": "bearer",
        "expires_in": expires_in,
        "role": role,
    }


@router.post("/refresh")
@limiter.limit("10/minute")
async def refresh(payload: RefreshIn, request: Request) -> dict[str, Any]:
    cfg = _settings(request)
    _require_local(cfg)
    try:
        claims = decode_token(payload.refresh_token, cfg, expected="refresh")
    except InvalidTokenError as exc:
        raise HTTPException(status_code=401, detail="Недействительный refresh-токен") from exc

    from app.models.entities import UserSession

    async with session_scope(db.factory) as session:
        service = AuthService(session)
        old = await service.get_session_by_token(payload.refresh_token)
        if old is None:
            raise HTTPException(status_code=401, detail="Сессия отозвана или истекла")
        user = await service.get_user(uuid.UUID(str(claims["sub"])))
        if user is None or not user.is_active or user.id != old.user_id:
            raise HTTPException(status_code=401, detail="Пользователь не активен")
        access, expires_in = issue_access(user, cfg)
        new_refresh = issue_refresh(user, cfg)
        await service.revoke_session(old)
        session.add(
            UserSession(
                user_id=user.id,
                token_hash=hash_token(new_refresh),
                csrf_token=generate_csrf_token(),
                expires_at=expires_at(cfg.jwt_refresh_ttl_hours),
                ip=(request.client.host if request.client else "")[:64],
                user_agent=request.headers.get("user-agent", "")[:300],
            )
        )
        await session.commit()
        actor, role = user.username, user.role
    append(
        cfg.audit_log_path,
        actor=actor,
        role=role,
        action="auth.refresh",
        status=200,
    )
    return {
        "access_token": access,
        "refresh_token": new_refresh,
        "token_type": "bearer",
        "expires_in": expires_in,
        "role": role,
    }
