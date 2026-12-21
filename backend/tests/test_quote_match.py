"""Нормализация цитат: разрешена типографика, запрещена подмена содержания."""
from __future__ import annotations

from app.criminal.quote_match import (
    EDIT_DASH,
    EDIT_ELLIPSIS,
    EDIT_QUOTES,
    EDIT_SPACE,
    EDIT_WHITESPACE,
    EDIT_YO,
    match_quote,
    normalize,
)


def test_normalize_yo_quotes_dash_ellipsis_and_spaces() -> None:
    text = "«Ёлка» — это…\u00a0дерево"
    normalized, classes = normalize(text)
    assert normalized == '"Елка" - это... дерево'
    assert set(classes) == {
        EDIT_YO, EDIT_QUOTES, EDIT_DASH, EDIT_ELLIPSIS, EDIT_SPACE,
    }


def test_normalize_collapses_newlines_and_repeated_spaces() -> None:
    normalized, classes = normalize("Первая строка\n\nвторая   строка ")
    assert normalized == "Первая строка вторая строка"
    assert classes == (EDIT_WHITESPACE,)


def test_normalize_does_not_touch_letters_digits_or_case() -> None:
    text = "Ст. 75 УПК РФ, ABC 123"
    normalized, classes = normalize(text)
    assert normalized == text
    assert classes == ()


def test_exact_match_reports_exact_only() -> None:
    result = match_quote("Защитник не участвовал.", "Защитник не участвовал.")
    assert result.exact is True
    assert result.normalized is False
    assert result.matched is True
    assert result.classes == ()


def test_yo_and_e_match_after_normalization() -> None:
    result = match_quote("Осуждённый признал", "Осужденный признал вину.")
    assert result.matched is True
    assert result.normalized is True
    assert EDIT_YO in result.classes


def test_quotes_match_after_normalization() -> None:
    result = match_quote('Он сказал "не помню"', "Он сказал «не помню» на допросе.")
    assert result.matched is True
    assert EDIT_QUOTES in result.classes


def test_nbsp_and_thin_space_match() -> None:
    result = match_quote("150 000 рублей", "Сумма 150\u00a0000 рублей.")
    assert result.matched is True
    assert result.normalized is True
    assert EDIT_SPACE in result.classes


def test_newline_matches_after_normalization() -> None:
    result = match_quote("Первая строка вторая", "Первая строка\nвторая строка")
    assert result.matched is True
    assert result.normalized is True
    assert EDIT_WHITESPACE in result.classes


def test_digit_replacement_is_rejected() -> None:
    result = match_quote("ст. 75 УПК РФ", "В материалах указано ст. 76 УПК РФ.")
    assert result.matched is False


def test_letter_replacement_is_rejected() -> None:
    result = match_quote("Защитник участвовал.", "Защитник не участвовал.")
    assert result.matched is False


def test_case_change_is_rejected() -> None:
    result = match_quote("защитник не участвовал.", "Защитник не участвовал.")
    assert result.matched is False


def test_word_order_change_is_rejected() -> None:
    result = match_quote("не участвовал защитник", "Защитник не участвовал.")
    assert result.matched is False
