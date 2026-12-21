"""Статус завершения генерации LLM.

Фиксирует, почему генерация остановилась. Обрезанный или пустой ответ
не считается полноценным документом (ТЗ п.6.5, docs/GENERATION_BUDGET_REPORT.md).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

# Причины остановки, которые означают обрыв по лимиту вывода.
_TRUNCATION_REASONS = frozenset({"length", "max_tokens", "max_output_tokens"})


class GenerationStatus(StrEnum):
    """Итог генерации."""

    GENERATED = "GENERATED"
    OUTPUT_TRUNCATED = "OUTPUT_TRUNCATED"
    EMPTY_OUTPUT = "EMPTY_OUTPUT"
    GENERATION_ERROR = "GENERATION_ERROR"


_STATUS_DESCRIPTIONS: dict[GenerationStatus, str] = {
    GenerationStatus.GENERATED: "Текст сгенерирован полностью.",
    GenerationStatus.OUTPUT_TRUNCATED: "Текст обрезан по лимиту ответа модели.",
    GenerationStatus.EMPTY_OUTPUT: "Модель вернула пустой ответ.",
    GenerationStatus.GENERATION_ERROR: "Генерация завершилась ошибкой.",
}


def classify_generation(
    text: str,
    finish_reason: str | None = None,
    error: str | None = None,
) -> GenerationStatus:
    """Определить статус завершения по ответу модели.

    Приоритеты:
    1. непустая ошибка -> GENERATION_ERROR;
    2. пустой/пробельный текст без ошибки -> EMPTY_OUTPUT;
    3. причина остановки из числа лимитов вывода -> OUTPUT_TRUNCATED;
    4. иначе -> GENERATED.
    """
    if error is not None and error.strip():
        return GenerationStatus.GENERATION_ERROR

    if not text.strip():
        return GenerationStatus.EMPTY_OUTPUT

    normalized_reason = (finish_reason or "").strip().lower()
    if normalized_reason in _TRUNCATION_REASONS:
        return GenerationStatus.OUTPUT_TRUNCATED

    return GenerationStatus.GENERATED


def is_complete(status: GenerationStatus) -> bool:
    """Полноценен ли результат (только полностью сгенерированный)."""
    return status is GenerationStatus.GENERATED


def describe_status(status: GenerationStatus) -> str:
    """Короткое русское объяснение статуса для отчёта/логов."""
    return _STATUS_DESCRIPTIONS[status]


@dataclass(slots=True)
class GenerationResult:
    """Результат генерации с зафиксированной причиной завершения."""

    text: str
    status: GenerationStatus
    finish_reason: str | None = None
    error: str | None = None

    @property
    def usable(self) -> bool:
        """Можно ли использовать текст как полноценный результат."""
        return self.status is GenerationStatus.GENERATED

    @property
    def requires_review(self) -> bool:
        """Требует ли результат проверки специалистом."""
        return self.status is not GenerationStatus.GENERATED


def build_generation_result(
    text: str,
    finish_reason: str | None = None,
    error: str | None = None,
) -> GenerationResult:
    """Построить GenerationResult, классифицировав завершение."""
    status = classify_generation(text, finish_reason=finish_reason, error=error)
    return GenerationResult(
        text=text,
        status=status,
        finish_reason=finish_reason,
        error=error,
    )
