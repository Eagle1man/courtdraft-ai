"""Тесты сравнения baseline и студента в CDTP evaluation."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.distillation.evaluation.compare import (
    BootstrapInterval,
    Comparison,
    bootstrap_delta,
    compare,
    score_examples,
)
from app.distillation.schema import SourceMode, TaskType, TrainingExample


def _example(example_id: str, *, output: dict[str, object] | None = None) -> TrainingExample:
    return TrainingExample(
        example_id=example_id,
        task_id="task-1",
        task_type=TaskType.FACT_EXTRACTION,
        source_mode=SourceMode.SYNTHETIC,
        input={"text": "исходный текст"},
        output=output if output is not None else {"value": example_id},
        teacher_provider="mock",
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


def test_score_examples_match_and_mismatch() -> None:
    examples = [
        _example("ex-1", output={"value": "ok"}),
        _example("ex-2", output={"value": "no"}),
    ]

    def predictor(example: TrainingExample) -> dict[str, object]:
        if example.example_id == "ex-1":
            return {"value": "ok"}
        return {"value": "other"}

    assert score_examples(examples, predictor=predictor) == [1.0, 0.0]


def test_score_examples_calls_predictor_exactly_n_times() -> None:
    examples = [_example(f"ex-{index}") for index in range(5)]
    calls: list[str] = []

    def predictor(example: TrainingExample) -> dict[str, object]:
        calls.append(example.example_id)
        return dict(example.output)

    scores = score_examples(examples, predictor=predictor)

    assert len(calls) == 5
    assert calls == [f"ex-{index}" for index in range(5)]
    assert scores == [1.0, 1.0, 1.0, 1.0, 1.0]


def test_bootstrap_delta_student_always_better_has_positive_low() -> None:
    baseline = [0.0, 0.0, 0.0, 0.0]
    student = [1.0, 1.0, 1.0, 1.0]

    interval = bootstrap_delta(baseline, student, seed=7, samples=500)

    assert interval.low > 0
    assert interval.high > 0


def test_bootstrap_delta_identical_scores_interval_near_zero() -> None:
    baseline = [1.0, 0.0, 1.0, 0.0]
    student = [1.0, 0.0, 1.0, 0.0]

    interval = bootstrap_delta(baseline, student, seed=11, samples=500)

    assert interval.low == 0.0
    assert interval.high == 0.0


def test_bootstrap_delta_different_length_raises_value_error() -> None:
    with pytest.raises(ValueError, match="одинаковую длину"):
        bootstrap_delta([1.0, 0.0], [1.0], seed=1)


def test_bootstrap_delta_is_deterministic_for_same_seed() -> None:
    baseline = [0.0, 1.0, 0.0, 1.0, 0.0]
    student = [1.0, 1.0, 0.0, 1.0, 1.0]

    first = bootstrap_delta(baseline, student, seed=123, samples=400)
    second = bootstrap_delta(baseline, student, seed=123, samples=400)

    assert first == second


def test_compare_fills_scores_for_all_task_types() -> None:
    pairs = {
        TaskType.FACT_EXTRACTION: ([0.0, 1.0], [1.0, 1.0]),
        TaskType.DATE_EXTRACTION: ([1.0, 1.0], [0.0, 1.0]),
    }

    result = compare(pairs, seed=42)

    assert isinstance(result, Comparison)
    assert len(result.scores) == 2
    assert {score.task_type for score in result.scores} == set(pairs)
    assert set(result.intervals) == {TaskType.FACT_EXTRACTION.value, TaskType.DATE_EXTRACTION.value}
    assert result.seed == 42


def test_improved_and_regressed_tasks_on_synthetic_data() -> None:
    pairs = {
        TaskType.FACT_EXTRACTION: ([0.0, 0.0, 0.0, 0.0], [1.0, 1.0, 1.0, 1.0]),
        TaskType.DATE_EXTRACTION: ([1.0, 1.0, 1.0, 1.0], [0.0, 0.0, 0.0, 0.0]),
    }

    result = compare(pairs, seed=5)

    assert result.improved_tasks() == [TaskType.FACT_EXTRACTION]
    assert result.regressed_tasks() == [TaskType.DATE_EXTRACTION]


def test_bootstrap_delta_preserves_confidence() -> None:
    interval = bootstrap_delta([0.0, 1.0], [1.0, 1.0], seed=9, samples=200, confidence=0.9)

    assert isinstance(interval, BootstrapInterval)
    assert interval.confidence == 0.9


def test_empty_lists_return_zero_interval_without_crash() -> None:
    interval = bootstrap_delta([], [], seed=1, samples=100, confidence=0.95)

    assert interval == BootstrapInterval(low=0.0, high=0.0, confidence=0.95)
