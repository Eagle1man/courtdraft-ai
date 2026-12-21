"""Тесты метрики summary: отсутствие эталона — не ноль, а «не измерено»."""

from __future__ import annotations

import pytest

from app.distillation.evaluation.summary import (
    SummaryAggregate,
    SummaryScore,
    aggregate_summary,
    normalize_tokens,
    score_summary,
)


def test_empty_gold_marks_not_measured() -> None:
    score = score_summary("Модель подготовила краткое резюме", "")

    assert score.gold_present is False
    assert score.f1 == 0.0
    assert score.predicted_present is True


def test_empty_predicted_with_gold_present() -> None:
    score = score_summary("", "Эталонное резюме дела")

    assert score.predicted_present is False
    assert score.gold_present is True
    assert score.f1 == 0.0
    assert score.precision == 0.0
    assert score.recall == 0.0


def test_full_match_gives_f1_one() -> None:
    text = "Истец просил взыскать задолженность по договору"
    score = score_summary(text, text)

    assert score.f1 == pytest.approx(1.0)
    assert score.precision == pytest.approx(1.0)
    assert score.recall == pytest.approx(1.0)
    assert score.gold_present is True
    assert score.predicted_present is True


def test_partial_match_gives_fractional_f1() -> None:
    score = score_summary(
        "Истец просил взыскать задолженность",
        "Истец просил взыскать неустойку по договору",
    )

    assert 0.0 < score.f1 < 1.0
    assert 0.0 < score.precision < 1.0
    assert 0.0 < score.recall < 1.0


def test_word_order_does_not_affect_score() -> None:
    gold = "истец взыскал задолженность договор"
    predicted = "договор задолженность взыскал истец"

    score_a = score_summary(predicted, gold)
    score_b = score_summary(gold, gold)

    assert score_a.f1 == pytest.approx(score_b.f1)
    assert score_a.f1 == pytest.approx(1.0)


def test_yo_and_case_do_not_affect_tokens() -> None:
    tokens_a = normalize_tokens("Суд вынес РЕШЕНИЕ по счёту")
    tokens_b = normalize_tokens("суд вынес решение по счету")

    assert tokens_a == tokens_b


def test_stop_words_are_ignored() -> None:
    tokens = normalize_tokens("и в во на по с со к о об от до из за для что это как при не или а но")

    assert tokens == set()


def test_aggregate_counts_only_gold_present_records() -> None:
    scores = [
        score_summary("краткое резюме дела", "краткое резюме дела"),
        score_summary("другое резюме", "совсем иной текст"),
        score_summary("предсказание есть", ""),
    ]

    agg = aggregate_summary(scores)

    assert agg.gold_present == 2
    assert agg.total == 3
    assert agg.coverage == pytest.approx(2 / 3)
    assert isinstance(agg, SummaryAggregate)
    assert agg.mean_f1 is not None
    assert 0.0 <= agg.mean_f1 <= 1.0


def test_aggregate_all_missing_gold_returns_none_mean() -> None:
    scores = [
        SummaryScore(
            f1=0.0,
            precision=0.0,
            recall=0.0,
            gold_present=False,
            predicted_present=True,
        ),
        score_summary("", ""),
    ]

    agg = aggregate_summary(scores)

    assert agg.mean_f1 is None
    assert agg.gold_present == 0
    assert agg.total == 2
    assert agg.coverage == 0.0


def test_non_string_inputs_do_not_raise() -> None:
    cases = [
        (None, "эталонный текст"),
        (123, "эталонный текст"),
        ("предсказание", None),
        ("предсказание", 456),
        (None, None),
        ({"text": "value"}, ["list"]),
    ]

    for predicted, gold in cases:
        score = score_summary(predicted, gold)
        assert isinstance(score, SummaryScore)
        assert 0.0 <= score.f1 <= 1.0
        assert 0.0 <= score.precision <= 1.0
        assert 0.0 <= score.recall <= 1.0
