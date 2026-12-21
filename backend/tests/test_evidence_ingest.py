"""Тесты чистой нарезки медиа на фрагменты (без ffprobe)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

# sys.path bootstrap: запуск pytest из каталога backend.
_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from scripts.evidence_ingest import plan_segments  # noqa: E402


def test_plan_segments_even_split_without_overlap() -> None:
    """Ровное деление без перекрытия даёт ожидаемые границы."""
    segments = plan_segments(duration_ms=60_000, segment_ms=20_000, overlap_ms=0)

    assert segments == [
        (0, 20_000),
        (20_000, 40_000),
        (40_000, 60_000),
    ]


def test_plan_segments_overlap_and_tail_clamped() -> None:
    """Перекрытие сохраняется, а последний фрагмент не выходит за длительность."""
    segments = plan_segments(duration_ms=50_000, segment_ms=20_000, overlap_ms=2_000)

    assert segments == [
        (0, 20_000),
        (18_000, 38_000),
        (36_000, 50_000),
    ]
    assert segments[-1][1] == 50_000
    # Каждый следующий сегмент начинается с учётом перекрытия.
    assert segments[1][0] == segments[0][1] - 2_000
    assert segments[2][0] == segments[1][1] - 2_000


def test_plan_segments_shorter_than_segment_returns_single_fragment() -> None:
    """Если медиа короче сегмента, возвращается один фрагмент на всю длительность."""
    segments = plan_segments(duration_ms=5_500, segment_ms=20_000, overlap_ms=2_000)

    assert segments == [(0, 5_500)]


def test_plan_segments_invalid_params_raise_value_error() -> None:
    """Некорректные параметры планирования отклоняются явно."""
    with pytest.raises(ValueError):
        plan_segments(duration_ms=0, segment_ms=20_000, overlap_ms=2_000)
    with pytest.raises(ValueError):
        plan_segments(duration_ms=10_000, segment_ms=0, overlap_ms=0)
    with pytest.raises(ValueError):
        plan_segments(duration_ms=10_000, segment_ms=20_000, overlap_ms=-1)
    with pytest.raises(ValueError):
        plan_segments(duration_ms=10_000, segment_ms=20_000, overlap_ms=20_000)
    with pytest.raises(ValueError):
        plan_segments(duration_ms=10_000, segment_ms=20_000, overlap_ms=25_000)
