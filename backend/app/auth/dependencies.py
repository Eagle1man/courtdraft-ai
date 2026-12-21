from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from app.config import Settings, get_settings
from app.models.entities import User

from .access import auth_enabled


async def get_current_user_optional(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> User | None:
    """Возвращает пользователя по cookie-сессии или None.

    T8a: зависимость-помощник, не подключена к существующим роутам. При
    AUTH_MODE=off всегда возвращает None без побочных эффектов.
    Реальное разрешение сессии через БД будет подключаться в T8b вместе с
    DI сессии БД в auth-роутерах.
    """
    if not auth_enabled(settings):
        return None
    # Заглушка до T8b: не пытаемся читать БД здесь, чтобы не менять поведение
    # существующих маршрутов. T8b добавит полноценную dependency с DB session.
    return None


def require_auth_enabled(settings: Settings) -> None:
    if not auth_enabled(settings):
        raise RuntimeError("AUTH_MODE is off")
