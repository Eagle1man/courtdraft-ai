"""Детерминированная линковка: без утверждённой политики — только точные признаки.

Тесты фиксируют два запрета: допуск по дате не склеивает события, а
вероятностная гипотеза не создаётся, пока политика не утверждена.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError

from app.fav.approval import CostPolicy, PolicyApproval, PolicyNotApprovedError
from app.fav.eir import (
    classify_link,
    decide_link,
    link_mentions,
    propose_link,
    suggest_decision,
)
from app.fav.eir_profiles import get_profile
from app.fav.schema import (
    DateKind,
    DatePrecision,
    DecisionMethod,
    EventLink,
    FactDate,
    FactMention,
    LinkStatus,
    TextSpan,
    UniqueEvent,
)
from app.fav.thresholds import Action

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)

COST = {
    "over_merge_default": 10,
    "over_merge_payment": 20,
    "over_merge_contract": 20,
    "over_merge_obligation": 20,
    "over_merge_court": 20,
    "over_merge_delivery": 15,
    "over_merge_damage": 20,
    "under_merge_default": 1,
    "under_merge_critical": 2,
    "review_cost": 2,
}


def _approved() -> PolicyApproval:
    return _approved_with(under=COST["under_merge_default"])


def _approved_with(*, under: float) -> PolicyApproval:
    cost = dict(COST)
    cost["under_merge_default"] = under
    return PolicyApproval(
        policy_id="EIR-COST-1.0",
        policy_version="1.0",
        approval_status="APPROVED",
        policy_sha256="0" * 64,
        owner_username="Diorlov",
        owner_role="LEGAL_RISK_OWNER",
        approved_at="2026-11-30T20:25:53+00:00",
        decision_reference="Явное подтверждение владельца",
        cost_policy=CostPolicy(**cost),
        hash_verified=True,
    )


def _date(day: int) -> FactDate:
    return FactDate(
        raw=f"{day:02d}.02.2020",
        value=date(2020, 2, day),
        precision=DatePrecision.DAY,
        kind=DateKind.EVENT_DATE,
    )


def _mention(**overrides: object) -> FactMention:
    data: dict[str, object] = {
        "mention_id": "m-1",
        "case_id": "c-1",
        "case_family_id": "fam-1",
        "annotation_id": "a-1",
        "source_id": "s-1",
        "text_version_id": "tv-1",
        "span": TextSpan(start=0, end=5, quote="товар"),
        "fact_type": "DELIVERY",
        "amount": 150000.0,
        "dates": [_date(1)],
        "participants": ["ООО Ромашка"],
        "created_at": NOW,
    }
    data.update(overrides)
    return FactMention.model_validate(data)


def _event(**overrides: object) -> UniqueEvent:
    data: dict[str, object] = {
        "event_id": "e-1",
        "case_id": "c-1",
        "case_family_id": "fam-1",
        "event_type": "DELIVERY",
        "mention_ids": ["m-1"],
        "amount": 150000.0,
        "dates": [_date(1)],
        "participants": ["ООО Ромашка"],
        "created_at": NOW,
    }
    data.update(overrides)
    return UniqueEvent.model_validate(data)


class TestDeterministicClassification:
    def test_exact_match_is_confirmed(self) -> None:
        outcome = classify_link(_mention(), _event(), get_profile("DELIVERY"))
        assert outcome.status is LinkStatus.LINK_CONFIRMED

    def test_tolerance_sends_to_review_but_does_not_merge(self) -> None:
        """Допуск 3 дня: расхождение 2 дня — проверка, а не склейка."""
        outcome = classify_link(
            _mention(dates=[_date(1)]), _event(dates=[_date(3)]), get_profile("DELIVERY")
        )
        assert outcome.status is LinkStatus.LINK_REQUIRES_REVIEW

    def test_date_beyond_tolerance_is_separate(self) -> None:
        outcome = classify_link(
            _mention(dates=[_date(1)]), _event(dates=[_date(10)]), get_profile("DELIVERY")
        )
        assert outcome.status is LinkStatus.LINK_SEPARATE

    def test_amount_mismatch_is_separate(self) -> None:
        outcome = classify_link(
            _mention(amount=100.0), _event(amount=200.0), get_profile("DELIVERY")
        )
        assert outcome.status is LinkStatus.LINK_SEPARATE

    def test_rounded_amount_policy_ignores_kopecks(self) -> None:
        outcome = classify_link(
            _mention(amount=100.40, fact_type="PAYMENT"),
            _event(amount=100.30, event_type="PAYMENT"),
            get_profile("PAYMENT"),
        )
        assert outcome.status is LinkStatus.LINK_CONFIRMED

    def test_missing_required_amount_is_unresolved(self) -> None:
        outcome = classify_link(
            _mention(amount=None), _event(), get_profile("DELIVERY")
        )
        assert outcome.status is LinkStatus.LINK_UNRESOLVED

    def test_different_event_type_is_separate(self) -> None:
        outcome = classify_link(
            _mention(fact_type="PAYMENT"), _event(event_type="DELIVERY"), get_profile("DELIVERY")
        )
        assert outcome.status is LinkStatus.LINK_SEPARATE


class TestLinkRecords:
    def test_confirmed_link_has_author_and_policy(self) -> None:
        link = link_mentions(_mention(), _event(), profile=get_profile("DELIVERY"), now=NOW)
        assert link.status is LinkStatus.LINK_CONFIRMED
        assert link.decided_by is not None
        assert link.decided_at == NOW
        assert link.policy_version == "EIR-COST-1.0"
        assert link.affects_output is True

    def test_proposal_requires_approval(self) -> None:
        with pytest.raises(PolicyNotApprovedError):
            propose_link(_mention(), _event(), score=0.9, now=NOW, approval=None)

    def test_proposal_with_approval_is_only_a_hypothesis(self) -> None:
        link = propose_link(_mention(), _event(), score=0.9, now=NOW, approval=_approved())
        assert link.status is LinkStatus.LINK_PROPOSED
        assert link.score == 0.9
        assert link.affects_output is False

    def test_human_confirmation_of_review(self) -> None:
        link = link_mentions(
            _mention(dates=[_date(1)]), _event(dates=[_date(3)]),
            profile=get_profile("DELIVERY"), now=NOW,
        )
        assert link.status is LinkStatus.LINK_REQUIRES_REVIEW
        decision = decide_link(
            link,
            to_status=LinkStatus.LINK_CONFIRMED,
            actor="Diorlov",
            role="LEGAL_RISK_OWNER",
            reason="сверено с накладной",
            now=NOW,
        )
        assert decision.to_status is LinkStatus.LINK_CONFIRMED
        assert decision.method is DecisionMethod.HUMAN

    def test_terminal_status_cannot_be_changed(self) -> None:
        link = link_mentions(_mention(), _event(), profile=get_profile("DELIVERY"), now=NOW)
        with pytest.raises(ValidationError):
            decide_link(
                link,
                to_status=LinkStatus.LINK_SEPARATE,
                actor="Diorlov",
                role="LEGAL_RISK_OWNER",
                reason="передумал",
                now=NOW,
            )

    def test_probabilistic_decision_requires_approval(self) -> None:
        link = EventLink(
            link_id="l-1",
            case_id="c-1",
            case_family_id="fam-1",
            event_id="e-1",
            mention_id="m-1",
            status=LinkStatus.LINK_REQUIRES_REVIEW,
            method=DecisionMethod.HUMAN,
            policy_version="EIR-COST-1.0",
            created_at=NOW,
        )
        with pytest.raises(PolicyNotApprovedError):
            decide_link(
                link,
                to_status=LinkStatus.LINK_CONFIRMED,
                actor="model",
                role="",
                reason="похоже",
                now=NOW,
                method=DecisionMethod.PROBABILISTIC,
            )


class TestCostSensitiveSuggestion:
    """Порог — не 0.5, а цена ошибки из утверждённой политики."""

    def test_high_probability_suggests_merge(self) -> None:
        decision = suggest_decision(0.95, approval=_approved())
        assert decision.action is Action.MERGE

    def test_low_probability_suggests_separate(self) -> None:
        decision = suggest_decision(0.05, approval=_approved())
        assert decision.action is Action.SEPARATE

    def test_default_weights_never_review(self) -> None:
        """При under=1 и review=2 проверка дороже ошибки разделения."""
        decision = suggest_decision(0.5, approval=_approved())
        assert decision.action is Action.SEPARATE

    def test_expensive_under_merge_makes_review_optimal(self) -> None:
        """Если ошибка разделения дороже проверки, выбирается REVIEW."""
        decision = suggest_decision(0.5, approval=_approved_with(under=4.0))
        assert decision.action is Action.REVIEW
