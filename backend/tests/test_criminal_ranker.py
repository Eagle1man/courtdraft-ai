"""Детерминированное ранжирование выдержек для уголовного контура."""

from __future__ import annotations

from app.criminal.excerpts import Excerpt
from app.criminal.ranker import (
    rank_excerpts,
    score_text,
    select_with_budget,
    signals,
)


def _excerpt(number: int, text: str, document_id: str = "doc-1") -> Excerpt:
    return Excerpt(number=number, document_id=document_id, text=text)


def test_signals_finds_amount() -> None:
    result = signals("Ответчик получил 150 000 руб. по договору.")
    assert result.amounts >= 1


def test_signals_finds_date() -> None:
    result = signals("Событие произошло 01.02.2020 в помещении.")
    assert result.dates >= 1


def test_signals_finds_negation() -> None:
    result = signals("Подрядчик не поставил товар в срок.")
    assert result.negations >= 1


def test_signals_finds_procedural() -> None:
    result = signals("Суд установил следующие обстоятельства.")
    assert result.procedural >= 1


def test_signals_finds_norm() -> None:
    result = signals("Ответственность предусмотрена ст. 330 ГК РФ.")
    assert result.norms >= 1


def test_score_text_monotonic_amount_date_vs_empty() -> None:
    rich = "01.02.2020 ответчик получил 150 000 руб."
    assert score_text(rich) > score_text("")


def test_rank_excerpts_sorts_by_score_desc() -> None:
    low = _excerpt(1, "Обычный текст без специальных маркеров.")
    high = _excerpt(2, "01.02.2020 суд установил выплату 150 000 руб. по ст. 330 ГК РФ.")
    ranked = rank_excerpts([low, high])
    assert [item.number for item in ranked] == [2, 1]


def test_rank_excerpts_equal_score_orders_by_number() -> None:
    first = _excerpt(5, "Суд установил факт.")
    second = _excerpt(2, "Суд установил факт.")
    ranked = rank_excerpts([first, second])
    assert [item.number for item in ranked] == [2, 5]


def test_rank_excerpts_does_not_mutate_input() -> None:
    source = [
        _excerpt(1, "Короткий текст."),
        _excerpt(2, "01.02.2020 суд установил выплату 150 000 руб."),
    ]
    snapshot = list(source)
    _ = rank_excerpts(source)
    assert source == snapshot


def test_select_with_budget_respects_max_items() -> None:
    excerpts = [
        _excerpt(1, "01.02.2020 суд установил сумму 150 000 руб."),
        _excerpt(2, "02.02.2020 суд решил взыскать 200 000 руб."),
        _excerpt(3, "03.02.2020 суд определил выплату 300 000 руб."),
    ]
    selected = select_with_budget(excerpts, max_items=2, max_chars=10_000)
    assert len(selected) == 2


def test_select_with_budget_respects_max_chars() -> None:
    excerpts = [
        _excerpt(1, "A" * 50),
        _excerpt(2, "B" * 50),
        _excerpt(3, "C" * 50),
    ]
    selected = select_with_budget(excerpts, max_items=10, max_chars=120)
    total = sum(len(item.text) for item in selected)
    assert total <= 120
    assert len(selected) == 2


def test_select_with_budget_skips_too_long_excerpt() -> None:
    long_text = "Суд установил " + ("очень длинный фрагмент " * 20)
    short = _excerpt(1, "Суд установил факт.")
    long = _excerpt(2, long_text)
    selected = select_with_budget([long, short], max_items=5, max_chars=80)
    assert [item.number for item in selected] == [1]


def test_select_with_budget_deterministic() -> None:
    excerpts = [
        _excerpt(3, "Суд установил факт 01.03.2020."),
        _excerpt(1, "Ответчик получил 150 000 руб."),
        _excerpt(2, "Подрядчик не поставил товар по ст. 330 ГК РФ."),
    ]
    first = select_with_budget(excerpts, max_items=3, max_chars=10_000)
    second = select_with_budget(excerpts, max_items=3, max_chars=10_000)
    assert [item.number for item in first] == [item.number for item in second]
    assert first == second
