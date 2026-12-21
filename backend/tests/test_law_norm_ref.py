"""Тесты разбора и сравнения ссылок на нормы права."""

from __future__ import annotations

from app.law.norm_ref import covered_norms, covers, parse_norm_ref


def test_parse_article_and_code() -> None:
    ref = parse_norm_ref("ст. 330 ГК РФ")
    assert ref.article == "330"
    assert ref.code == "ГК"


def test_parse_part_and_article() -> None:
    ref = parse_norm_ref("ч. 2 ст. 330 ГК РФ")
    assert ref.part == "2"
    assert ref.article == "330"


def test_parse_paragraph_and_part() -> None:
    ref = parse_norm_ref("п. 1 ч. 2 ст. 330 ГК")
    assert ref.paragraph == "1"
    assert ref.part == "2"


def test_parse_edition_date() -> None:
    ref = parse_norm_ref("ст. 330 ГК РФ, ред. от 01.01.2024")
    assert ref.edition_date


def test_text_without_article_not_checkable() -> None:
    ref = parse_norm_ref("ГК РФ")
    assert not ref.is_checkable()


def test_covers_same_article_and_code() -> None:
    ref = parse_norm_ref("ст. 330 ГК РФ")
    assert covers(ref, "Суд применил ст. 330 ГК РФ при оценке неустойки.")


def test_covers_different_code_fails() -> None:
    ref = parse_norm_ref("ст. 330 ГК РФ")
    assert not covers(ref, "Ответственность предусмотрена ст. 330 УК РФ.")


def test_covers_missing_part_in_quote_fails() -> None:
    ref = parse_norm_ref("ч. 2 ст. 330 ГК РФ")
    assert not covers(ref, "Суд сослался на ст. 330 ГК РФ.")


def test_covers_empty_part_not_required() -> None:
    ref = parse_norm_ref("ст. 330 ГК РФ")
    assert covers(ref, "Суд сослался на ч. 2 ст. 330 ГК РФ.")


def test_covered_norms_returns_only_covered() -> None:
    refs = [parse_norm_ref("ст. 330 ГК РФ"), parse_norm_ref("ст. 333 ГК РФ")]
    quote = "Суд применил ст. 330 ГК РФ."
    result = covered_norms(refs, quote)
    assert result == [refs[0]]


def test_uk_not_matched_inside_ukaz() -> None:
    ref = parse_norm_ref("ст. 1 УК РФ")
    assert not covers(ref, "В соответствии с УКАЗ Президента РФ ст. 1 изложена иначе.")
