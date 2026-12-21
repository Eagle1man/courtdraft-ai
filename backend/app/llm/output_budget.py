"""Бюджеты токенов на вывод (output budgets) по типам задач.

Раздельные лимиты не дают короткой задаче тратить бюджет длинной и
подстраховывают локальную 4B-модель от обрезанного/пустого ответа.
Значения задаются в коде как дефолты и могут быть переопределены через
конфиг/вызов, но не выше бюджета задачи (см. resolve_max_tokens).
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class OutputTask(StrEnum):
    """Тип задачи генерации, для которой выделяется бюджет вывода."""

    FACT_EXTRACTION = "fact_extraction"
    LEGAL_QA = "legal_qa"
    DRAFT_OPERATIVE = "draft_operative"
    DRAFT_SECTION = "draft_section"
    DRAFT_FULL = "draft_full"


class OutputBudget(BaseModel):
    """Бюджет токенов вывода для одного типа задачи."""

    model_config = ConfigDict(frozen=True)

    task: OutputTask
    max_tokens: int = Field(gt=0, description="Верхняя граница токенов ответа")
    rationale: str = Field(min_length=1, description="Почему выбран такой лимит")


DEFAULT_OUTPUT_BUDGETS: dict[OutputTask, OutputBudget] = {
    OutputTask.FACT_EXTRACTION: OutputBudget(
        task=OutputTask.FACT_EXTRACTION,
        max_tokens=600,
        rationale=(
            "Извлечение фактов даёт короткий структурированный список; "
            "эталон умещается в ~400 токенов, запас под 4B-модель."
        ),
    ),
    OutputTask.LEGAL_QA: OutputBudget(
        task=OutputTask.LEGAL_QA,
        max_tokens=500,
        rationale=(
            "Ответ на правовой вопрос — 1-2 абзаца со ссылкой на норму; "
            "объём эталона небольшой, 4B-модель отвечает устойчиво."
        ),
    ),
    OutputTask.DRAFT_OPERATIVE: OutputBudget(
        task=OutputTask.DRAFT_OPERATIVE,
        max_tokens=700,
        rationale=(
            "Резолютивная часть — формульный текст фиксированного объёма; "
            "эталон ~300-500 токенов, запас для нумерации и сумм."
        ),
    ),
    OutputTask.DRAFT_SECTION: OutputBudget(
        task=OutputTask.DRAFT_SECTION,
        max_tokens=900,
        rationale=(
            "Одна секция мотивировочной части (факты/оценка) — до страницы текста; "
            "эталон ~600 токенов, 4B-модели нужен запас на связность."
        ),
    ),
    OutputTask.DRAFT_FULL: OutputBudget(
        task=OutputTask.DRAFT_FULL,
        max_tokens=2400,
        rationale=(
            "Полный проект документа из нескольких секций; эталон ~1500-2000 токенов, "
            "верхняя граница для локальной 4B-модели без потери связности."
        ),
    ),
}

# Причины остановки генерации, означающие обрезание по лимиту вывода.
_TRUNCATION_REASONS = frozenset({"length", "max_tokens", "max_output_tokens"})


def budget_for(
    task: OutputTask,
    overrides: dict[OutputTask, int] | None = None,
) -> OutputBudget:
    """Вернуть бюджет задачи с учётом переопределения.

    Переопределение применяется только если значение > 0, иначе ValueError.
    """
    base = DEFAULT_OUTPUT_BUDGETS[task]
    if overrides is None or task not in overrides:
        return base

    override_value = overrides[task]
    if override_value <= 0:
        msg = f"override для {task.value} должен быть > 0, получено {override_value}"
        raise ValueError(msg)

    return base.model_copy(update={"max_tokens": override_value})


def is_output_truncated(status: str | None) -> bool:
    """Проверить, означает ли статус завершения обрезание по лимиту вывода."""
    if status is None:
        return False
    return status.strip().lower() in _TRUNCATION_REASONS


def resolve_max_tokens(
    task: OutputTask,
    request_max_tokens: int | None = None,
    overrides: dict[OutputTask, int] | None = None,
) -> int:
    """Вычислить итоговый max_tokens для запроса.

    Если request_max_tokens задан и > 0 — берём минимум из запроса и бюджета
    задачи (нельзя превысить бюджет). Иначе возвращаем бюджет задачи.
    """
    budget = budget_for(task, overrides=overrides).max_tokens
    if request_max_tokens is not None and request_max_tokens > 0:
        return min(request_max_tokens, budget)
    return budget


def describe_budgets() -> str:
    """Сформировать markdown-таблицу бюджетов для отчёта."""
    lines = [
        "| Задача | max_tokens | Обоснование |",
        "|---|---:|---|",
    ]
    for task in OutputTask:
        budget = DEFAULT_OUTPUT_BUDGETS[task]
        rationale = budget.rationale.replace("|", "\\|")
        lines.append(f"| {task.value} | {budget.max_tokens} | {rationale} |")
    return "\n".join(lines)


__all__ = [
    "DEFAULT_OUTPUT_BUDGETS",
    "OutputBudget",
    "OutputTask",
    "budget_for",
    "describe_budgets",
    "is_output_truncated",
    "resolve_max_tokens",
]
