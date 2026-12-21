"""Детерминированная проверка целостности доказательного фрагмента.

Модуль проверяет, что фрагмент (цитата + offsets + hash + версия источника)
действительно соответствует versioned source text. Никаких обращений к БД,
LLM или сети — только переданные данные.

Почему отдельный модуль, а не расширение source_integrity.py:
source_integrity проверяет ссылку «имя документа + цитата» по словарю
источников. Здесь проверяется канонический EvidenceFragment с offsets,
hash и source_version — другой контракт (ТЗ §3.4, design §2/§4).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from app.validation.evidence import normalize

__all__ = [
    "EvidenceFragmentStatus",
    "FragmentInput",
    "IntegrityResult",
    "IntegrityStatus",
    "validate_fragment",
]


class IntegrityStatus(StrEnum):
    """Результат проверки целостности фрагмента."""

    VALID = "VALID"
    MISMATCH = "MISMATCH"
    OUT_OF_RANGE = "OUT_OF_RANGE"
    VERSION_MISMATCH = "VERSION_MISMATCH"
    SOURCE_UNAVAILABLE = "SOURCE_UNAVAILABLE"
    EMPTY_QUOTE = "EMPTY_QUOTE"


class EvidenceFragmentStatus(StrEnum):
    """Предлагаемый статус EvidenceFragment (ТЗ §3.4, design §4.1).

    Только предложение: запись в БД не выполняется.
    """

    EXTRACTED = "EXTRACTED"
    SOURCE_VERIFIED = "SOURCE_VERIFIED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    SOURCE_UNAVAILABLE = "SOURCE_UNAVAILABLE"


@dataclass(frozen=True, slots=True)
class FragmentInput:
    """Входные данные доказательного фрагмента для проверки."""

    quote: str
    char_start: int | None
    char_end: int | None
    text_hash: str | None = None
    source_version: str | None = None


@dataclass(frozen=True, slots=True)
class IntegrityResult:
    """Результат проверки целостности.

    ``suggested_fragment_status`` — предложение статуса для EvidenceFragment;
    валидатор его только вычисляет, не записывает.
    """

    ok: bool
    status: IntegrityStatus
    reason: str
    normalized_quote: str
    suggested_fragment_status: EvidenceFragmentStatus
    match_mode: str = "absent"

    def to_dict(self) -> dict[str, Any]:
        """Сериализация в обычный словарь (удобно для логов/тестов)."""
        return {
            "ok": self.ok,
            "status": self.status.value,
            "reason": self.reason,
            "normalized_quote": self.normalized_quote,
            "suggested_fragment_status": self.suggested_fragment_status.value,
            "match_mode": self.match_mode,
        }


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _fail(
    status: IntegrityStatus,
    reason: str,
    normalized_quote: str,
    *,
    fragment_status: EvidenceFragmentStatus,
    match_mode: str = "absent",
) -> IntegrityResult:
    return IntegrityResult(
        ok=False,
        status=status,
        reason=reason,
        normalized_quote=normalized_quote,
        suggested_fragment_status=fragment_status,
        match_mode=match_mode,
    )


def validate_fragment(
    fragment: FragmentInput,
    *,
    source_text: str | None,
    source_version: str | None,
    expected_version: str | None = None,
) -> IntegrityResult:
    """Проверить целостность фрагмента против versioned source text.

    Проверки выполняются в порядке, который даёт наиболее конкретную причину
    отказа. При отсутствии источника или несовпадении версии проверка
    завершается сразу (fail-closed): нельзя подтверждать фрагмент без
    доказуемой привязки к конкретной версии текста.
    """
    normalized_quote = normalize(fragment.quote)

    if not fragment.quote.strip():
        return _fail(
            IntegrityStatus.EMPTY_QUOTE,
            "Цитата пуста",
            normalized_quote,
            fragment_status=EvidenceFragmentStatus.REVIEW_REQUIRED,
        )

    if source_text is None:
        return _fail(
            IntegrityStatus.SOURCE_UNAVAILABLE,
            "Исходный текст недоступен для проверки",
            normalized_quote,
            fragment_status=EvidenceFragmentStatus.SOURCE_UNAVAILABLE,
        )

    # Версия проверяется до сравнения offsets: offsets валидны только внутри
    # той версии текста, для которой они были извлечены (design §2.2).
    if expected_version is not None:
        if fragment.source_version != expected_version:
            return _fail(
                IntegrityStatus.VERSION_MISMATCH,
                (
                    "Версия источника не совпадает: "
                    f"fragment={fragment.source_version!r}, expected={expected_version!r}"
                ),
                normalized_quote,
                fragment_status=EvidenceFragmentStatus.REVIEW_REQUIRED,
            )
    elif (
        fragment.source_version is not None
        and source_version is not None
        and fragment.source_version != source_version
    ):
        return _fail(
            IntegrityStatus.VERSION_MISMATCH,
            (
                "Версия источника не совпадает: "
                f"fragment={fragment.source_version!r}, source={source_version!r}"
            ),
            normalized_quote,
            fragment_status=EvidenceFragmentStatus.REVIEW_REQUIRED,
        )

    start = fragment.char_start
    end = fragment.char_end
    if start is None or end is None:
        return _fail(
            IntegrityStatus.OUT_OF_RANGE,
            "Offsets отсутствуют: нельзя подтвердить позицию цитаты",
            normalized_quote,
            fragment_status=EvidenceFragmentStatus.REVIEW_REQUIRED,
        )
    if start < 0 or end < 0 or start >= end or end > len(source_text):
        return _fail(
            IntegrityStatus.OUT_OF_RANGE,
            (
                "Offsets вне диапазона source text: "
                f"start={start}, end={end}, text_len={len(source_text)}"
            ),
            normalized_quote,
            fragment_status=EvidenceFragmentStatus.REVIEW_REQUIRED,
        )

    actual = source_text[start:end]
    exact_match = actual == fragment.quote
    normalized_match = normalize(actual) == normalized_quote

    if not exact_match and not normalized_match:
        return _fail(
            IntegrityStatus.MISMATCH,
            "Цитата не совпадает с фрагментом source text по указанным offsets",
            normalized_quote,
            fragment_status=EvidenceFragmentStatus.REVIEW_REQUIRED,
        )

    # Hash проверяется после совпадения цитаты: он подтверждает, что проверяем
    # именно тот фрагмент, а не случайно совпавший текст на других offsets.
    if fragment.text_hash:
        quote_hash = _sha256_text(fragment.quote)
        actual_hash = _sha256_text(actual)
        if fragment.text_hash not in {quote_hash, actual_hash}:
            return _fail(
                IntegrityStatus.MISMATCH,
                "Хэш фрагмента не совпадает с цитатой/фрагментом источника",
                normalized_quote,
                fragment_status=EvidenceFragmentStatus.REVIEW_REQUIRED,
                match_mode="exact" if exact_match else "normalized",
            )

    if exact_match:
        return IntegrityResult(
            ok=True,
            status=IntegrityStatus.VALID,
            reason="Цитата подтверждена по offsets в versioned source text",
            normalized_quote=normalized_quote,
            suggested_fragment_status=EvidenceFragmentStatus.SOURCE_VERIFIED,
            match_mode="exact",
        )

    # Нормализованное совпадение подтверждает позицию, но не является
    # байт-в-байт доказательством (design §2.1): статус REVIEW_REQUIRED.
    return IntegrityResult(
        ok=True,
        status=IntegrityStatus.VALID,
        reason="Цитата совпала после нормализации; требуется ручная проверка",
        normalized_quote=normalized_quote,
        suggested_fragment_status=EvidenceFragmentStatus.REVIEW_REQUIRED,
        match_mode="normalized",
    )
