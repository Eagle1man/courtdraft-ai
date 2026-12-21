"""Active learning: выбор примеров для проверки человеком.

Модель ошибается неравномерно. Дообучать её на случайной выборке дорого и
медленно, поэтому в очередь на ревью попадают примеры, где студент
расходится с baseline, не уверен около порога решения или уже давал
ошибку в эксплуатации.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from app.distillation.errors import ErrorRegistry
from app.distillation.schema import CdtpModel, TaskType, TrainingExample

_DISAGREEMENT_GAP = 0.3
_NEAR_THRESHOLD_DISTANCE = 0.1
_RECENT_ERROR_PRIORITY = 0.9

_REASON_PRIORITY_ORDER = {
    "recent_error": 3,
    "disagreement": 2,
    "near_threshold": 1,
}


class ReviewCandidate(CdtpModel):
    """Кандидат на ручную проверку."""

    example_id: str
    task_type: TaskType
    reason: str  # "near_threshold" | "disagreement" | "recent_error"
    priority: float  # [0,1], больше = важнее


def _clamp_priority(value: float) -> float:
    if value < 0.0:
        return 0.0
    if value > 1.0:
        return 1.0
    return float(value)


def _candidate_reason_priority(candidate: tuple[str, float]) -> tuple[float, int]:
    reason, priority = candidate
    return priority, _REASON_PRIORITY_ORDER.get(reason, 0)


def select_for_review(
    examples: Sequence[TrainingExample],
    *,
    baseline_scores: Mapping[str, float],  # example_id -> score [0,1]
    student_scores: Mapping[str, float],
    errors: ErrorRegistry | None = None,
    limit: int = 50,
    threshold: float = 0.5,
) -> list[ReviewCandidate]:
    """Выбрать примеры, где ручная проверка даст максимум пользы."""
    if limit <= 0:
        return []

    unresolved_ids: set[str] = set()
    if errors is not None:
        unresolved_ids = {
            record.example_id
            for record in errors.unresolved()
            if record.example_id is not None
        }

    candidates: list[ReviewCandidate] = []
    for example in examples:
        example_id = example.example_id
        if example_id not in baseline_scores or example_id not in student_scores:
            continue

        baseline = float(baseline_scores[example_id])
        student = float(student_scores[example_id])
        reasons: list[tuple[str, float]] = []

        diff = abs(baseline - student)
        if diff >= _DISAGREEMENT_GAP:
            reasons.append(("disagreement", _clamp_priority(diff)))

        threshold_distance = abs(student - threshold)
        if threshold_distance <= _NEAR_THRESHOLD_DISTANCE:
            near_priority = (
                _NEAR_THRESHOLD_DISTANCE - threshold_distance
            ) / _NEAR_THRESHOLD_DISTANCE
            reasons.append(("near_threshold", _clamp_priority(near_priority)))

        if example_id in unresolved_ids:
            reasons.append(("recent_error", _RECENT_ERROR_PRIORITY))

        if not reasons:
            continue

        reason, priority = max(reasons, key=_candidate_reason_priority)
        candidates.append(
            ReviewCandidate(
                example_id=example_id,
                task_type=example.task_type,
                reason=reason,
                priority=priority,
            )
        )

    candidates.sort(key=lambda item: (-item.priority, item.example_id))
    return candidates[:limit]


def review_batch(
    candidates: Sequence[ReviewCandidate],
    *,
    size: int,
) -> list[list[ReviewCandidate]]:
    """Разбить очередь ревью на пачки фиксированного размера."""
    if size <= 0:
        msg = "size должен быть положительным"
        raise ValueError(msg)
    return [list(candidates[index : index + size]) for index in range(0, len(candidates), size)]
