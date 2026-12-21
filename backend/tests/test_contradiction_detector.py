"""Tests for deterministic contradiction detector (Phase 5)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.services.contradiction_detector import (
    CONTRADICTION_TYPES,
    detect_contradictions,
)


@dataclass
class FactStub:
    id: str
    case_id: str
    fact_type: str
    normalized_value: dict[str, Any] = field(default_factory=dict)
    party_role: str | None = None
    event_date: date | None = None
    status: str = "extracted"
    confidence: float | None = None
    source: str | None = "test"
    evidence_span_ids: list[Any] = field(default_factory=list)
    legacy_source: dict[str, Any] = field(default_factory=dict)
    metadata_json: dict[str, Any] = field(default_factory=dict)


@dataclass
class EventStub:
    id: str
    case_id: str
    event_type: str
    title: str = ""
    normalized_summary: str = ""
    status: str = "candidate"
    confidence: float | None = None
    primary_date: date | None = None
    primary_amount_minor_units: int | None = None
    primary_currency: str | None = None
    location_text: str | None = None
    participant_ids: list[Any] = field(default_factory=list)
    attributes_json: dict[str, Any] = field(default_factory=dict)


@dataclass
class EvidenceStub:
    id: str
    case_id: str
    document_id: str | None = None
    quote: str = ""
    source_ref: str = ""
    page_number: int | None = None
    metadata_json: dict[str, Any] = field(default_factory=dict)


def test_date_conflict_detected() -> None:
    facts = [
        FactStub(
            id="f1",
            case_id="c1",
            fact_type="contract_signed",
            party_role="plaintiff",
            event_date=date(2024, 1, 10),
            normalized_value={"subject": "contract_42", "predicate": "signed_on"},
            evidence_span_ids=["s1"],
        ),
        FactStub(
            id="f2",
            case_id="c1",
            fact_type="contract_signed",
            party_role="plaintiff",
            event_date=date(2024, 2, 10),
            normalized_value={"subject": "contract_42", "predicate": "signed_on"},
            evidence_span_ids=["s2"],
        ),
    ]

    result = detect_contradictions(facts=facts, events=[], evidence=[])

    assert len(result) == 1
    c = result[0]
    assert c.relation_type == "TEMPORAL"
    assert c.detection_method == "rule_temporal_fact_date"
    assert c.case_id == "c1"
    assert c.fact_id_a == "f1"
    assert c.fact_id_b == "f2"
    assert c.evidence_id_a == "s1"
    assert c.evidence_id_b == "s2"
    assert c.review_required is True
    assert c.status == "candidate"


def test_amount_conflict_detected() -> None:
    facts = [
        FactStub(
            id="a1",
            case_id="c1",
            fact_type="amount_claim",
            party_role="plaintiff",
            normalized_value={
                "subject": "principal_debt",
                "amount_minor_units": 100_00,
                "currency": "RUB",
            },
            evidence_span_ids=["s10"],
        ),
        FactStub(
            id="a2",
            case_id="c1",
            fact_type="amount_claim",
            party_role="plaintiff",
            normalized_value={
                "subject": "principal_debt",
                "amount_minor_units": 250_00,
                "currency": "RUB",
            },
            evidence_span_ids=["s11"],
        ),
    ]

    result = detect_contradictions(facts=facts)

    assert len(result) == 1
    c = result[0]
    assert c.relation_type == "QUANTITATIVE"
    assert c.detection_method == "rule_amount_conflict"
    assert c.fact_id_a == "a1"
    assert c.fact_id_b == "a2"
    assert c.evidence_id_a == "s10"
    assert c.evidence_id_b == "s11"
    assert c.metadata["amount_a_minor_units"] == 100_00
    assert c.metadata["amount_b_minor_units"] == 250_00


def test_event_actor_conflict_detected() -> None:
    events = [
        EventStub(
            id="e1",
            case_id="c1",
            event_type="payment_made",
            primary_date=date(2024, 3, 5),
            primary_amount_minor_units=500_00,
            primary_currency="RUB",
            attributes_json={"actor_text": "ООО Ромашка", "evidence_span_ids": ["es1"]},
        ),
        EventStub(
            id="e2",
            case_id="c1",
            event_type="payment_made",
            primary_date=date(2024, 3, 5),
            primary_amount_minor_units=500_00,
            primary_currency="RUB",
            attributes_json={"actor_text": "ИП Иванов", "evidence_span_ids": ["es2"]},
        ),
    ]

    result = detect_contradictions(facts=[], events=events, evidence=[])

    assert len(result) == 1
    c = result[0]
    assert c.relation_type == "ROLE"
    assert c.detection_method == "rule_event_actor_conflict"
    assert c.event_id_a == "e1"
    assert c.event_id_b == "e2"
    assert c.evidence_id_a == "es1"
    assert c.evidence_id_b == "es2"


def test_same_value_no_contradiction() -> None:
    facts = [
        FactStub(
            id="f1",
            case_id="c1",
            fact_type="contract_signed",
            party_role="plaintiff",
            event_date=date(2024, 1, 10),
            normalized_value={"subject": "contract_42", "predicate": "signed_on"},
            evidence_span_ids=["s1"],
        ),
        FactStub(
            id="f2",
            case_id="c1",
            fact_type="contract_signed",
            party_role="plaintiff",
            event_date=date(2024, 1, 10),
            normalized_value={"subject": "contract_42", "predicate": "signed_on"},
            evidence_span_ids=["s2"],
        ),
    ]
    amount_facts = [
        FactStub(
            id="a1",
            case_id="c1",
            fact_type="amount_claim",
            normalized_value={"subject": "debt", "amount_minor_units": 100_00, "currency": "RUB"},
            evidence_span_ids=["s3"],
        ),
        FactStub(
            id="a2",
            case_id="c1",
            fact_type="amount_claim",
            normalized_value={"subject": "debt", "amount_minor_units": 100_00, "currency": "RUB"},
            evidence_span_ids=["s4"],
        ),
    ]

    assert detect_contradictions(facts=facts) == []
    assert detect_contradictions(facts=amount_facts) == []


def test_missing_anchor_skip() -> None:
    # one side has no evidence anchor -> must skip
    facts = [
        FactStub(
            id="f1",
            case_id="c1",
            fact_type="contract_signed",
            event_date=date(2024, 1, 10),
            normalized_value={"subject": "contract_42"},
            evidence_span_ids=["s1"],
        ),
        FactStub(
            id="f2",
            case_id="c1",
            fact_type="contract_signed",
            event_date=date(2024, 2, 10),
            normalized_value={"subject": "contract_42"},
            evidence_span_ids=[],  # missing anchor
        ),
    ]

    assert detect_contradictions(facts=facts) == []


def test_cross_case_skip() -> None:
    facts = [
        FactStub(
            id="f1",
            case_id="c1",
            fact_type="contract_signed",
            event_date=date(2024, 1, 10),
            normalized_value={"subject": "contract_42"},
            evidence_span_ids=["s1"],
        ),
        FactStub(
            id="f2",
            case_id="c2",  # different case
            fact_type="contract_signed",
            event_date=date(2024, 2, 10),
            normalized_value={"subject": "contract_42"},
            evidence_span_ids=["s2"],
        ),
    ]

    assert detect_contradictions(facts=facts) == []


def test_deterministic_output() -> None:
    facts = [
        FactStub(
            id="f2",
            case_id="c1",
            fact_type="amount_claim",
            normalized_value={"subject": "debt", "amount_minor_units": 300_00, "currency": "RUB"},
            evidence_span_ids=["s2"],
        ),
        FactStub(
            id="f1",
            case_id="c1",
            fact_type="amount_claim",
            normalized_value={"subject": "debt", "amount_minor_units": 100_00, "currency": "RUB"},
            evidence_span_ids=["s1"],
        ),
    ]

    first = [c.to_dict() for c in detect_contradictions(facts=facts)]
    second = [c.to_dict() for c in detect_contradictions(facts=list(reversed(facts)))]

    assert first == second
    assert len(first) == 1
    assert first[0]["contradiction_key"] == second[0]["contradiction_key"]


def test_missing_anchor_both_sides_skip() -> None:
    events = [
        EventStub(
            id="e1",
            case_id="c1",
            event_type="payment_made",
            primary_date=date(2024, 3, 5),
            attributes_json={"actor_text": "A"},  # no evidence anchor
        ),
        EventStub(
            id="e2",
            case_id="c1",
            event_type="payment_made",
            primary_date=date(2024, 3, 5),
            attributes_json={"actor_text": "B"},  # no evidence anchor
        ),
    ]
    assert detect_contradictions(events=events) == []


def test_contradiction_types_declared() -> None:
    # API contract: supported types are declared for downstream registries/UI.
    assert set(CONTRADICTION_TYPES) == {
        "DIRECT",
        "TEMPORAL",
        "QUANTITATIVE",
        "ROLE",
        "ATTRIBUTIVE",
        "LEGAL_REFERENCE",
        "NORMATIVE",
    }
