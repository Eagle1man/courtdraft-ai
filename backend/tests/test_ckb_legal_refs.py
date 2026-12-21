from __future__ import annotations

import socket
from dataclasses import dataclass
from datetime import date
from typing import Any

import pytest

from app.services.ckb.legal_refs import (
    ActorRole,
    CkbLegalReferenceResolver,
    CourtPracticeReference,
    CreatedFrom,
    EpistemicStatus,
    LegalNormReference,
    LegalReferenceLink,
    LegalResolutionStatus,
    LinkFromType,
    LinkRelation,
    ReferenceKind,
    ReviewStatus,
    assert_practice_not_verified_law,
    validate_assertion_context,
    validate_case_scoped_link,
)
from app.services.legal_sources import LegalProvisionHit

CASE_A = "11111111-1111-1111-1111-111111111111"
CASE_B = "22222222-2222-2222-2222-222222222222"
REF_NORM = "33333333-3333-3333-3333-333333333333"
REF_PRACTICE = "44444444-4444-4444-4444-444444444444"
LINK_ID = "55555555-5555-5555-5555-555555555555"
FROM_ID = "66666666-6666-6666-6666-666666666666"


def _norm_ref(**overrides: Any) -> LegalNormReference:
    payload: dict[str, Any] = {
        "legal_reference_id": REF_NORM,
        "case_id": CASE_A,
        "reference_kind": ReferenceKind.LEGAL_NORM,
        "citation_raw": "ст. 333 ГК РФ",
        "code": "ГК",
        "article": "333",
        "source_status": "secondary_dataset",
        "resolution_status": LegalResolutionStatus.NOT_REQUESTED,
        "limitations": [],
        "created_from": CreatedFrom.PARTY_CITATION,
        "review_status": ReviewStatus.CANDIDATE,
    }
    payload.update(overrides)
    return LegalNormReference(**payload)


def _practice_ref(**overrides: Any) -> CourtPracticeReference:
    payload: dict[str, Any] = {
        "practice_reference_id": REF_PRACTICE,
        "case_id": CASE_A,
        "reference_kind": ReferenceKind.COURT_PRACTICE,
        "doc_id": "practice-001",
        "source_name": "local_practice_dataset",
        "source_status": "secondary_dataset",
        "passage_anchor": {"doc_id": "practice-001", "start": 10, "end": 42},
        "limitations": ["not_verified_law", "context_only"],
    }
    payload.update(overrides)
    return CourtPracticeReference(**payload)


def _link(**overrides: Any) -> LegalReferenceLink:
    payload: dict[str, Any] = {
        "link_id": LINK_ID,
        "case_id": CASE_A,
        "from_type": LinkFromType.ASSERTION,
        "from_id": FROM_ID,
        "reference_kind": ReferenceKind.LEGAL_NORM,
        "reference_id": REF_NORM,
        "relation": LinkRelation.CITES,
        "actor_role": ActorRole.PARTY_PLAINTIFF,
        "epistemic_status": EpistemicStatus.ASSERTED,
    }
    payload.update(overrides)
    return LegalReferenceLink(**payload)


@dataclass
class FakeLocalAdapter:
    hit: LegalProvisionHit | None = None
    calls: list[dict[str, Any]] | None = None

    def get_provision_sync(
        self,
        code: str,
        article: str,
        *,
        part: str | None = None,
        point: str | None = None,
        as_of: date | None = None,
    ) -> LegalProvisionHit | None:
        if self.calls is None:
            self.calls = []
        self.calls.append(
            {"code": code, "article": article, "part": part, "point": point, "as_of": as_of}
        )
        return self.hit


class NoNetworkSocket(socket.socket):
    def connect(self, *args: Any, **kwargs: Any) -> None:  # pragma: no cover - safety net
        raise AssertionError("network access is forbidden in CKB legal resolver tests")


