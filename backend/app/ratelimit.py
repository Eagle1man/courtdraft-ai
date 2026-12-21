"""Ограничение частоты запросов (slowapi).

Лимитер один на процесс; включается/выключается настройкой
RATE_LIMIT_ENABLED при сборке приложения.
"""

from slowapi import Limiter
from slowapi.util import get_remote_address

limiter = Limiter(key_func=get_remote_address)
