"""Модели masking-модуля без сырых персональных данных."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class MaskingError(ValueError):
    """Безопасное обезличивание невозможно. Дальнейшая отправка запрещена."""


@dataclass(frozen=True, slots=True)
class PIIFinding:
    """Публичная находка для ревью человека.

    ``value`` намеренно отсутствует: отчёт и JSON не должны стать ещё одной
    копией персональных данных. Для замены используется внутренний
    :class:`Detection`.
    """

    id: str
    category: str
    token: str
    fingerprint: str
    confidence: float
    start: int
    end: int
    location: dict[str, Any] = field(default_factory=dict)
    context: str = ""
    requires_review: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "category": self.category,
            "token": self.token,
            "fingerprint": self.fingerprint,
            "confidence": self.confidence,
            "start": self.start,
            "end": self.end,
            "location": self.location,
            "context": self.context,
            "requires_review": self.requires_review,
        }


@dataclass(frozen=True, slots=True)
class Detection:
    """Внутреннее совпадение. Сырое значение живёт только в памяти."""

    category: str
    value: str
    start: int
    end: int
    confidence: float
    location: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class MaskingPolicy:
    """Явная политика обезличивания.

    По умолчанию включены все высокоточные категории. Автоматическое
    применение выключено: человек сначала видит предпросмотр.
    """

    categories: frozenset[str] = frozenset(
        {
            "person",
            "phone",
            "email",
            "address",
            "birth_date",
            "passport",
            "snils",
            "inn",
            "bank_account",
            "card",
            "case_number",
            "rpo",
        }
    )
    require_confirmation: bool = True
    mask_known_names: bool = True

    def enabled(self, category: str) -> bool:
        return category in self.categories


@dataclass(frozen=True, slots=True)
class MaskingResult:
    text: str
    findings: tuple[PIIFinding, ...]
    residual: tuple[PIIFinding, ...] = ()
    # Только для замены внутри DOCX/PDF. Не попадает в JSON и repr.
    detections: tuple[Detection, ...] = field(default=(), repr=False)

    @property
    def safe(self) -> bool:
        return not self.residual

    def as_dict(self) -> dict[str, Any]:
        return {
            "masked_text": self.text,
            "findings": [item.as_dict() for item in self.findings],
            "residual": [item.as_dict() for item in self.residual],
            "safe": self.safe,
        }
