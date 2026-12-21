"""Калибровка score -> вероятность.

Пока наблюдений недостаточно, модель не имеет права выдавать число:
любая «вероятность» без калибровки — выдумка. Поэтому некалиброванная
модель возвращает явный отказ, а не псевдоточную оценку.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

BucketLabel = Literal["low", "medium", "high"]
BUCKET_LABELS: tuple[BucketLabel, ...] = ("low", "medium", "high")
_DEFAULT_EDGES: tuple[float, float] = (0.5, 0.8)
_Z_95 = 1.959963984540054


class UncalibratedError(RuntimeError):
    """Модель ещё не набрала достаточно наблюдений для честной вероятности."""


class CalibrationSample(BaseModel):
    """Одно наблюдение для калибровки: score модели и фактический исход."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    score: float = Field(ge=0.0, le=1.0)
    positive: bool


class BucketCalibration(BaseModel):
    """Калибровка одной корзины score-диапазона."""

    label: BucketLabel
    samples: int = Field(ge=0)
    positives: int = Field(ge=0)
    mean: float = Field(ge=0.0, le=1.0)
    low: float = Field(ge=0.0, le=1.0)
    high: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _validate_consistency(self) -> BucketCalibration:
        if self.positives > self.samples:
            raise ValueError(
                f"positives ({self.positives}) must be <= samples ({self.samples})"
            )
        if not (self.low <= self.mean <= self.high):
            raise ValueError(
                f"expected low <= mean <= high, got {self.low} <= {self.mean} <= {self.high}"
            )
        return self


def _validate_edges(edges: tuple[float, float]) -> None:
    left, right = edges
    for edge in edges:
        if not 0.0 <= edge <= 1.0:
            raise ValueError(f"edges must be within [0, 1], got {edges!r}")
    if left >= right:
        raise ValueError(f"edges must be strictly increasing, got {edges!r}")


def bucket_for(score: float, *, edges: tuple[float, float] = _DEFAULT_EDGES) -> BucketLabel:
    """Отнести score к корзине low/medium/high по порогам."""
    _validate_edges(edges)
    if not 0.0 <= score <= 1.0:
        raise ValueError(f"score must be within [0, 1], got {score!r}")
    low_edge, high_edge = edges
    if score < low_edge:
        return "low"
    if score < high_edge:
        return "medium"
    return "high"


def _posterior_interval(alpha: float, beta: float) -> tuple[float, float, float]:
    total = alpha + beta
    mean = alpha / total
    variance = (alpha * beta) / ((total * total) * (total + 1.0))
    std = math.sqrt(variance)
    low = max(0.0, mean - _Z_95 * std)
    high = min(1.0, mean + _Z_95 * std)
    # Зажатие может теоретически перевернуть границы из-за float-округления;
    # сохраняем инвариант low <= mean <= high.
    low = min(low, mean)
    high = max(high, mean)
    return mean, low, high


def calibrate(
    samples: Sequence[CalibrationSample],
    *,
    edges: tuple[float, float] = _DEFAULT_EDGES,
    prior_alpha: float = 1.0,
    prior_beta: float = 1.0,
) -> dict[str, BucketCalibration]:
    """Посчитать Beta-Binomial калибровку по корзинам.

    Пустые корзины тоже присутствуют: при n=0 они возвращают апостериорное
    среднее от априорного распределения, а не делают вид, что данных нет.
    """
    _validate_edges(edges)
    if prior_alpha <= 0.0 or prior_beta <= 0.0:
        raise ValueError("prior_alpha and prior_beta must be > 0")

    counts: dict[BucketLabel, int] = dict.fromkeys(BUCKET_LABELS, 0)
    positives: dict[BucketLabel, int] = dict.fromkeys(BUCKET_LABELS, 0)
    for sample in samples:
        label = bucket_for(sample.score, edges=edges)
        counts[label] += 1
        if sample.positive:
            positives[label] += 1

    buckets: dict[str, BucketCalibration] = {}
    for label in BUCKET_LABELS:
        n = counts[label]
        pos = positives[label]
        alpha = prior_alpha + pos
        beta = prior_beta + (n - pos)
        mean, low, high = _posterior_interval(alpha, beta)
        buckets[label] = BucketCalibration(
            label=label,
            samples=n,
            positives=pos,
            mean=mean,
            low=low,
            high=high,
        )
    return buckets


class CalibrationModel(BaseModel):
    """Готовая модель калибровки с порогом достаточности наблюдений."""

    buckets: dict[str, BucketCalibration]
    edges: tuple[float, float] = _DEFAULT_EDGES
    min_samples: int = 30

    def total_samples(self) -> int:
        return sum(bucket.samples for bucket in self.buckets.values())

    def is_calibrated(self) -> bool:
        return self.total_samples() >= self.min_samples

    def probability(self, score: float) -> float:
        """Вернуть среднее корзины; не проверяет достаточность данных."""
        label = bucket_for(score, edges=self.edges)
        bucket = self.buckets.get(label)
        if bucket is None:
            raise KeyError(f"bucket {label!r} missing from calibration model")
        return bucket.mean


def make_model(
    samples: Sequence[CalibrationSample],
    *,
    edges: tuple[float, float] = _DEFAULT_EDGES,
    min_samples: int = 30,
) -> CalibrationModel:
    """Построить модель калибровки из наблюдений."""
    if min_samples < 0:
        raise ValueError(f"min_samples must be >= 0, got {min_samples}")
    buckets = calibrate(samples, edges=edges)
    return CalibrationModel(buckets=buckets, edges=edges, min_samples=min_samples)


def assert_calibrated(model: CalibrationModel) -> None:
    """Запретить использование некалиброванной модели."""
    if model.is_calibrated():
        return
    total = model.total_samples()
    needed = model.min_samples
    raise UncalibratedError(
        f"calibration is not ready: have {total} samples, need at least {needed}"
    )
