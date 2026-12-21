from __future__ import annotations

import dataclasses

import pytest

from app.verification.source_span_resolver import SpanResolution, resolve_span


def test_exact_match_returns_confirmed_offsets() -> None:
    source = "Истец просит взыскать долг. Ответчик возражает."
    quote = "взыскать долг"

    result = resolve_span(source, quote)

    assert result.found is True
    assert result.method == "exact"
    assert result.reason == "exact_match"
    assert result.confidence == 1.0
    assert result.page_number is None
    assert result.char_start is not None
    assert result.char_end is not None
    assert source[result.char_start : result.char_end] == quote
    assert result.candidates == (result.candidates[0],)


def test_normalized_match_whitespace_quotes_and_yo() -> None:
    source = "Суд установил: «ёжик   пошёл\nв лес»."
    quote = '"ежик пошёл в лес"'

    result = resolve_span(source, quote)

    assert result.found is True
    assert result.method == "normalized"
    assert result.reason == "normalized_match"
    assert result.confidence == pytest.approx(0.9)
    assert result.char_start is not None
    assert result.char_end is not None
    matched = source[result.char_start : result.char_end]
    assert matched.startswith("«")
    assert matched.endswith("»")
    assert "ёжик" in matched
    assert "лес" in matched
    # For normalized match the original quote is not rewritten; offsets point to source.
    assert matched != quote


def test_multiple_exact_matches_are_ambiguous() -> None:
    source = "долг подтверждён, долг взыскан"
    quote = "долг"

    result = resolve_span(source, quote)

    assert result.found is False
    assert result.method == "exact"
    assert result.reason == "ambiguous_exact_match"
    assert result.char_start is None
    assert result.char_end is None
    assert len(result.candidates) == 2
    assert [c.char_start for c in result.candidates] == [0, 18]


def test_multiple_normalized_matches_are_ambiguous() -> None:
    source = "Он сказал «привет». Потом он сказал „привет“."
    quote = '"привет"'

    result = resolve_span(source, quote)

    assert result.found is False
    assert result.method == "normalized"
    assert result.reason == "ambiguous_normalized_match"
    assert len(result.candidates) == 2


def test_mixed_exact_and_normalized_matches_are_ambiguous() -> None:
    source = 'Он сказал "привет". Потом он сказал «привет».'
    quote = '"привет"'

    result = resolve_span(source, quote)

    assert result.found is False
    assert result.reason == "ambiguous_normalized_match"
    assert result.char_start is None
    assert len(result.candidates) == 2
    methods = {candidate.method for candidate in result.candidates}
    assert methods == {"exact", "normalized"}


def test_not_found_returns_reason() -> None:
    source = "Суд заслушал стороны."
    quote = "неустойка"

    result = resolve_span(source, quote)

    assert result.found is False
    assert result.method is None
    assert result.reason == "not_found"
    assert result.candidates == ()
    assert result.char_start is None
    assert result.char_end is None


def test_empty_quote_is_rejected() -> None:
    result = resolve_span("любой текст", "")

    assert result.found is False
    assert result.reason == "empty_quote"
    assert result.char_start is None


def test_empty_source_is_rejected() -> None:
    result = resolve_span("", "цитата")

    assert result.found is False
    assert result.reason == "empty_source_text"


def test_search_from_skips_earlier_occurrence() -> None:
    source = "долг подтверждён, долг взыскан"
    quote = "долг"

    result = resolve_span(source, quote, search_from=5)

    assert result.found is True
    assert result.method == "exact"
    assert result.char_start == 18
    assert source[result.char_start : result.char_end] == quote


def test_search_from_out_of_range() -> None:
    result = resolve_span("текст", "текст", search_from=99)

    assert result.found is False
    assert result.reason == "search_from_out_of_range"


def test_unicode_and_yo_casefold() -> None:
    source = "Сумма составила 1\u00a0234,56 руб. Ёлка зелёная."
    quote = "1 234,56 руб. елка зеленая."

    result = resolve_span(source, quote)

    assert result.found is True
    assert result.method == "normalized"
    assert result.char_start is not None
    assert result.char_end is not None
    assert "Ёлка" in source[result.char_start : result.char_end]


def test_page_anchor_uses_page_text_and_reports_page_number() -> None:
    source = "Страница 1. Другая цитата. Страница 2. Нужная цитата здесь."
    page_text = "Страница 2. Нужная цитата здесь."
    quote = "Нужная цитата"

    result = resolve_span(source, quote, page_text=page_text, page_number=2)

    assert result.found is True
    assert result.method == "exact"
    assert result.page_number == 2
    assert result.char_start is not None
    assert result.char_end is not None
    assert page_text[result.char_start : result.char_end] == quote


def test_page_anchor_normalized_match() -> None:
    page_text = "Суд   указал:\n«Оплата не произведена»."
    quote = '"Оплата не произведена"'

    result = resolve_span("ignored full source", quote, page_text=page_text, page_number=7)

    assert result.found is True
    assert result.method == "normalized"
    assert result.page_number == 7
    assert result.char_start is not None
    assert result.char_end is not None
    assert "Оплата" in page_text[result.char_start : result.char_end]


def test_boundary_first_and_last_char() -> None:
    source = "ABC"
    first = resolve_span(source, "A")
    assert first.char_start == 0
    assert first.char_end == 1
    last = resolve_span(source, "C")
    assert last.char_start == 2
    assert last.char_end == 3
    assert last.char_start is not None
    assert last.char_end is not None
    assert source[last.char_start : last.char_end] == "C"


def test_negative_search_from_raises() -> None:
    with pytest.raises(ValueError, match="search_from"):
        resolve_span("text", "text", search_from=-1)


def test_type_validation() -> None:
    with pytest.raises(TypeError):
        resolve_span(None, "q")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        resolve_span("s", None)  # type: ignore[arg-type]


def test_resolution_is_immutable_dataclass() -> None:
    result = resolve_span("abc", "b")
    assert isinstance(result, SpanResolution)
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.found = False  # type: ignore[misc]
