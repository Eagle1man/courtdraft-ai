"""Пороги склейки/разделения упоминаний фактов.

Решение принимается не по фиксированному 0.5, а по ожидаемой стоимости
ошибки. Веса задаёт владелец юридического риска (EIR-COST-1.0): ложная
склейка дороже проверки, потому что её нельзя заметить по тексту — оба
упоминания остаются, а вывод меняется.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from app.fav.approval import CostPolicy


class Action(StrEnum):
    """Действие по паре упоминаний."""

    MERGE = "merge"
    SEPARATE = "separate"
    REVIEW = "review"


class ActionCost(BaseModel):
    """Ожидаемая стоимость одного действия при заданной вероятности."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    action: Action
    expected_cost: float = Field(ge=0.0)


class ThresholdDecision(BaseModel):
    """Решение порогового правила с рассчитанными стоимостями."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    action: Action
    probability: float = Field(ge=0.0, le=1.0)
    costs: list[ActionCost]
    reason: str


def _validate_inputs(
    probability: float,
    *,
    over_merge_cost: float,
    under_merge_cost: float,
    review_cost: float,
) -> None:
    if not 0.0 <= probability <= 1.0:
        msg = f"probability должна быть в [0, 1], получено: {probability!r}"
        raise ValueError(msg)
    for name, value in (
        ("over_merge_cost", over_merge_cost),
        ("under_merge_cost", under_merge_cost),
        ("review_cost", review_cost),
    ):
        if value < 0.0:
            msg = f"{name} не может быть отрицательной: {value!r}"
            raise ValueError(msg)


def expected_costs(
    probability: float,
    *,
    over_merge_cost: float,
    under_merge_cost: float,
    review_cost: float,
) -> list[ActionCost]:
    """Посчитать ожидаемую стоимость каждого действия.

    ``probability`` — вероятность того, что два упоминания описывают одно и
    то же событие. Стоимость проверки не зависит от вероятности: проверка
    нужна, когда неопределённость дороже самой проверки.
    """
    _validate_inputs(
        probability,
        over_merge_cost=over_merge_cost,
        under_merge_cost=under_merge_cost,
        review_cost=review_cost,
    )
    merge_cost = (1.0 - probability) * over_merge_cost
    separate_cost = probability * under_merge_cost
    return [
        ActionCost(action=Action.MERGE, expected_cost=merge_cost),
        ActionCost(action=Action.SEPARATE, expected_cost=separate_cost),
        ActionCost(action=Action.REVIEW, expected_cost=review_cost),
    ]


def threshold_for(
    *,
    over_merge_cost: float,
    under_merge_cost: float,
    review_cost: float,
) -> tuple[float, float]:
    """Вычислить пороги разделения и склейки.

    Ниже ``p_low`` разделение дешевле и склейки, и проверки. Выше ``p_high``
    склейка дешевле и разделения, и проверки. Если пороги расходятся, зона
    проверки перекрывает всё — возвращаем (0.5, 0.5).
    """
    for name, value in (
        ("over_merge_cost", over_merge_cost),
        ("under_merge_cost", under_merge_cost),
        ("review_cost", review_cost),
    ):
        if value < 0.0:
            msg = f"{name} не может быть отрицательной: {value!r}"
            raise ValueError(msg)

    if under_merge_cost <= 0.0:
        p_low = 1.0
    else:
        p_low = review_cost / under_merge_cost
        if p_low >= 1.0:
            p_low = 1.0

    if over_merge_cost <= 0.0:
        p_high = 0.0
    else:
        p_high = 1.0 - review_cost / over_merge_cost
        if p_high <= 0.0:
            p_high = 0.0

    # Дорогая проверка может прижать один порог к краю; в этом случае
    # экстремум несёт смысл ("проверка дороже этого действия"). Полный
    # разворот без такого прижатия означает, что зона проверки перекрывает всё.
    if p_low > p_high and not (p_high == 0.0 or p_low == 1.0):
        return (0.5, 0.5)
    return (p_low, p_high)


def choose(
    probability: float,
    *,
    over_merge_cost: float,
    under_merge_cost: float,
    review_cost: float,
) -> ThresholdDecision:
    """Выбрать действие с минимальной ожидаемой стоимостью.

    При равенстве стоимостей приоритет у REVIEW: проверка безопаснее
    автоматического решения.
    """
    costs = expected_costs(
        probability,
        over_merge_cost=over_merge_cost,
        under_merge_cost=under_merge_cost,
        review_cost=review_cost,
    )

    review = next(cost for cost in costs if cost.action is Action.REVIEW)
    best = review
    for cost in costs:
        if cost.action is Action.REVIEW:
            continue
        if cost.expected_cost < best.expected_cost:
            best = cost

    if best.action is Action.SEPARATE:
        reason = "p ниже порога разделения"
    elif best.action is Action.MERGE:
        reason = "p выше порога склейки"
    else:
        reason = "неопределённость дороже проверки"

    return ThresholdDecision(
        action=best.action,
        probability=probability,
        costs=costs,
        reason=reason,
    )


def costs_from_policy(policy: CostPolicy) -> tuple[float, float, float]:
    """Извлечь базовые веса из утверждённой политики стоимости."""
    return (
        float(policy.over_merge_default),
        float(policy.under_merge_default),
        float(policy.review_cost),
    )
