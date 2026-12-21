"""Unit tests for deterministic event builder (Phase 3, D2)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.services.event_builder import (
    build_mention_report,
    build_mentions_from_facts,
    summarize_event_candidates,
)
from app.services.event_registry import EventMentionInput


@dataclass
class FakeSpan:
    id: uuid.UUID
    case_id: uuid.UUID
    document_id: uuid.UUID | None = None
    quote: str = ""
    source_ref: str = ""
    page_number: int | None = None
    char_start: int | None = None
    char_end: int | None = None
    anchor_status: str = "resolved"
    metadata_json: dict[str, Any] = field(default_factory=dict)


@dataclass
class FakeFact:
    id: uuid.UUID
    case_id: uuid.UUID
    fact_type: str = "fact"
    normalized_value: dict[str, Any] = field(default_factory=dict)
    party_role: str | None = None
    event_date: date | None = None
    status: str = "confirmed"
    confidence: float | None = 0.9
    source: str | None = "deterministic"
    evidence_span_ids: list[Any] = field(default_factory=list)
    legacy_source: dict[str, Any] = field(default_factory=dict)
    metadata_json: dict[str, Any] = field(default_factory=dict)


def _ids() -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    return uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


def test_fact_with_quote_span_builds_mention() -> None:
    case_id, doc_id, span_id = _ids()
    fact_id = uuid.uuid4()
    span = FakeSpan(
        id=span_id,
        case_id=case_id,
        document_id=doc_id,
        quote="Оплата по договору 1000 руб. 15.01.2025",
        source_ref="договор.pdf",
        page_number=2,
        char_start=10,
        char_end=55,
    )
    fact = FakeFact(
        id=fact_id,
        case_id=case_id,
        fact_type="payment_made",
        normalized_value={
            "factual_action_date": "2025-01-15",
            "amount": "1000 руб",
            "actor": "ООО Ромашка",
            "counterparty": "ИП Иванов",
            "location": "Москва",
        },
        evidence_span_ids=[span_id],
    )

    mentions = build_mentions_from_facts([fact], [span])

    assert len(mentions) == 1
    mention = mentions[0]
    assert isinstance(mention, EventMentionInput)
    assert mention.event_type == "payment_made"
    assert mention.factual_action_date == date(2025, 1, 15)
    assert mention.amount_minor_units == 100000
    assert mention.currency == "RUB"
    assert mention.actor_text == "ООО Ромашка"
    assert mention.counterparty_text == "ИП Иванов"
    assert mention.location_text == "Москва"
    assert mention.evidence_span_id == span_id
    assert mention.document_id == doc_id
    assert mention.quote_text == "Оплата по договору 1000 руб. 15.01.2025"
    assert mention.page_number == 2
    assert mention.char_start == 10
    assert mention.char_end == 55
    assert mention.source_ref == "договор.pdf"
    assert mention.extraction_method == "fact_trace_builder"
    assert mention.normalization_json["fact_id"] == str(fact_id)
    assert mention.normalization_json["span_id"] == str(span_id)


def test_missing_provenance_is_skipped_and_reported() -> None:
    case_id = uuid.uuid4()
    fact = FakeFact(
        id=uuid.uuid4(),
        case_id=case_id,
        fact_type="payment_made",
        normalized_value={"factual_action_date": "2025-01-15", "amount": 1000},
        evidence_span_ids=[],  # no spans
    )

    report = build_mention_report([fact], [])

    assert report.mentions == []
    assert len(report.skipped) == 1
    assert report.skipped[0].reason == "missing_provenance"
    assert report.skipped[0].fact_id == str(fact.id)
    assert len(report.review) == 1


def test_span_without_anchor_is_skipped_as_missing_provenance() -> None:
    case_id = uuid.uuid4()
    span_id = uuid.uuid4()
    # Span exists but has no quote/ref/offsets - not a valid provenance anchor.
    span = FakeSpan(id=span_id, case_id=case_id, quote="", source_ref="", page_number=None)
    fact = FakeFact(
        id=uuid.uuid4(),
        case_id=case_id,
        fact_type="payment_made",
        normalized_value={"factual_action_date": "2025-01-15"},
        evidence_span_ids=[span_id],
    )

    report = build_mention_report([fact], [span])

    assert report.mentions == []
    assert len(report.skipped) == 1
    assert report.skipped[0].reason == "missing_provenance"
    assert report.skipped[0].details["cause"] == "evidence_spans_without_anchor"


def test_date_and_amount_extraction_from_normalized_value() -> None:
    case_id = uuid.uuid4()
    span_id = uuid.uuid4()
    span = FakeSpan(
        id=span_id,
        case_id=case_id,
        quote="Сумма задолженности 12 345,67 рублей",
        source_ref="акт.pdf",
        page_number=1,
    )
    fact = FakeFact(
        id=uuid.uuid4(),
        case_id=case_id,
        fact_type="debt_arose",
        event_date=None,
        normalized_value={
            "date": "10.02.2024",
            "amount": "12 345,67 руб.",
            "currency": "rub",
        },
        evidence_span_ids=[span_id],
    )

    mentions = build_mentions_from_facts([fact], [span])

    assert len(mentions) == 1
    mention = mentions[0]
    assert mention.event_type == "debt_arose"
    assert mention.factual_action_date == date(2024, 2, 10)
    assert mention.amount_minor_units == 1234567
    assert mention.currency == "RUB"


def test_event_date_column_has_priority() -> None:
    case_id = uuid.uuid4()
    span_id = uuid.uuid4()
    span = FakeSpan(id=span_id, case_id=case_id, quote="q", source_ref="r", page_number=1)
    fact = FakeFact(
        id=uuid.uuid4(),
        case_id=case_id,
        fact_type="payment_made",
        event_date=date(2023, 3, 3),
        normalized_value={"factual_action_date": "2024-04-04"},
        evidence_span_ids=[span_id],
    )

    mentions = build_mentions_from_facts([fact], [span])

    assert len(mentions) == 1
    assert mentions[0].factual_action_date == date(2023, 3, 3)


def test_amount_minor_units_field_is_used_as_is() -> None:
    case_id = uuid.uuid4()
    span_id = uuid.uuid4()
    span = FakeSpan(id=span_id, case_id=case_id, quote="q", source_ref="r", page_number=1)
    fact = FakeFact(
        id=uuid.uuid4(),
        case_id=case_id,
        fact_type="payment_made",
        normalized_value={"amount_minor_units": 5050, "currency": "RUB"},
        evidence_span_ids=[span_id],
    )

    mentions = build_mentions_from_facts([fact], [span])

    assert mentions[0].amount_minor_units == 5050
    assert mentions[0].currency == "RUB"


def test_deterministic_output_for_same_input() -> None:
    case_id = uuid.uuid4()
    span1_id = uuid.uuid4()
    span2_id = uuid.uuid4()
    fact1_id = uuid.uuid4()
    fact2_id = uuid.uuid4()
    spans = [
        FakeSpan(id=span2_id, case_id=case_id, quote="quote 2", source_ref="b", page_number=2),
        FakeSpan(id=span1_id, case_id=case_id, quote="quote 1", source_ref="a", page_number=1),
    ]
    facts = [
        FakeFact(
            id=fact2_id,
            case_id=case_id,
            fact_type="payment_made",
            normalized_value={"date": "2024-01-02", "amount": 200, "currency": "RUB"},
            evidence_span_ids=[span2_id],
        ),
        FakeFact(
            id=fact1_id,
            case_id=case_id,
            fact_type="debt_arose",
            normalized_value={"date": "2024-01-01", "amount": 100, "currency": "RUB"},
            evidence_span_ids=[span1_id],
        ),
    ]

    result_a = build_mentions_from_facts(list(facts), list(spans))
    result_b = build_mentions_from_facts(list(reversed(facts)), list(reversed(spans)))

    expected_ids = sorted([str(fact1_id), str(fact2_id)])
    assert [m.normalization_json["fact_id"] for m in result_a] == expected_ids
    assert [m.normalization_json["fact_id"] for m in result_b] == expected_ids
    assert summarize_event_candidates(result_a) == summarize_event_candidates(result_b)
    assert [m.event_type for m in result_a] == [m.event_type for m in result_b]
    assert [m.factual_action_date for m in result_a] == [m.factual_action_date for m in result_b]


def test_cross_case_span_is_not_used() -> None:
    case_id = uuid.uuid4()
    other_case_id = uuid.uuid4()
    span_id = uuid.uuid4()
    span = FakeSpan(
        id=span_id,
        case_id=other_case_id,  # different case
        quote="Чужое дело",
        source_ref="other.pdf",
        page_number=1,
    )
    fact = FakeFact(
        id=uuid.uuid4(),
        case_id=case_id,
        fact_type="payment_made",
        normalized_value={"date": "2024-01-01"},
        evidence_span_ids=[span_id],
    )

    report = build_mention_report([fact], [span])

    assert report.mentions == []
    assert len(report.skipped) == 1
    assert report.skipped[0].reason == "missing_provenance"
    assert report.skipped[0].details["cause"] == "no_resolvable_evidence_spans"


def test_summarize_event_candidates_counts() -> None:
    case_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    span1 = FakeSpan(id=uuid.uuid4(), case_id=case_id, document_id=doc_id, quote="q1", source_ref="r1")
    span2 = FakeSpan(id=uuid.uuid4(), case_id=case_id, document_id=doc_id, quote="q2", source_ref="r2")
    facts = [
        FakeFact(
            id=uuid.uuid4(),
            case_id=case_id,
            fact_type="payment_made",
            normalized_value={"date": "2024-01-01", "amount": 100, "currency": "RUB", "actor": "A"},
            evidence_span_ids=[span1.id],
        ),
        FakeFact(
            id=uuid.uuid4(),
            case_id=case_id,
            fact_type="payment_made",
            normalized_value={"amount": 200, "currency": "RUB"},
            evidence_span_ids=[span2.id],
        ),
    ]

    mentions = build_mentions_from_facts(facts, [span1, span2])
    summary = summarize_event_candidates(mentions)

    assert summary["total_mentions"] == 2
    assert summary["by_event_type"] == {"payment_made": 2}
    assert summary["with_date"] == 1
    assert summary["with_amount"] == 2
    assert summary["with_actor"] == 1
    assert summary["with_provenance"] == 2
    assert summary["missing_provenance"] == 0
    assert summary["deterministic"] is True


def test_summarize_event_candidates_accepts_report() -> None:
    case_id = uuid.uuid4()
    span = FakeSpan(id=uuid.uuid4(), case_id=case_id, quote="q", source_ref="r", page_number=1)
    good_fact = FakeFact(
        id=uuid.uuid4(),
        case_id=case_id,
        fact_type="payment_made",
        normalized_value={"date": "2024-01-01"},
        evidence_span_ids=[span.id],
    )
    bad_fact = FakeFact(
        id=uuid.uuid4(),
        case_id=case_id,
        fact_type="payment_made",
        normalized_value={"date": "2024-01-02"},
        evidence_span_ids=[],
    )

    report = build_mention_report([good_fact, bad_fact], [span])
    summary = summarize_event_candidates(report)

    assert summary["total_mentions"] == 1
    assert summary["skipped_total"] == 1
    assert summary["skipped_by_reason"] == {"missing_provenance": 1}
    assert summary["review_total"] == 1


def test_non_event_reconciliation_fact_is_skipped_without_review() -> None:
    case_id = uuid.uuid4()
    span = FakeSpan(id=uuid.uuid4(), case_id=case_id, quote="q", source_ref="r", page_number=1)
    fact = FakeFact(
        id=uuid.uuid4(),
        case_id=case_id,
        fact_type="amount_conflict",
        normalized_value={"amount": 100},
        evidence_span_ids=[span.id],
    )

    report = build_mention_report([fact], [span])

    assert report.mentions == []
    assert len(report.skipped) == 1
    assert report.skipped[0].reason == "non_event_fact_type"
    assert report.review == []


def test_unknown_fact_type_is_slugged_deterministically() -> None:
    case_id = uuid.uuid4()
    span = FakeSpan(id=uuid.uuid4(), case_id=case_id, quote="q", source_ref="r", page_number=1)
    fact = FakeFact(
        id=uuid.uuid4(),
        case_id=case_id,
        fact_type="Custom Event Type",
        normalized_value={},
        evidence_span_ids=[span.id],
    )

    mentions = build_mentions_from_facts([fact], [span])

    assert mentions[0].event_type == "custom_event_type"
