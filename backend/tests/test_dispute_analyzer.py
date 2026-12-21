"""Tests for deterministic dispute analyzer (Phase 4)."""

from __future__ import annotations

import pytest

from app.services.dispute_analyzer import (
    ALLOWED_DISPUTE_TYPES,
    ALLOWED_STATUSES,
    DisputeAnalysisResult,
    PartyPositionInput,
    analyze_disputes,
)


def _position(**overrides: object) -> PartyPositionInput:
    base: dict[str, object] = {
        "position_id": "pos-1",
        "case_id": "case-1",
        "party_role": "plaintiff",
        "position_kind": "claim",
        "subject_key": "debt_amount",
        "subject_matter": "Сумма задолженности",
        "text": "Истец утверждает задолженность 120 000 руб.",
        "evidence_ids": ("ev-1",),
        "fact_ids": ("fact-1",),
        "dispute_type": "factual",
    }
    base.update(overrides)
    return PartyPositionInput(**base)  # type: ignore[arg-type]


def test_two_sides_conflict_produces_disputed_candidate() -> None:
    positions = [
        _position(
            position_id="pos-p",
            party_role="plaintiff",
            position_kind="claim",
            evidence_ids=("ev-p",),
            fact_ids=("fact-p",),
        ),
        _position(
            position_id="pos-d",
            party_role="defendant",
            position_kind="objection",
            text="Ответчик отрицает задолженность.",
            evidence_ids=("ev-d",),
            fact_ids=("fact-d",),
        ),
    ]

    result = analyze_disputes(
        positions,
        facts=[{"fact_id": "fact-p"}, {"fact_id": "fact-d"}],
        evidence=[{"evidence_id": "ev-p"}, {"evidence_id": "ev-d"}],
    )

    assert isinstance(result, DisputeAnalysisResult)
    assert result.case_id == "case-1"
    assert len(result.candidates) == 1
    candidate = result.candidates[0]
    assert candidate.status == "disputed"
    assert candidate.dispute_type == "factual"
    assert candidate.review_required is True
    assert candidate.detection_method == "rule"
    assert set(candidate.position_ids) == {"pos-p", "pos-d"}
    assert set(candidate.participant_roles) == {"defendant", "plaintiff"}
    assert set(candidate.evidence_ids) == {"ev-d", "ev-p"}
    assert set(candidate.fact_ids) == {"fact-d", "fact-p"}
    assert candidate.confidence is not None
    assert 0.0 <= candidate.confidence <= 1.0
    assert candidate.metadata["has_conflict"] is True
    assert candidate.metadata["confidence_is_heuristic"] is True


def test_one_side_only_is_not_disputed() -> None:
    result = analyze_disputes(
        [_position(position_id="pos-p", party_role="plaintiff", position_kind="claim")],
        facts=[{"fact_id": "fact-1"}],
        evidence=[{"evidence_id": "ev-1"}],
    )

    assert len(result.candidates) == 1
    candidate = result.candidates[0]
    assert candidate.status == "not_disputed_by_parties"
    assert candidate.review_required is True
    assert "только одной стороны" in " ".join(candidate.unresolved_questions).lower()
    assert candidate.metadata["side_count"] == 1


def test_missing_evidence_and_facts_returns_insufficient_information() -> None:
    positions = [
        _position(position_id="pos-p", party_role="plaintiff", evidence_ids=(), fact_ids=()),
        _position(
            position_id="pos-d",
            party_role="defendant",
            position_kind="objection",
            evidence_ids=(),
            fact_ids=(),
        ),
    ]

    result = analyze_disputes(positions, facts=[], evidence=[])

    candidate = result.candidates[0]
    assert candidate.status == "insufficient_information"
    assert candidate.evidence_ids == ()
    assert candidate.fact_ids == ()
    assert candidate.confidence is not None and candidate.confidence <= 0.3
    assert any("Недостаточно подтвержденных ссылок" in q for q in candidate.unresolved_questions)
    # Invariant: no disputed status without refs.
    assert candidate.status not in {"disputed", "partially_disputed", "conflicting_evidence"}


def test_cross_case_is_forbidden() -> None:
    positions = [
        _position(position_id="pos-1", case_id="case-1"),
        _position(position_id="pos-2", case_id="case-2", party_role="defendant"),
    ]

    with pytest.raises(ValueError, match="cross-case"):
        analyze_disputes(positions, facts=[{"fact_id": "fact-1"}], evidence=[{"evidence_id": "ev-1"}])


