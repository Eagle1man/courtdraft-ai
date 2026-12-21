"""Модуль «Карточки дела»: схема, сервис и доменные ошибки.

Модель `CaseCard` объявлена в `app.models.entities`, чтобы её видели
`create_all` и Alembic; здесь — прикладной слой.
"""

from __future__ import annotations

from app.cards.schemas import (
    CardActionIn,
    CardCreate,
    CardGraphOut,
    CardOut,
)
from app.cards.service import (
    CardBlockedError,
    CardError,
    CardNotFoundError,
    CardService,
    CardValidationError,
)
from app.models.entities import CaseCard

__all__ = [
    "CardActionIn",
    "CardBlockedError",
    "CardCreate",
    "CardError",
    "CardGraphOut",
    "CardNotFoundError",
    "CardOut",
    "CardService",
    "CardValidationError",
    "CaseCard",
]
