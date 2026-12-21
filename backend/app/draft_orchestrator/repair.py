"""Локальный repair loop для проблемной секции проекта судебного акта.

Модуль проверяет текст одной секции на детерминированные проблемы и,
при наличии callback-а регенерации, делает ограниченное число попыток
исправления. Глобальный документ не переписывается: чинится только
переданная секция.

Никаких сетевых вызовов и никаких обращений к LLM внутри модуля.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum

#: Максимум попыток ремонта. Больше двух не допускается, чтобы не
#: превращать локальный repair в бесконечный цикл.
_MAX_ATTEMPTS_HARD_LIMIT = 2

#: Коды детерминированных проблем секции.
CODE_EMPTY_OR_TOO_SHORT = "EMPTY_OR_TOO_SHORT"
CODE_TRUNCATED = "TRUNCATED"
CODE_UNSOURCED_AMOUNT = "UNSOURCED_AMOUNT"
CODE_UNSOURCED_DATE = "UNSOURCED_DATE"
CODE_NO_CITATION = "NO_CITATION"
CODE_REPAIR_ERROR = "REPAIR_ERROR"

#: Маркеры обрыва текста. Используются как дополнительный детерминированный
#: сигнал, когда вызывающая сторона уже пометила ответ как усечённый.
_TRUNCATION_MARKERS: tuple[str, ...] = (
    "...",
    "…",
    "[обрыв]",
    "[truncated]",
)


class RepairStatus(StrEnum):
    """Итог локального ремонта секции."""

    FIXED = "FIXED"
    UNFIXED = "UNFIXED"
    NO_ISSUES = "NO_ISSUES"
    REPAIR_UNAVAILABLE = "REPAIR_UNAVAILABLE"


@dataclass(slots=True)
class RepairIssue:
    """Детерминированно обнаруженная проблема в тексте секции."""

    code: str
    message: str
    blocking: bool = True


@dataclass(slots=True)
class RepairOutcome:
    """Результат локального ремонта одной секции."""

    section_key: str
    status: RepairStatus
    text: str
    attempts: int
    resolved: list[str] = field(default_factory=list)
    unsolved: list[RepairIssue] = field(default_factory=list)
    history: list[str] = field(default_factory=list)


def _looks_truncated(text: str, truncated: bool) -> bool:
    """Проверить явный признак обрыва ответа модели."""
    if truncated:
        return True
    stripped = text.rstrip()
    if not stripped:
        return False
    lowered = stripped.lower()
    return any(lowered.endswith(marker) for marker in _TRUNCATION_MARKERS)


def _has_citation(text: str, present_sources: list[str] | None) -> bool:
    """Проверить наличие цитаты/ссылки на известный источник.

    ``present_sources is None`` означает, что проверка цитирования не
    запрошена вызывающей стороной. Пустой список означает отсутствие
    доступных источников для ссылок.
    """
    if present_sources is None:
        return True
    if not present_sources:
        return False
    return any(source.strip() and source.strip() in text for source in present_sources)


def classify_issues(
    text: str,
    *,
    min_chars: int = 200,
    truncated: bool = False,
    unsourced_amounts: list[str] | None = None,
    unsourced_dates: list[str] | None = None,
    has_citation: bool = True,
) -> list[RepairIssue]:
    """Детерминированно найти проблемы качества в тексте секции.

    Функция не обращается к сети и не пытается угадывать факты. Она
    фиксирует только те проблемы, которые можно вывести из переданных
    аргументов и самого текста.
    """
    issues: list[RepairIssue] = []
    stripped = text.strip()

    if not stripped or len(stripped) < min_chars:
        issues.append(
            RepairIssue(
                code=CODE_EMPTY_OR_TOO_SHORT,
                message=(
                    f"Текст секции пустой или слишком короткий: "
                    f"{len(stripped)} символов при минимуме {min_chars}."
                ),
            )
        )

    if stripped and _looks_truncated(text, truncated):
        issues.append(
            RepairIssue(
                code=CODE_TRUNCATED,
                message="Текст секции выглядит обрезанным или незавершённым.",
            )
        )

    for amount in unsourced_amounts or []:
        value = amount.strip()
        if not value:
            continue
        issues.append(
            RepairIssue(
                code=CODE_UNSOURCED_AMOUNT,
                message=f"Сумма не подтверждена источниками: {value}.",
            )
        )

    for date_value in unsourced_dates or []:
        value = date_value.strip()
        if not value:
            continue
        issues.append(
            RepairIssue(
                code=CODE_UNSOURCED_DATE,
                message=f"Дата не подтверждена источниками: {value}.",
            )
        )

    if stripped and not has_citation:
        issues.append(
            RepairIssue(
                code=CODE_NO_CITATION,
                message="В тексте секции нет ссылки на доступный источник.",
            )
        )

    return issues


def _issue_codes(issues: list[RepairIssue]) -> list[str]:
    """Вернуть коды проблем в стабильном порядке."""
    return [issue.code for issue in issues]


def _blocking_issues(issues: list[RepairIssue]) -> list[RepairIssue]:
    """Отфильтровать только блокирующие проблемы."""
    return [issue for issue in issues if issue.blocking]


async def repair_section(
    section_key: str,
    text: str,
    *,
    regenerate: Callable[[str, list[RepairIssue], int], Awaitable[str]] | None,
    max_attempts: int = 2,
    present_sources: list[str] | None = None,
) -> RepairOutcome:
    """Выполнить локальный repair loop для одной секции.

    Алгоритм детерминированный:
    - сначала классифицируются текущие проблемы;
    - если проблем нет, регенерация не запускается;
    - если регенерация недоступна, проблемы возвращаются как есть;
    - иначе выполняется не более двух попыток регенерации.

    Исключение из ``regenerate`` не пробрасывается наружу: оно превращается
    в ``REPAIR_ERROR`` и статус ``UNFIXED``.
    """
    attempts_limit = max(0, min(max_attempts, _MAX_ATTEMPTS_HARD_LIMIT))
    has_citation = _has_citation(text, present_sources)
    current_issues = classify_issues(text, has_citation=has_citation)
    history: list[str] = []

    if not current_issues:
        return RepairOutcome(
            section_key=section_key,
            status=RepairStatus.NO_ISSUES,
            text=text,
            attempts=0,
            resolved=[],
            unsolved=[],
            history=["Проблем не найдено, ремонт не требуется."],
        )

    if regenerate is None:
        return RepairOutcome(
            section_key=section_key,
            status=RepairStatus.REPAIR_UNAVAILABLE,
            text=text,
            attempts=0,
            resolved=[],
            unsolved=current_issues,
            history=["Регенерация недоступна: проблемы зафиксированы без ремонта."],
        )

    current_text = text
    unresolved = current_issues
    resolved: list[str] = []
    attempts = 0

    for attempt in range(1, attempts_limit + 1):
        attempts = attempt
        before_codes = _issue_codes(unresolved)
        history.append(
            f"Попытка {attempt}: найдено проблем {len(unresolved)} ({', '.join(before_codes)})."
        )
        try:
            candidate_text = await regenerate(current_text, list(unresolved), attempt)
        except Exception as exc:  # noqa: BLE001 - repair loop не должен падать наружу
            error_issue = RepairIssue(
                code=CODE_REPAIR_ERROR,
                message=f"Ошибка регенерации секции: {exc.__class__.__name__}.",
            )
            history.append(
                f"Попытка {attempt}: регенерация завершилась исключением {exc.__class__.__name__}."
            )
            unsolved = [*unresolved, error_issue]
            return RepairOutcome(
                section_key=section_key,
                status=RepairStatus.UNFIXED,
                text=current_text,
                attempts=attempts,
                resolved=resolved,
                unsolved=unsolved,
                history=history,
            )

        current_text = candidate_text
        has_citation = _has_citation(current_text, present_sources)
        new_issues = classify_issues(current_text, has_citation=has_citation)
        new_codes = set(_issue_codes(new_issues))

        for code in before_codes:
            if code not in new_codes and code not in resolved:
                resolved.append(code)

        unresolved = new_issues
        if not _blocking_issues(new_issues):
            history.append(f"Попытка {attempt}: блокирующих проблем не осталось.")
            return RepairOutcome(
                section_key=section_key,
                status=RepairStatus.FIXED,
                text=current_text,
                attempts=attempts,
                resolved=resolved,
                unsolved=new_issues,
                history=history,
            )

        history.append(
            f"Попытка {attempt}: остались проблемы ({', '.join(_issue_codes(new_issues))})."
        )

    if attempts == 0:
        history.append("Лимит попыток равен 0: ремонт не выполнялся.")
        return RepairOutcome(
            section_key=section_key,
            status=RepairStatus.UNFIXED,
            text=current_text,
            attempts=0,
            resolved=resolved,
            unsolved=unresolved,
            history=history,
        )

    history.append("Лимит попыток исчерпан: часть проблем осталась.")
    return RepairOutcome(
        section_key=section_key,
        status=RepairStatus.UNFIXED,
        text=current_text,
        attempts=attempts,
        resolved=resolved,
        unsolved=unresolved,
        history=history,
    )