def test_cross_case_in_evidence_is_forbidden() -> None:
    positions = [_position(position_id="pos-1", case_id="case-1")]
    with pytest.raises(ValueError, match="cross-case"):
        analyze_disputes(
            positions,
            facts=[{"fact_id": "fact-1", "case_id": "case-1"}],
            evidence=[{"evidence_id": "ev-1", "case_id": "case-2"}],
        )


def test_dispute_types_are_supported() -> None:
    base_fact = [{"fact_id": "fact-1"}]
    base_evidence = [{"evidence_id": "ev-1"}]

    def run(dispute_type: str, subject_key: str = "subject") -> str:
        result = analyze_disputes(
            [
                _position(position_id="p1", dispute_type=dispute_type, subject_key=subject_key),
                _position(
                    position_id="p2",
                    party_role="defendant",
                    position_kind="objection",
                    dispute_type=dispute_type,
                    subject_key=subject_key,
                ),
            ],
            facts=base_fact,
            evidence=base_evidence,
        )
        return result.candidates[0].dispute_type

    assert run("factual") == "factual"
    assert run("legal") == "legal"
    assert run("evidentiary") == "evidentiary"
    assert run("procedural") == "procedural"
    assert run("mixed") == "mixed"
    # Prefix inference.
    assert run("factual", subject_key="legal:contract_interpretation") == "legal"


def test_deterministic_output_for_same_input() -> None:
    positions = [
        _position(position_id="pos-d", party_role="defendant", position_kind="objection", evidence_ids=("ev-2",), fact_ids=("fact-2",)),
        _position(position_id="pos-p", party_role="plaintiff", position_kind="claim", evidence_ids=("ev-1",), fact_ids=("fact-1",)),
    ]
    facts = [{"fact_id": "fact-2"}, {"fact_id": "fact-1"}]
    evidence = [{"evidence_id": "ev-2"}, {"evidence_id": "ev-1"}]

    first = analyze_disputes(list(positions), list(facts), list(evidence))
    second = analyze_disputes(list(reversed(positions)), list(reversed(facts)), list(reversed(evidence)))

    assert first.to_dict() == second.to_dict()


def test_missing_subject_key_is_rejected() -> None:
    result = analyze_disputes(
        [_position(position_id="pos-1", subject_key="", subject_matter="")],
        facts=[{"fact_id": "fact-1"}],
        evidence=[{"evidence_id": "ev-1"}],
    )

    assert result.candidates == ()
    assert len(result.rejected) == 1
    assert result.rejected[0]["reason"] == "missing_subject_key"


def test_admission_by_other_side_is_not_disputed() -> None:
    positions = [
        _position(position_id="pos-p", party_role="plaintiff", position_kind="claim"),
        _position(
            position_id="pos-d",
            party_role="defendant",
            position_kind="admission",
            text="Ответчик признает долг.",
        ),
    ]
    result = analyze_disputes(
        positions,
        facts=[{"fact_id": "fact-1"}],
        evidence=[{"evidence_id": "ev-1"}],
    )

    candidate = result.candidates[0]
    assert candidate.status == "not_disputed_by_parties"
    assert candidate.metadata["has_conflict"] is False


def test_unknown_reference_is_reported_but_deterministic() -> None:
    positions = [
        _position(position_id="pos-p", evidence_ids=("ev-missing",), fact_ids=("fact-1",)),
        _position(
            position_id="pos-d",
            party_role="defendant",
            position_kind="objection",
            evidence_ids=("ev-1",),
            fact_ids=("fact-1",),
        ),
    ]
    result = analyze_disputes(
        positions,
        facts=[{"fact_id": "fact-1"}],
        evidence=[{"evidence_id": "ev-1"}],
    )

    candidate = result.candidates[0]
    assert "ev-missing" not in candidate.evidence_ids
    assert "evidence:ev-missing" in candidate.metadata["unknown_references"]
    assert any("отсутствующие во входном наборе" in q for q in candidate.unresolved_questions)


def test_status_and_type_constants_cover_design() -> None:
    assert {"factual", "legal", "evidentiary", "procedural", "mixed"} == ALLOWED_DISPUTE_TYPES
    assert {
        "not_disputed_by_parties",
        "disputed",
        "partially_disputed",
        "insufficient_information",
        "conflicting_evidence",
        "requires_human_review",
    } == ALLOWED_STATUSES
