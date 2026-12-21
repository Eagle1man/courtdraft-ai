"""Локальное обезличивание персональных данных.

Модуль не отправляет данные наружу и не удаляет исходники без явного
подтверждения человека. Публичный отчёт никогда не содержит сырых PII:
только категория, стабильный токен, отпечаток и место в документе.
"""

from __future__ import annotations

from .models import MaskingError, MaskingPolicy, MaskingResult, PIIFinding
from .text import assert_external_safe, mask_text

__all__ = [
    "MaskingError",
    "MaskingPolicy",
    "MaskingResult",
    "PIIFinding",
    "assert_external_safe",
    "mask_text",
]
