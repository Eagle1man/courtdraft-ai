"""Тесты метрик FAV: покрытие по этапам и стоимость ошибок кластеризации."""

from __future__ import annotations

import pytest

from app.fav.metrics import (
    StageRecall,
    cluster_loss,
    merge_quality,
    stage_recall,
    vfs,
)


def test_perfect_partition_has_zero_vfs_and_mfr() -> None:
    predicted = {"e1": ["a", "b"], "e2": ["c"]}
    gold = {"g1": ["a", "b"], "g2": ["c"]}

    quality = merge_quality(predicted, gold)

    assert quality.vfs == pytest.approx(0.0)
    assert quality.mfr == pytest.approx(0.0)
    assert quality.over_merge == 0
    assert quality.under_merge == 0


def test_full_split_where_gold_merged_is_under_merge() -> None:
    predicted = {"p1": ["a"], "p2": ["b"]}
    gold = {"g1": ["a", "b"]}

    quality = merge_quality(predicted, gold)

    assert quality.under_merge == 1
    assert quality.over_merge == 0


def test_false_merge_counts_as_over_merge_and_mfr_one() -> None:
    predicted = {"p1": ["a", "b"]}
    gold = {"g1": ["a"], "g2": ["b"]}

    quality = merge_quality(predicted, gold)

    assert quality.over_merge == 1
    assert quality.under_merge == 0
    assert quality.mfr == pytest.approx(1.0)


def test_mfr_is_zero_when_no_errors() -> None:
    predicted = {"p1": ["a", "b", "c"]}
    gold = {"g1": ["a", "b", "c"]}

    quality = merge_quality(predicted, gold)

    assert quality.mfr == pytest.approx(0.0)
    assert quality.over_merge == 0
    assert quality.under_merge == 0


def test_stage_recall_counts_three_ratios() -> None:
    recall = stage_recall(
        gold_ids=["f1", "f2", "f3", "f4"],
        candidate_ids=["f1", "f2", "f3", "x"],
        selected_ids=["f1", "f3"],
        final_ids=["f3"],
    )

    assert recall == StageRecall(
        candidate=0.75,
        selected=0.5,
        end_to_end=0.25,
        facts_total=4,
    )


def test_stage_recall_empty_gold_does_not_divide_by_zero() -> None:
    recall = stage_recall(
        gold_ids=[],
        candidate_ids=["f1"],
        selected_ids=["f1"],
        final_ids=["f1"],
    )

    assert recall == StageRecall(
        candidate=0.0,
        selected=0.0,
        end_to_end=0.0,
        facts_total=0,
    )


def test_cluster_loss_counts_review_cost_once() -> None:
    predicted = {"p1": ["a", "b"], "p2": ["c"]}
    gold = {"g1": ["a"], "g2": ["b", "c"]}

    # over_merge: (a,b) predicted together, gold apart -> 1
    # under_merge: (b,c) gold together, predicted apart -> 1
    loss = cluster_loss(
        predicted,
        gold,
        over_merge_cost=10.0,
        under_merge_cost=1.0,
        review_cost=2.0,
    )

    assert loss == pytest.approx(13.0)
    assert loss == pytest.approx(1 * 10.0 + 1 * 1.0 + 2.0)


def test_vfs_is_symmetric() -> None:
    predicted = {"p1": ["a", "b"], "p2": ["c", "d"]}
    gold = {"g1": ["a", "c"], "g2": ["b", "d"]}

    assert vfs(predicted, gold) == pytest.approx(vfs(gold, predicted))


def test_vfs_is_normalized_to_one_on_disagreement() -> None:
    predicted = {"p1": ["a", "b"], "p2": ["c", "d"]}
    gold = {"g1": ["a", "c"], "g2": ["b", "d"]}

    value = vfs(predicted, gold)

    assert 0.0 <= value <= 1.0
    assert value > 0.0
