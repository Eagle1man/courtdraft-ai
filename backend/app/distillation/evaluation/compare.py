"""Парное сравнение baseline и студента по задачам CDTP.

Сравнение даёт не только знак эффекта, но и его неопределённость: без
интервала «стало лучше» на одном замере может быть шумом выборки.
"""

from __future__ import annotations

import math
import random
import statistics
from collections.abc import Callable, Mapping, Sequence

from app.distillation.schema import CdtpModel, TaskType, TrainingExample


class TaskScore(CdtpModel):
    """Агрегированный результат одной задачи."""

    task_type: TaskType
    baseline: float
    student: float
    delta: float
    cases: int


class BootstrapInterval(CdtpModel):
    """Процентильный доверительный интервал для delta."""

    low: float
    high: float
    confidence: float


class Comparison(CdtpModel):
    """Сводка сравнения по всем задачам."""

    scores: list[TaskScore]
    intervals: dict[str, BootstrapInterval]
    seed: int

    def improved_tasks(self) -> list[TaskType]:
        """Задачи, где студент лучше и весь интервал delta выше нуля."""
        return [
            score.task_type
            for score in self.scores
            if score.delta > 0 and self.intervals[score.task_type.value].low > 0
        ]

    def regressed_tasks(self) -> list[TaskType]:
        """Задачи, где студент хуже и весь интервал delta ниже нуля."""
        return [
            score.task_type
            for score in self.scores
            if score.delta < 0 and self.intervals[score.task_type.value].high < 0
        ]


def score_examples(
    examples: Sequence[TrainingExample],
    *,
    predictor: Callable[[TrainingExample], dict[str, object]],
) -> list[float]:
    """Оценить предсказания по точному совпадению с эталонным output."""
    scores: list[float] = []
    for example in examples:
        predicted = predictor(example)
        scores.append(1.0 if predicted == example.output else 0.0)
    return scores


def _percentile(sorted_values: Sequence[float], fraction: float) -> float:
    """Линейная интерполяция процентиля по отсортированному списку."""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    position = fraction * (len(sorted_values) - 1)
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return float(sorted_values[lower])
    weight = position - lower
    return float(sorted_values[lower] * (1.0 - weight) + sorted_values[upper] * weight)


def bootstrap_delta(
    baseline: Sequence[float],
    student: Sequence[float],
    *,
    seed: int = 42,
    samples: int = 1000,
    confidence: float = 0.95,
) -> BootstrapInterval:
    """Парный бутстрэп delta = mean(student) - mean(baseline)."""
    if len(baseline) != len(student):
        msg = "baseline и student должны иметь одинаковую длину"
        raise ValueError(msg)
    if not baseline:
        return BootstrapInterval(low=0.0, high=0.0, confidence=confidence)

    rng = random.Random(seed)  # noqa: S311 - детерминированный бутстрэп, не криптография
    size = len(baseline)
    deltas: list[float] = []
    for _ in range(samples):
        indices = [rng.randrange(size) for _ in range(size)]
        baseline_mean = statistics.fmean(baseline[index] for index in indices)
        student_mean = statistics.fmean(student[index] for index in indices)
        deltas.append(student_mean - baseline_mean)

    deltas.sort()
    alpha = (1.0 - confidence) / 2.0
    low = _percentile(deltas, alpha)
    high = _percentile(deltas, 1.0 - alpha)
    return BootstrapInterval(low=low, high=high, confidence=confidence)


def compare(
    pairs: Mapping[TaskType, tuple[Sequence[float], Sequence[float]]],
    *,
    seed: int = 42,
) -> Comparison:
    """Сравнить baseline и student по задачам с бутстрэп-интервалами."""
    scores: list[TaskScore] = []
    intervals: dict[str, BootstrapInterval] = {}

    for task_type, (baseline_scores, student_scores) in pairs.items():
        baseline_mean = statistics.fmean(baseline_scores) if baseline_scores else 0.0
        student_mean = statistics.fmean(student_scores) if student_scores else 0.0
        delta = student_mean - baseline_mean
        cases = len(baseline_scores)
        scores.append(
            TaskScore(
                task_type=task_type,
                baseline=float(baseline_mean),
                student=float(student_mean),
                delta=float(delta),
                cases=cases,
            )
        )
        intervals[task_type.value] = bootstrap_delta(
            baseline_scores,
            student_scores,
            seed=seed,
        )

    return Comparison(scores=scores, intervals=intervals, seed=seed)
