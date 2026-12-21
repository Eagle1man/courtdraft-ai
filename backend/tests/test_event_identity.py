"""Unit tests for deterministic event identity (Phase 3, D2)."""

from __future__ import annotations

from datetime import date

from app.services.event_identity import (
    DEFAULT_AUTO_MERGE_THRESHOLD,
    IDENTITY_VERSION,
    EventMentionInput,
    build_identity_key,
    decide_event_identity,
    normalize_event_mention,
    score_event_match,
)


def _mention(**overrides: object) -> EventMentionInput:
    base: dict[str, object] = {
        "event_type": "payment_made",
        "factual_action_date": date(2025, 1, 15),
        "document_date": date(2025, 1, 16),
        "received_date": None,
        "amount_minor_units": 100_000,
        "currency": "RUB",
        "actor_text": "ООО Ромашка",
        "counterparty_text": "Иванов И.И.",
        "location_text": "Москва",
        "evidence_span_id": "span-1",
        "quote_text": "Оплата 1000 руб. 15.01.2025",
        "case_id": "case-1",
    }
    base.update(overrides)
    return EventMentionInput(**base)  # type: ignore[arg-type]


def test_normalize_event_mention_is_stable() -> None:
    mention = _mention(actor_text="  ООО   Ромашка  ", currency="rub", event_type="Payment Made")

    normalized = normalize_event_mention(mention)

    assert normalized.event_type == "payment_made"
    assert normalized.actor_text == "ооо ромашка"
    assert normalized.currency == "RUB"
    assert normalized.primary_date == date(2025, 1, 15)
    assert normalized.primary_date_kind == "factual_action_date"
    assert normalized.has_provenance is True


def test_build_identity_key_contains_version_and_core_buckets() -> None:
    key = build_identity_key(_mention())

    assert key.startswith(f"{IDENTITY_VERSION}|payment_made|")
    assert "2025-01-15" in key
    assert "amount:RUB:100000" in key
    assert "иванов" in key
    assert "москва" in key


def test_exact_match_is_auto_merge() -> None:
    left = _mention(evidence_span_id="span-1")
    right = _mention(evidence_span_id="span-2", quote_text="Оплата 1000 руб")

    score = score_event_match(left, right)

    assert score.decision == "AUTO_MERGE"
    assert score.score_total >= DEFAULT_AUTO_MERGE_THRESHOLD
    assert score.blockers == []
    assert "event_type" in score.matched_fields
    assert "date" in score.matched_fields
    assert "amount" in score.matched_fields


def test_different_dates_conflict_blocks_merge() -> None:
    left = _mention()
    right = _mention(factual_action_date=date(2025, 2, 20), evidence_span_id="span-2")

    score = score_event_match(left, right)

    assert score.decision == "NO_MERGE"
    assert "conflicting_dates" in score.blockers
    assert score.field_scores["date"] == 0


def test_different_amounts_conflict_blocks_merge() -> None:
    left = _mention()
    right = _mention(amount_minor_units=200_000, evidence_span_id="span-2")

    score = score_event_match(left, right)

    assert score.decision == "NO_MERGE"
    assert "conflicting_amounts" in score.blockers
    assert score.field_scores["amount"] == 0


def test_different_actors_do_not_auto_merge() -> None:
    left = _mention()
    right = _mention(actor_text="ООО Василек", counterparty_text="Петров П.П.", evidence_span_id="span-2")

    score = score_event_match(left, right)

    assert score.decision == "NO_MERGE"
    assert "conflicting_actors" in score.blockers
    assert score.field_scores["actors"] == 0


def test_missing_span_is_missing_provenance() -> None:
    left = _mention(evidence_span_id=None)
    right = _mention(evidence_span_id="span-2")

    score = score_event_match(left, right)

    assert score.decision == "REVIEW"
    assert "missing_provenance" in score.blockers
    assert "left_evidence_span_id" in score.missing_fields


def test_no_anchors_requires_review() -> None:
    left = _mention(
        factual_action_date=None,
        document_date=None,
        received_date=None,
        amount_minor_units=None,
        actor_text=None,
        counterparty_text=None,
        location_text=None,
        evidence_span_id="span-1",
    )
    right = _mention(
        factual_action_date=None,
        document_date=None,
        received_date=None,
        amount_minor_units=None,
        actor_text=None,
        counterparty_text=None,
        location_text=None,
        evidence_span_id="span-2",
    )

    score = score_event_match(left, right)

    assert score.decision == "REVIEW"
    assert "no_anchors" in score.blockers


def test_conflicting_anchors_received_vs_factual_date_not_collapsed() -> None:
    # Same calendar date but different semantic anchors: factual vs received only.
    mention = _mention(
        factual_action_date=date(2025, 1, 15),
        document_date=None,
        received_date=None,
        evidence_span_id="span-mention",
    )
    event_candidate = _mention(
        factual_action_date=None,
        document_date=None,
        received_date=date(2025, 1, 15),
        evidence_span_id="span-event",
    )

    score = score_event_match(event_candidate, mention)

    assert score.decision == "NO_MERGE"
    assert "incomparable_date_kinds" in score.blockers


def test_event_vs_mention_comparison_works() -> None:
    mention = _mention(evidence_span_id="span-mention", quote_text="Платеж по договору")
    event_as_mention_shape = _mention(
        evidence_span_id="span-event",
        quote_text="Событие оплаты",
        document_date=date(2025, 1, 15),
    )

    score = score_event_match(mention, event_as_mention_shape)
    key_left = build_identity_key(mention)
    key_right = build_identity_key(event_as_mention_shape)

    assert score.identity_version == IDENTITY_VERSION
    assert score.decision == "AUTO_MERGE"
    assert key_left == key_right


def test_determinism_same_input_same_result() -> None:
    left = _mention()
    right = _mention(evidence_span_id="span-2")

    first = score_event_match(left, right)
    second = score_event_match(left, right)

    assert first == second
    assert first.to_dict() == second.to_dict()
    assert decide_event_identity(first.score_total, first.blockers) == first.decision


def test_decide_event_identity_thresholds() -> None:
    assert decide_event_identity(95, []) == "AUTO_MERGE"
    assert decide_event_identity(75, []) == "REVIEW"
    assert decide_event_identity(10, []) == "NO_MERGE"
    assert decide_event_identity(95, ["missing_provenance"]) == "REVIEW"
    assert decide_event_identity(95, ["conflicting_dates"]) == "NO_MERGE"
