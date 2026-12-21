"""Узкий публичный интерфейс auth-слоя (T8/M5).

Пакет не перечисляет примитивы паролей и сессий: это внутренние детали
`passwords.py` и `sessions.py`. Наружу отдаём только то, чем пользуются
роутеры и оркестратор.
"""

from .jwt import InvalidTokenError
from .rbac import Principal, get_principal, require_admin, require_roles
from .service import AuthService

__all__ = [
    "AuthService",
    "InvalidTokenError",
    "Principal",
    "get_principal",
    "require_admin",
    "require_roles",
]
