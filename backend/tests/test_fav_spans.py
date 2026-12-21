"""Тесты для смещений и страниц FAV.

Проверяем граничные случаи: именно на границах страниц и текста чаще всего
ломается привязка цитаты к источнику.
"""

from __future__ import annotations

import pytest

from app.fav.schema import TextSpan
from app.fav.spans import (
    build_span,
    page_for_offset,
    page_offsets_from_pages,
    span_from_quote,
    verify_span,
)


def test_page_for_offset_inside_page() -> None:
    offsets = [(0, 5), (5, 10)]
    assert page_for_offset(offsets, 2) == 0
    assert page_for_offset(offsets, 7) == 1


def test_page_for_offset_includes_start() -> None:
    offsets = [(0, 5), (5, 10)]
    assert page_for_offset(offsets, 0) == 0
    assert page_for_offset(offsets, 5) == 1


def test_page_for_offset_end_moves_to_next_page() -> None:
    # end — не включается: смещение на границе относится к следующей странице.
    offsets = [(0, 4), (4, 8), (8, 12)]
    assert page_for_offset(offsets, 3) == 0
    assert page_for_offset(offsets, 4) == 1
    assert page_for_offset(offsets, 8) == 2


def test_page_for_offset_gap_or_empty_returns_none() -> None:
    assert page_for_offset([(0, 3), (5, 8)], 3) is None
    assert page_for_offset([(0, 3), (5, 8)], 4) is None
    assert page_for_offset([], 0) is None


def test_build_span_slices_exact_text() -> None:
    text = "абвгдежз"
    span = build_span(text, 2, 5)
    assert span.start == 2
    assert span.end == 5
    assert span.quote == text[2:5] == "вгд"


def test_build_span_fills_page_from_map() -> None:
    text = "первыйвторой"
    offsets = [(0, 6), (6, 12)]
    span = build_span(text, 7, 10, page_offsets=offsets)
    assert span.page == 1
    assert span.quote == text[7:10]

    first_page_span = build_span(text, 0, 3, page_offsets=offsets)
    assert first_page_span.page == 0


def test_build_span_out_of_bounds_raises_index_error() -> None:
    text = "короткий"
    with pytest.raises(IndexError):
        build_span(text, -1, 2)
    with pytest.raises(IndexError):
        build_span(text, 0, len(text) + 1)
    with pytest.raises(IndexError):
        build_span(text, 100, 101)


def test_verify_span_true_for_valid_false_for_tampered_quote() -> None:
    text = "договор поставки товара"
    span = TextSpan(start=0, end=7, quote=text[0:7])
    assert verify_span(text, span) is True

    tampered = TextSpan(start=0, end=7, quote="договрр")
    assert verify_span(text, tampered) is False

    shifted = TextSpan(start=1, end=8, quote=text[0:7])
    assert verify_span(text, shifted) is False


def test_span_from_quote_finds_second_occurrence() -> None:
    text = "акт акт акт"
    span = span_from_quote(text, "акт", occurrence=1)
    assert span.start == 4
    assert span.end == 7
    assert span.quote == "акт"
    assert span.page is None

    with pytest.raises(ValueError):
        span_from_quote(text, "акт", occurrence=3)
    with pytest.raises(ValueError):
        span_from_quote(text, "нет", occurrence=0)


def test_page_offsets_from_pages_cover_full_text_without_gaps_or_overlaps() -> None:
    pages = ["первая", "вторая", "третья"]
    offsets = page_offsets_from_pages(pages)
    joined = "".join(pages)

    assert len(offsets) == len(pages)
    assert offsets == [(0, 6), (6, 12), (12, 18)]
    assert sum(end - start for start, end in offsets) == len(joined)

    # Карта покрывает каждый символ ровно один раз в порядке страниц.
    covered: list[int] = []
    for index, (start, end) in enumerate(offsets):
        assert start >= 0
        assert end >= start
        assert end <= len(joined)
        if index > 0:
            assert start == offsets[index - 1][1]
        covered.extend(range(start, end))
    assert covered == list(range(len(joined)))
