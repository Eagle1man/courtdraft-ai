from __future__ import annotations

from app.config import AuthMode, Settings
from app.models.entities import Case, User


def auth_enabled(settings: Settings) -> bool:
    return getattr(settings, "auth_mode", AuthMode.OFF) == AuthMode.LOCAL


def can_access_case(case: Case, user: User | None, settings: Settings) -> bool:
    """Проверка доступа к делу (T8). При AUTH_MODE=off доступ не ограничивается."""
    if not auth_enabled(settings):
        return True
    if user is None:
        return False
    # owner_id ещё может быть не назначен у legacy-дел; политика назначения
    # уточняется на этапе review/T8b. По умолчанию — только владелец или admin.
    if getattr(user, "role", "") == "admin":
        return True
    owner_id = getattr(case, "owner_id", None)
    if owner_id is None:
        return False
    return bool(owner_id == user.id)