def test_norm_dto_validation_and_no_norm_text_field() -> None:
    ref = _norm_ref()
    assert ref.case_id == CASE_A
    assert ref.reference_kind == ReferenceKind.LEGAL_NORM
    assert ref.is_fail_closed is False

    with pytest.raises(ValueError, match="case_id"):
        _norm_ref(case_id="not-a-uuid")

    with pytest.raises(TypeError):
        # norm text must not be accepted as a constructor field
        LegalNormReference(  # type: ignore[call-arg]
            legal_reference_id=REF_NORM,
            case_id=CASE_A,
            reference_kind=ReferenceKind.LEGAL_NORM,
            citation_raw="ст. 333 ГК РФ",
            source_status="official",
            resolution_status=LegalResolutionStatus.RESOLVED,
            text="нельзя хранить текст нормы",
        )


def test_practice_dto_is_secondary_and_not_verified_law() -> None:
    ref = _practice_ref(limitations=[])
    # DTO enforces required limitations.
    assert "not_verified_law" in ref.limitations
    assert "context_only" in ref.limitations
    assert ref.is_verified_law is False

    assert_practice_not_verified_law(ref)

    with pytest.raises(ValueError, match="case_id"):
        _practice_ref(case_id="bad")


def test_case_scope_validation_rejects_cross_case_link() -> None:
    ref = _norm_ref(case_id=CASE_A)
    link = _link(case_id=CASE_B)

    with pytest.raises(ValueError, match="case scope mismatch|expected case scope"):
        validate_case_scoped_link(link=link, reference=ref, expected_case_id=CASE_A)

    with pytest.raises(ValueError, match="case scope mismatch"):
        validate_case_scoped_link(link=_link(case_id=CASE_B), reference=ref)


def test_case_scope_validation_accepts_same_case() -> None:
    ref = _norm_ref(case_id=CASE_A)
    link = _link(case_id=CASE_A, reference_id=REF_NORM)
    validate_case_scoped_link(link=link, reference=ref, expected_case_id=CASE_A)


def test_resolver_missing_source_is_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "socket", NoNetworkSocket)
    adapter = FakeLocalAdapter(hit=None)
    resolver = CkbLegalReferenceResolver(adapter)

    result = resolver.resolve_norm_reference(_norm_ref(as_of_date=date(2026, 1, 1)))

    assert result.status == LegalResolutionStatus.MISSING
    assert result.is_fail_closed is True
    assert result.reference.is_fail_closed is True
    assert result.reference.resolution_status == LegalResolutionStatus.MISSING
    assert "provision_not_found" in (result.resolution.limitations)
    assert adapter.calls == [
        {"code": "ГК", "article": "333", "part": None, "point": None, "as_of": date(2026, 1, 1)}
    ]


def test_resolver_date_mismatch_is_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "socket", NoNetworkSocket)
    hit = LegalProvisionHit(
        code="ГК",
        article="333",
        title="Уменьшение неустойки",
        text="Текст нормы",
        source_name="local_db_snapshot",
        source_status="official",
        consolidation_status="derived_consolidation",
        history_available=True,
        effective_from=date(2020, 1, 1),
        effective_to=date(2021, 1, 1),
        limitations=[],
        metadata={"in_force_on_date": False, "snapshot_id": "snap-1"},
    )
    adapter = FakeLocalAdapter(hit=hit)
    resolver = CkbLegalReferenceResolver(adapter)

    result = resolver.resolve_norm_reference(_norm_ref(as_of_date=date(2025, 1, 1)))

    assert result.status == LegalResolutionStatus.DATE_UNRESOLVED
    assert result.is_fail_closed is True
    assert "not_in_force_on_date" in result.reference.limitations
    # No norm text copied into reference DTO.
    assert not hasattr(result.reference, "text")
    assert not hasattr(result.reference, "norm_text")


def test_resolver_edition_unverified_when_no_as_of(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "socket", NoNetworkSocket)
    hit = LegalProvisionHit(
        code="ГК",
        article="333",
        title="Уменьшение неустойки",
        text="Текст нормы",
        source_name="local_db_snapshot",
        source_status="official",
        consolidation_status="derived_consolidation",
        history_available=True,
        effective_from=date(2020, 1, 1),
        effective_to=None,
        limitations=[],
        metadata={"in_force_on_date": True, "snapshot_id": "snap-1"},
    )
    resolver = CkbLegalReferenceResolver(FakeLocalAdapter(hit=hit))

    result = resolver.resolve_norm_reference(_norm_ref(as_of_date=None))

    assert result.status == LegalResolutionStatus.EDITION_UNVERIFIED
    assert "as_of_not_provided" in result.reference.limitations


