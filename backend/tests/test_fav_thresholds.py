"""Пороги выбирают действие по ожидаемой стоимости, а не по 0.5.

Покрывает главное: ложная склейка, разделение и проверка сравниваются по
цене ошибки, а не по фиксированной эвристике.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.fav.approval import CostPolicy
from app.fav.thresholds import (
    Action,
    ActionCost,
    ThresholdDecision,
    choose,
    costs_from_policy,
    expected_costs,
    threshold_for,
)


def _policy(**overrides: float) -> CostPolicy:
    data = {
        "over_merge_default": 10.0,
        "over_merge_payment": 20.0,
        "over_merge_contract": 20.0,
        "over_merge_obligation": 20.0,
        "over_merge_court": 20.0,
        "over_merge_delivery": 15.0,
        "over_merge_damage": 20.0,
        "under_merge_default": 1.0,
        "under_merge_critical": 2.0,
        "review_cost": 2.0,
    }
    data.update(overrides)
    return CostPolicy.model_validate(data)


def test_high_probability_merges() -> None:
    decision = choose(0.99, over_merge_cost=10.0, under_merge_cost=1.0, review_cost=2.0)
    assert decision.action is Action.MERGE


def test_low_probability_separates() -> None:
    decision = choose(0.01, over_merge_cost=10.0, under_merge_cost=1.0, review_cost=2.0)
    assert decision.action is Action.SEPARATE


def test_mid_probability_goes_to_review() -> None:
    # При p=0.5: merge=5, separate=5, review=2 — неопределённость дороже проверки.
    decision = choose(0.5, over_merge_cost=10.0, under_merge_cost=10.0, review_cost=2.0)
    assert decision.action is Action.REVIEW
    assert decision.reason == "неопределённость дороже проверки"


def test_threshold_for_returns_ordered_thresholds() -> None:
    p_low, p_high = threshold_for(
        over_merge_cost=10.0, under_merge_cost=10.0, review_cost=2.0
    )
    assert p_low < p_high
    assert p_low == pytest.approx(0.2)
    assert p_high == pytest.approx(0.8)


def test_threshold_for_review_more_expensive_than_over_merge() -> None:
    p_low, p_high = threshold_for(
        over_merge_cost=1.0, under_merge_cost=10.0, review_cost=2.0
    )
    assert p_high == 0.0


def test_threshold_for_review_more_expensive_than_under_merge() -> None:
    p_low, p_high = threshold_for(
        over_merge_cost=10.0, under_merge_cost=1.0, review_cost=2.0
    )
    assert p_low == 1.0


def test_equal_costs_prefer_review() -> None:
    # p=0.5, over=4, under=4, review=2: merge=2, separate=2, review=2.
    decision = choose(0.5, over_merge_cost=4.0, under_merge_cost=4.0, review_cost=2.0)
    assert decision.action is Action.REVIEW


def test_probability_out_of_range_raises() -> None:
    with pytest.raises(ValueError, match="probability"):
        choose(1.5, over_merge_cost=10.0, under_merge_cost=1.0, review_cost=2.0)
    with pytest.raises(ValueError, match="probability"):
        expected_costs(-0.1, over_merge_cost=10.0, under_merge_cost=1.0, review_cost=2.0)


def test_negative_cost_raises() -> None:
    with pytest.raises(ValueError, match="over_merge_cost"):
        choose(0.5, over_merge_cost=-1.0, under_merge_cost=1.0, review_cost=2.0)
    with pytest.raises(ValueError, match="review_cost"):
        threshold_for(over_merge_cost=10.0, under_merge_cost=1.0, review_cost=-0.1)


def test_costs_from_policy_extracts_three_weights() -> None:
    policy = _policy(over_merge_default=7.0, under_merge_default=3.0, review_cost=1.5)
    assert costs_from_policy(policy) == (7.0, 3.0, 1.5)


def test_costs_order_is_merge_separate_review() -> None:
    costs = expected_costs(
        0.3, over_merge_cost=10.0, under_merge_cost=5.0, review_cost=2.0
    )
    assert [cost.action for cost in costs] == [
        Action.MERGE,
        Action.SEPARATE,
        Action.REVIEW,
    ]
    assert all(isinstance(cost, ActionCost) for cost in costs)


def test_decision_contains_probability_and_costs() -> None:
    decision = choose(0.99, over_merge_cost=10.0, under_merge_cost=1.0, review_cost=2.0)
    assert isinstance(decision, ThresholdDecision)
    assert decision.probability == pytest.approx(0.99)
    assert len(decision.costs) == 3


def test_models_are_frozen() -> None:
    decision = choose(0.99, over_merge_cost=10.0, under_merge_cost=1.0, review_cost=2.0)
    with pytest.raises(ValidationError):
        decision.action = Action.REVIEW  # type: ignore[misc]
