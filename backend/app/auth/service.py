from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.entities import AuthEvent, User, UserSession

from .passwords import hash_password, verify_password
from .sessions import expires_at, generate_csrf_token, generate_session_token, hash_token


class AuthService:
    """Операции с учётными записями и сессиями (T8). Не подключён к API в T8a."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_user(self, user_id: uuid.UUID) -> User | None:
        return await self._session.get(User, user_id)

    async def get_user_by_username(self, username: str) -> User | None:
        stmt = select(User).where(User.username == username)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def users_count(self) -> int:
        stmt = select(User.id)
        return len(list((await self._session.execute(stmt)).scalars().all()))

    async def create_user(
        self,
        *,
        username: str,
        password: str,
        display_name: str = "",
        role: str = "user",
        is_active: bool = True,
    ) -> User:
        username = (username or "").strip()
        if not username:
            raise ValueError("username is required")
        if await self.get_user_by_username(username) is not None:
            raise ValueError("username already exists")
        user = User(
            username=username,
            display_name=display_name or username,
            role=role or "user",
            password_hash=hash_password(password),
            is_active=is_active,
        )
        self._session.add(user)
        await self._session.flush()
        return user

    async def authenticate(self, username: str, password: str) -> User | None:
        user = await self.get_user_by_username((username or "").strip())
        if user is None or not user.is_active:
            return None
        if not verify_password(password or "", user.password_hash):
            return None
        return user

    async def create_session(
        self,
        user: User,
        *,
        ttl_hours: int,
        ip: str = "",
        user_agent: str = "",
    ) -> tuple[str, UserSession]:
        token = generate_session_token()
        record = UserSession(
            user_id=user.id,
            token_hash=hash_token(token),
            csrf_token=generate_csrf_token(),
            expires_at=expires_at(ttl_hours),
            ip=(ip or "")[:64],
            user_agent=(user_agent or "")[:300],
        )
        self._session.add(record)
        await self._session.flush()
        return token, record

    async def get_session_by_token(self, token: str) -> UserSession | None:
        if not token:
            return None
        stmt = select(UserSession).where(UserSession.token_hash == hash_token(token))
        sess = (await self._session.execute(stmt)).scalar_one_or_none()
        if sess is None:
            return None
        if sess.revoked_at is not None:
            return None
        exp = sess.expires_at
        now = datetime.now(UTC)
        if exp.tzinfo is None:
            # на случай naive из БД
            if exp <= now.replace(tzinfo=None):
                return None
        elif exp <= now:
            return None
        return sess

    async def revoke_session(self, sess: UserSession) -> None:
        sess.revoked_at = datetime.now(UTC)
        await self._session.flush()

    async def log_event(
        self,
        *,
        event_type: str,
        success: bool = True,
        user_id: uuid.UUID | None = None,
        username: str = "",
        ip: str = "",
        detail: dict[str, Any] | None = None,
    ) -> AuthEvent:
        ev = AuthEvent(
            user_id=user_id,
            username=(username or "")[:150],
            event_type=event_type,
            success=success,
            ip=(ip or "")[:64],
            detail=detail or {},
        )
        self._session.add(ev)
        await self._session.flush()
        return ev
