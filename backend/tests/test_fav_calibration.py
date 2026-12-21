"""Тесты калибровки score -> вероятность."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.fav.calibration import (
    BucketCalibration,
    CalibrationSample,
    UncalibratedError,
    assert_calibrated,
    bucket_for,
    calibrate,
    make_model,
)


def test_bucket_for_boundaries() -> None:
    assert bucket_for(0.1) == "low"
    assert bucket_for(0.6) == "medium"
    assert bucket_for(0.9) == "high"


def test_bucket_for_invalid_edges_raises() -> None:
    with pytest.raises(ValueError):
        bucket_for(0.5, edges=(0.8, 0.5))
    with pytest.raises(ValueError):
        bucket_for(0.5, edges=(0.5, 0.5))
    with pytest.raises(ValueError):
        bucket_for(0.5, edges=(-0.1, 0.8))
    with pytest.raises(ValueError):
        bucket_for(0.5, edges=(0.2, 1.1))


def test_calibrate_counts_by_bucket() -> None:
    samples = [
        CalibrationSample(score=0.1, positive=True),
        CalibrationSample(score=0.2, positive=False),
        CalibrationSample(score=0.6, positive=True),
        CalibrationSample(score=0.9, positive=False),
        CalibrationSample(score=0.95, positive=True),
    ]
    buckets = calibrate(samples)

    assert buckets["low"].samples == 2
    assert buckets["low"].positives == 1
    assert buckets["medium"].samples == 1
    assert buckets["medium"].positives == 1
    assert buckets["high"].samples == 2
    assert buckets["high"].positives == 1


def test_mean_shifts_toward_one_for_all_positive() -> None:
    samples = [CalibrationSample(score=0.1, positive=True) for _ in range(20)]
    buckets = calibrate(samples)

    assert buckets["low"].mean > 0.9
    assert buckets["low"].positives == buckets["low"].samples == 20


def test_mean_shifts_toward_zero_for_all_negative() -> None:
    samples = [CalibrationSample(score=0.9, positive=False) for _ in range(20)]
    buckets = calibrate(samples)

    assert buckets["high"].mean < 0.1
    assert buckets["high"].positives == 0
    assert buckets["high"].samples == 20


def test_empty_bucket_present_with_zero_samples() -> None:
    samples = [CalibrationSample(score=0.1, positive=True)]
    buckets = calibrate(samples)

    assert set(buckets.keys()) == {"low", "medium", "high"}
    assert buckets["medium"].samples == 0
    assert buckets["medium"].positives == 0
    assert buckets["high"].samples == 0
    assert buckets["high"].positives == 0
    # При n=0 mean определяется приором Beta(1,1) = 0.5.
    assert buckets["medium"].mean == pytest.approx(0.5)


def test_interval_contains_mean_and_is_inside_unit() -> None:
    samples = [
        CalibrationSample(score=0.2, positive=True),
        CalibrationSample(score=0.3, positive=False),
        CalibrationSample(score=0.7, positive=True),
    ]
    buckets = calibrate(samples)

    for bucket in buckets.values():
        assert 0.0 <= bucket.low <= bucket.mean <= bucket.high <= 1.0


def test_is_calibrated_false_when_total_below_min_samples() -> None:
    samples = [CalibrationSample(score=0.2, positive=True) for _ in range(10)]
    model = make_model(samples, min_samples=30)

    assert model.total_samples() == 10
    assert model.is_calibrated() is False


def test_assert_calibrated_raises_with_numbers() -> None:
    samples = [CalibrationSample(score=0.2, positive=True) for _ in range(10)]
    model = make_model(samples, min_samples=30)

    with pytest.raises(UncalibratedError) as exc_info:
        assert_calibrated(model)

    message = str(exc_info.value)
    assert "10" in message
    assert "30" in message


def test_probability_returns_bucket_mean() -> None:
    samples = [
        CalibrationSample(score=0.1, positive=True),
        CalibrationSample(score=0.2, positive=True),
        CalibrationSample(score=0.6, positive=False),
        CalibrationSample(score=0.9, positive=False),
    ]
    model = make_model(samples, min_samples=0)

    assert model.probability(0.1) == model.buckets["low"].mean
    assert model.probability(0.6) == model.buckets["medium"].mean
    assert model.probability(0.95) == model.buckets["high"].mean


def test_bucket_calibration_rejects_positives_over_samples() -> None:
    with pytest.raises(ValidationError):
        BucketCalibration(
            label="low",
            samples=3,
            positives=4,
            mean=0.5,
            low=0.2,
            high=0.8,
        )
