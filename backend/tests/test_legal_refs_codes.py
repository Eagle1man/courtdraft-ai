"""Привязка номера статьи к кодексу (regression для civil-e2e 2-115/2026)."""

from __future__ import annotations

from app.verification.engine import _laws_in
from app.verification.legal_refs import parse_refs


def test_explicit_gk_code() -> None:
    refs = parse_refs("взыскать по ст. 807 ГК РФ")
    assert [(r.article, r.code) for r in refs] == [("807", "ГК")]


def test_explicit_gpk_code() -> None:
    refs = parse_refs("подсудность по ст. 131 ГПК РФ")
    assert [(r.article, r.code) for r in refs] == [("131", "ГПК")]


def test_same_paragraph_different_codes() -> None:
    text = "согласно ст. 131 ГК РФ право собственности, а по ст. 131 ГПК РФ подсудность"
    refs = parse_refs(text)
    assert [(r.article, r.code) for r in refs] == [("131", "ГК"), ("131", "ГПК")]


def test_article_without_code_inherits_preceding_code_in_same_sentence() -> None:
    # Кодекс назван раньше в том же предложении, у второй статьи кода нет.
    text = "в соответствии со ст. 309 ГК РФ и ст. 310 обязательство исполняется надлежащим образом"
    refs = parse_refs(text)
    assert [r.code for r in refs] == ["ГК", "ГК"]
    assert [r.article for r in refs] == ["309", "310"]


def test_laws_in_uses_preceding_code_not_next_code() -> None:
    # Реальный дефект: кодекс до номера -> ГК, следующий кодекс -> ГПК.
    text = (
        "в соответствии с требованиями Гражданского кодекса Российской Федерации, "
        "в частности, статьи 807, 809, 810, а также Гражданского процессуального "
        "кодекса Российской Федерации, статьи 131, 132."
    )
    refs = sorted(_laws_in(text))
    assert refs == [
        ("131", "ГПК"),
        ("132", "ГПК"),
        ("807", "ГК"),
        ("809", "ГК"),
        ("810", "ГК"),
    ]