def test_resolver_source_conflict_is_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "socket", NoNetworkSocket)
    hit = LegalProvisionHit(
        code="ГК",
        article="333",
        text="",
        source_status="source_conflict",
        consolidation_status="source_conflict",
        history_available=False,
        limitations=["conflict_detected"],
        metadata={},
    )
    resolver = CkbLegalReferenceResolver(FakeLocalAdapter(hit=hit))

    result = resolver.resolve_norm_reference(_norm_ref(as_of_date=date(2026, 1, 1)))

    assert result.status == LegalResolutionStatus.SOURCE_CONFLICT
    assert result.reference.is_fail_closed is True


def test_no_network_and_local_adapter_only(monkeypatch: pytest.MonkeyPatch) -> None:
    # Any socket connect would fail the test.
    monkeypatch.setattr(socket, "socket", NoNetworkSocket)

    adapter = FakeLocalAdapter(hit=None)
    resolver = CkbLegalReferenceResolver(adapter)
    result = resolver.resolve_norm_reference(_norm_ref(as_of_date=date(2026, 1, 1)))

    assert result.query_mode == "local_only"
    assert adapter.calls is not None and len(adapter.calls) == 1


def test_practice_cannot_be_treated_as_verified_law() -> None:
    ref = _practice_ref()
    assert ref.is_verified_law is False
    assert_practice_not_verified_law(ref)

    # A practice reference cannot be passed as a norm resolution target.
    resolver = CkbLegalReferenceResolver(FakeLocalAdapter(hit=None))
    with pytest.raises(ValueError):
        # type mismatch guarded at runtime by resolver
        resolver.resolve_norm_reference(ref)  # type: ignore[arg-type]


def test_practice_link_kept_separate_and_case_scoped() -> None:
    practice = _practice_ref(case_id=CASE_A)
    link = _link(
        reference_kind=ReferenceKind.COURT_PRACTICE,
        reference_id=REF_PRACTICE,
        relation=LinkRelation.CONTEXT_ONLY,
    )
    validate_case_scoped_link(link=link, reference=practice, expected_case_id=CASE_A)

    # Cross-case practice link is rejected.
    with pytest.raises(ValueError):
        validate_case_scoped_link(link=link, reference=_practice_ref(case_id=CASE_B))


def test_model_inference_cannot_become_fact_or_court_finding() -> None:
    with pytest.raises(ValueError, match="model inference"):
        _link(
            from_type=LinkFromType.MODEL_INFERENCE,
            actor_role=ActorRole.SYSTEM,
            epistemic_status=EpistemicStatus.FOUND_BY_COURT,
            relation=LinkRelation.CANDIDATE_RELEVANCE,
        )

    with pytest.raises(ValueError, match="model_hypothesis"):
        _link(
            from_type=LinkFromType.MODEL_INFERENCE,
            actor_role=ActorRole.SYSTEM,
            epistemic_status=EpistemicStatus.ASSERTED,
            relation=LinkRelation.CANDIDATE_RELEVANCE,
        )

    # Allowed: explicit model hypothesis.
    ok = _link(
        from_type=LinkFromType.MODEL_INFERENCE,
        actor_role=ActorRole.SYSTEM,
        epistemic_status=EpistemicStatus.MODEL_HYPOTHESIS,
        relation=LinkRelation.CANDIDATE_RELEVANCE,
    )
    assert ok.epistemic_status == EpistemicStatus.MODEL_HYPOTHESIS

    with pytest.raises(ValueError):
        validate_assertion_context(
            from_type=LinkFromType.MODEL_INFERENCE,
            actor_role=ActorRole.SYSTEM,
            epistemic_status=EpistemicStatus.FOUND_BY_COURT,
        )


def test_applicability_relation_is_blocked_in_conservative_mode() -> None:
    # Relation is not in the allowed enum at all (conservative by construction).
    with pytest.raises(ValueError):
        _link(relation="applies")

