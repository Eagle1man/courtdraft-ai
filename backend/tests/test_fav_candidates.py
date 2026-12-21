"""Кандидатные пары для вероятностной линковки.

Пары — это гипотезы, а не решения. Тесты фиксируют правила отбора, чтобы
мы не считали «всё со всем», и проверяют, что создание связей запрещено
без утверждённой политики.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from app.fav.approval import CostPolicy, PolicyApproval, PolicyNotApprovedError
from app.fav.candidates import CandidatePair, candidate_pairs, propose_links
from app.fav.schema import (
    DateKind,
    DatePrecision,
    FactDate,
    FactMention,
    LinkStatus,
    TextSpan,
    UniqueEvent,
)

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
    return PolicyApproval(
        policy_id="EIR-COST-1.0",
        policy_version="1.0",
        approval_status="APPROVED",
        policy_sha256="0" * 64,
        owner_username="Diorlov",
        owner_role="LEGAL_RISK_OWNER",
        approved_at="2026-11-30T20:25:53+00:00",
        decision_reference="Явное подтверждение владельца",
        cost_policy=CostPolicy(**COST),
        hash_verified=True,
    )


def _date(day: int, month: int = 2, year: int = 2020) -> FactDate:
    return FactDate(
        raw=f"{day:02d}.{month:02d}.{year}",
        value=date(year, month, day),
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
        "mention_ids": ["m-base"],
        "amount": 150000.0,
        "dates": [_date(1)],
        "participants": ["ООО Ромашка"],
        "created_at": NOW,
    }
    data.update(overrides)
    return UniqueEvent.model_validate(data)


class TestCandidatePairs:
    def test_different_fact_types_do_not_form_pair(self) -> None:
        pairs = candidate_pairs(
            [_mention(fact_type="PAYMENT")],
            [_event(event_type="DELIVERY")],
        )
        assert pairs == []

    def test_amounts_within_tolerance_form_pair(self) -> None:
        pairs = candidate_pairs(
            [_mention(amount=100.0)],
            [_event(amount=100.5)],
            amount_tolerance=0.01,
        )
        assert len(pairs) == 1
        assert pairs[0].mention_id == "m-1"
        assert pairs[0].event_id == "e-1"

    def test_amounts_outside_tolerance_are_rejected(self) -> None:
        pairs = candidate_pairs(
            [_mention(amount=100.0)],
            [_event(amount=120.0)],
            amount_tolerance=0.01,
        )
        assert pairs == []

    def test_dates_in_window_form_pair_outside_window_rejected(self) -> None:
        in_window = candidate_pairs(
            [_mention(dates=[_date(1)])],
            [_event(dates=[_date(7)])],
            date_window_days=7,
        )
        outside = candidate_pairs(
            [_mention(dates=[_date(1)])],
            [_event(dates=[_date(9)])],
            date_window_days=7,
        )
        assert len(in_window) == 1
        assert outside == []

    def test_score_in_range_and_descending(self) -> None:
        mention = _mention(mention_id="m-1")
        events = [
            _event(event_id="e-best", amount=150000.0, dates=[_date(1)]),
            _event(event_id="e-mid", amount=150000.0, dates=[_date(5)]),
            _event(event_id="e-low", amount=149000.0, dates=[_date(7)]),
        ]
        pairs = candidate_pairs([mention], events, amount_tolerance=0.01, date_window_days=7)
        scores = [pair.score for pair in pairs]
        assert scores
        assert all(0.0 <= score <= 1.0 for score in scores)
        assert scores == sorted(scores, reverse=True)

    def test_deterministic_order(self) -> None:
        mentions = [
            _mention(mention_id="m-1"),
            _mention(
                mention_id="m-2",
                span=TextSpan(start=10, end=15, quote="оплат"),
            ),
        ]
        events = [_event(event_id="e-1"), _event(event_id="e-2", mention_ids=["m-base-2"])]
        first = candidate_pairs(mentions, events)
        second = candidate_pairs(mentions, events)
        assert first == second
        assert [(p.mention_id, p.event_id, p.score) for p in first] == [
            (p.mention_id, p.event_id, p.score) for p in second
        ]

    def test_max_pairs_is_respected(self) -> None:
        mentions = [
            _mention(
                mention_id=f"m-{idx}",
                span=TextSpan(start=idx * 10, end=idx * 10 + 5, quote="товар"),
            )
            for idx in range(5)
        ]
        events = [
            _event(event_id=f"e-{idx}", mention_ids=[f"mb-{idx}"])
            for idx in range(5)
        ]
        pairs = candidate_pairs(mentions, events, max_pairs=3)
        assert len(pairs) == 3

    def test_participants_increase_score(self) -> None:
        base_mention = _mention(participants=["ООО Ромашка", "Иванов"])
        with_overlap = _event(event_id="e-overlap", participants=["ООО Ромашка", "Петров"])
        without_overlap = _event(event_id="e-empty", participants=["ЗАО Лотос"])

        pairs_overlap = candidate_pairs([base_mention], [with_overlap])
        pairs_empty = candidate_pairs([base_mention], [without_overlap])

        assert len(pairs_overlap) == 1
        assert len(pairs_empty) == 1
        assert pairs_overlap[0].score > pairs_empty[0].score

    def test_empty_inputs_return_empty(self) -> None:
        assert candidate_pairs([], [_event()]) == []
        assert candidate_pairs([_mention()], []) == []


class TestProposeLinks:
    def test_propose_links_without_approval_raises(self) -> None:
        pair = CandidatePair(mention_id="m-1", event_id="e-1", score=0.8, reason="test")
        with pytest.raises(PolicyNotApprovedError):
            propose_links([pair], [_mention()], [_event()], now=NOW, approval=None)

    def test_propose_links_with_approval_creates_proposed_links(self) -> None:
        pairs = [
            CandidatePair(mention_id="m-1", event_id="e-1", score=0.8, reason="test"),
            CandidatePair(mention_id="m-2", event_id="e-2", score=0.7, reason="test"),
        ]
        mentions = [
            _mention(mention_id="m-1"),
            _mention(
                mention_id="m-2",
                span=TextSpan(start=10, end=15, quote="оплат"),
            ),
        ]
        events = [
            _event(event_id="e-1"),
            _event(event_id="e-2", mention_ids=["mb-2"]),
        ]

        links = propose_links(pairs, mentions, events, now=NOW, approval=_approved())

        assert len(links) == 2
        assert all(link.status is LinkStatus.LINK_PROPOSED for link in links)
        assert all(link.affects_output is False for link in links)
