"""Детерминированная линковка упоминаний в события (EIR).

Правило: до утверждения политики связь может быть установлена только по
точным признакам — тип события, сумма, дата, участники. Вероятностная
гипотеза допустима лишь при утверждённой политике и никогда не влияет на
вывод, пока человек её не подтвердит.

Допуск по дате (tolerance_days) используется ТОЛЬКО чтобы отправить пару
на проверку. Он не является основанием склеить два события: «поставка
1-го» и «поставка 3-го» могут быть разными поставками.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.fav.approval import POLICY_ID, PolicyApproval, assert_probabilistic_allowed
from app.fav.eir_profiles import AmountPolicy, EirProfile
from app.fav.ids import link_id
from app.fav.schema import (
    DateKind,
    DecisionMethod,
    EventLink,
    EventLinkDecision,
    FactDate,
    FactMention,
    LinkStatus,
    UniqueEvent,
)
from app.fav.thresholds import ThresholdDecision, choose, costs_from_policy


class LinkOutcome(BaseModel):
    """Результат детерминированной проверки пары до записи связи."""

    model_config = ConfigDict(frozen=True)

    status: LinkStatus
    reason: str


def _amount_matches(left: float, right: float, policy: AmountPolicy) -> bool:
    if policy == "NONE":
        return True
    if policy == "ROUNDED":
        return round(left) == round(right)
    return abs(left - right) < 0.01


def _event_date(items: list[FactDate]) -> FactDate | None:
    for item in items:
        if item.kind is DateKind.EVENT_DATE and item.value is not None:
            return item
    return None


def classify_link(
    mention: FactMention, event: UniqueEvent, profile: EirProfile
) -> LinkOutcome:
    """Определить статус связи по точным признакам."""
    if mention.fact_type != event.event_type:
        return LinkOutcome(
            status=LinkStatus.LINK_SEPARATE,
            reason=f"разные типы: {mention.fact_type} != {event.event_type}",
        )

    required = set(profile.required_fields)
    if "amount" in required and (mention.amount is None or event.amount is None):
        return LinkOutcome(
            status=LinkStatus.LINK_UNRESOLVED, reason="не хватает суммы для профиля"
        )
    if "date" in required and (
        _event_date(mention.dates) is None or _event_date(event.dates) is None
    ):
        return LinkOutcome(
            status=LinkStatus.LINK_UNRESOLVED, reason="не хватает даты события"
        )
    if "participants" in required and not (mention.participants and event.participants):
        return LinkOutcome(
            status=LinkStatus.LINK_UNRESOLVED, reason="не хватает участников"
        )

    left_amount = mention.amount
    right_amount = event.amount
    if (
        left_amount is not None
        and right_amount is not None
        and not _amount_matches(left_amount, right_amount, profile.amount_policy)
    ):
        return LinkOutcome(
            status=LinkStatus.LINK_SEPARATE,
            reason=f"суммы не совпадают: {left_amount} != {right_amount}",
        )

    left_date = _event_date(mention.dates)
    right_date = _event_date(event.dates)
    if left_date is not None and right_date is not None:
        assert left_date.value is not None and right_date.value is not None
        delta = abs((left_date.value - right_date.value).days)
        if delta != 0:
            if profile.date_policy == "TOLERANCE_DAYS" and delta <= profile.tolerance_days:
                return LinkOutcome(
                    status=LinkStatus.LINK_REQUIRES_REVIEW,
                    reason=f"даты расходятся на {delta} дн. — нужна проверка",
                )
            return LinkOutcome(
                status=LinkStatus.LINK_SEPARATE,
                reason=f"даты расходятся на {delta} дн.",
            )

    if "participants" in required:
        left_people = {person.strip().lower() for person in mention.participants}
        right_people = {person.strip().lower() for person in event.participants}
        if not left_people & right_people:
            return LinkOutcome(
                status=LinkStatus.LINK_SEPARATE, reason="разные участники"
            )

    return LinkOutcome(
        status=LinkStatus.LINK_CONFIRMED, reason="детерминированное совпадение"
    )


def link_mentions(
    mention: FactMention,
    event: UniqueEvent,
    *,
    profile: EirProfile,
    now: datetime,
    decided_by: str = "deterministic-linking",
) -> EventLink:
    """Создать связь по результату детерминированной проверки."""
    outcome = classify_link(mention, event, profile)
    return EventLink(
        link_id=link_id(event.event_id, mention.mention_id),
        case_id=mention.case_id,
        case_family_id=mention.case_family_id,
        event_id=event.event_id,
        mention_id=mention.mention_id,
        status=outcome.status,
        method=DecisionMethod.DETERMINISTIC,
        policy_version=POLICY_ID,
        rationale=outcome.reason,
        decided_by=decided_by,
        decided_at=now,
        created_at=now,
    )


def propose_link(
    mention: FactMention,
    event: UniqueEvent,
    *,
    score: float,
    now: datetime,
    approval: PolicyApproval | None,
) -> EventLink:
    """Вероятностная гипотеза. Без утверждённой политики — отказ."""
    assert_probabilistic_allowed(approval)
    if not 0.0 <= score <= 1.0:
        msg = f"score должен быть в [0, 1], получено {score}"
        raise ValueError(msg)
    return EventLink(
        link_id=link_id(event.event_id, mention.mention_id),
        case_id=mention.case_id,
        case_family_id=mention.case_family_id,
        event_id=event.event_id,
        mention_id=mention.mention_id,
        status=LinkStatus.LINK_PROPOSED,
        method=DecisionMethod.PROBABILISTIC,
        score=score,
        policy_version=POLICY_ID,
        rationale="вероятностная гипотеза, требуется проверка",
        created_at=now,
    )


def decide_link(
    link: EventLink,
    *,
    to_status: LinkStatus,
    actor: str,
    role: str,
    reason: str,
    now: datetime,
    method: DecisionMethod = DecisionMethod.HUMAN,
    approval: PolicyApproval | None = None,
) -> EventLinkDecision:
    """Записать решение по связи. Переход проверяется контрактом."""
    approval_ref = None
    if method is DecisionMethod.PROBABILISTIC:
        assert_probabilistic_allowed(approval)
        approval_ref = POLICY_ID
    return EventLinkDecision(
        decision_id=f"{link.link_id}:{to_status}:{now.isoformat()}",
        link_id=link.link_id,
        from_status=link.status,
        to_status=to_status,
        method=method,
        actor=actor,
        role=role,
        reason=reason,
        approval_ref=approval_ref,
        decided_at=now,
    )


def suggest_decision(
    probability: float, *, approval: PolicyApproval
) -> ThresholdDecision:
    """Что делать при такой вероятности «одно событие», по утверждённым весам.

    Функция не принимает решение сама и не создаёт связь: она показывает,
    какое действие дешевле при текущей цене ошибок. Запись решения — через
    ``decide_link``, подтверждение — человеком.

    Важное следствие весов EIR-COST-1.0: при ``under_merge_default=1`` и
    ``review_cost=2`` проверка дороже ошибки разделения, поэтому REVIEW
    никогда не выбирается. Это не дефект расчёта, а свойство утверждённых
    весов; для критичных событий нужен ``under_merge_critical``.
    """
    over, under, review = costs_from_policy(approval.cost_policy)
    return choose(
        probability,
        over_merge_cost=over,
        under_merge_cost=under,
        review_cost=review,
    )
