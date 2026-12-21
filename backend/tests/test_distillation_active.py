"""Тесты active learning для выбора примеров на ручную проверку."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.distillation.errors import ErrorKind, ErrorRecord, ErrorRegistry
from app.distillation.evaluation.active import ReviewCandidate, review_batch, select_for_review
from app.distillation.schema import SourceMode, TaskType, TrainingExample


def _example(example_id: str, *, task_type: TaskType = TaskType.FACT_EXTRACTION) -> TrainingExample:
    return TrainingExample(
        example_id=example_id,
        task_id=f"task-{example_id}",
        task_type=task_type,
        source_mode=SourceMode.SYNTHETIC,
        input={"text": "исходный текст"},
        output={"value": example_id},
        teacher_provider="mock",
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


def _error(example_id: str, *, resolved: bool = False) -> ErrorRecord:
    return ErrorRecord(
        error_id=f"err-{example_id}-{int(resolved)}",
        kind=ErrorKind.SCHEMA,
        task_type=TaskType.FACT_EXTRACTION,
        example_id=example_id,
        code="schema.test",
        message="test error",
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        resolved=resolved,
    )


def test_strong_disagreement_has_disagreement_reason() -> None:
    examples = [_example("ex-1")]
    candidates = select_for_review(
        examples,
        baseline_scores={"ex-1": 0.9},
        student_scores={"ex-1": 0.2},
    )

    assert len(candidates) == 1
    assert candidates[0].reason == "disagreement"
    assert candidates[0].priority == pytest.approx(0.7)


def test_student_near_threshold_has_near_threshold_reason() -> None:
    examples = [_example("ex-1")]
    candidates = select_for_review(
        examples,
        baseline_scores={"ex-1": 0.55},
        student_scores={"ex-1": 0.52},
        threshold=0.5,
    )

    assert len(candidates) == 1
    assert candidates[0].reason == "near_threshold"
    assert candidates[0].priority == pytest.approx(0.8)


def test_unresolved_error_has_recent_error_reason(tmp_path: Path) -> None:
    registry = ErrorRegistry(tmp_path)
    registry.record(_error("ex-1", resolved=False))
    examples = [_example("ex-1")]

    candidates = select_for_review(
        examples,
        baseline_scores={"ex-1": 0.8},
        student_scores={"ex-1": 0.8},
        errors=registry,
    )

    assert len(candidates) == 1
    assert candidates[0].reason == "recent_error"
    assert candidates[0].priority == pytest.approx(0.9)


def test_multiple_reasons_pick_max_priority(tmp_path: Path) -> None:
    registry = ErrorRegistry(tmp_path)
    registry.record(_error("ex-1", resolved=False))
    examples = [_example("ex-1")]

    # disagreement gives 0.4, near_threshold не срабатывает, recent_error даёт 0.9
    candidates = select_for_review(
        examples,
        baseline_scores={"ex-1": 0.6},
        student_scores={"ex-1": 0.2},
        errors=registry,
    )

    assert len(candidates) == 1
    assert candidates[0].reason == "recent_error"
    assert candidates[0].priority == pytest.approx(0.9)


def test_example_without_scores_is_ignored() -> None:
    examples = [_example("ex-1"), _example("ex-2"), _example("ex-3")]
    candidates = select_for_review(
        examples,
        baseline_scores={"ex-1": 0.1, "ex-2": 0.9},
        student_scores={"ex-1": 0.9, "ex-3": 0.1},
    )

    assert [candidate.example_id for candidate in candidates] == ["ex-1"]


def test_sorting_is_deterministic_by_priority_then_id() -> None:
    examples = [_example("ex-b"), _example("ex-a"), _example("ex-c")]
    candidates = select_for_review(
        examples,
        baseline_scores={"ex-a": 0.0, "ex-b": 0.0, "ex-c": 0.0},
        student_scores={"ex-a": 0.7, "ex-b": 0.7, "ex-c": 0.4},
    )

    assert [candidate.example_id for candidate in candidates] == ["ex-a", "ex-b", "ex-c"]
    assert [candidate.priority for candidate in candidates] == pytest.approx([0.7, 0.7, 0.4])


def test_limit_is_respected() -> None:
    examples = [_example("ex-1"), _example("ex-2"), _example("ex-3")]
    candidates = select_for_review(
        examples,
        baseline_scores={"ex-1": 0.0, "ex-2": 0.0, "ex-3": 0.0},
        student_scores={"ex-1": 0.9, "ex-2": 0.8, "ex-3": 0.7},
        limit=2,
    )

    assert [candidate.example_id for candidate in candidates] == ["ex-1", "ex-2"]


def test_limit_zero_returns_empty() -> None:
    examples = [_example("ex-1")]
    candidates = select_for_review(
        examples,
        baseline_scores={"ex-1": 0.0},
        student_scores={"ex-1": 1.0},
        limit=0,
    )

    assert candidates == []


def test_review_batch_splits_by_size() -> None:
    candidates = [
        ReviewCandidate(
            example_id=f"ex-{i}",
            task_type=TaskType.FACT_EXTRACTION,
            reason="disagreement",
            priority=1.0 - i * 0.1,
        )
        for i in range(5)
    ]

    batches = review_batch(candidates, size=2)

    assert [[item.example_id for item in batch] for batch in batches] == [
        ["ex-0", "ex-1"],
        ["ex-2", "ex-3"],
        ["ex-4"],
    ]


def test_review_batch_size_non_positive_raises() -> None:
    with pytest.raises(ValueError, match="size"):
        review_batch([], size=0)
    with pytest.raises(ValueError, match="size"):
        review_batch([], size=-1)
