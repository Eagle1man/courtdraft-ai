"""Tests for deterministic Case Analysis Package (UCR) builder."""

from __future__ import annotations

from app.services.case_analysis_package import (
    PACKAGE_SCHEMA_VERSION,
    SECTION_ORDER,
    build_case_analysis_package,
    from_dict,
    package_to_dict,
    validate_package,
)


def _case_meta(case_id: str = "case-1") -> dict[str, object]:
    return {"case_id": case_id, "case_type": "civil", "court": "Demo Court"}


def _doc(doc_id: str = "doc-1", case_id: str = "case-1") -> dict[str, object]:
    return {
        "document_id": doc_id,
        "case_id": case_id,
        "filename": f"{doc_id}.pdf",
        "document_type": "contract",
    }


def _evidence(
    evidence_id: str = "ev-1",
    case_id: str = "case-1",
    document_id: str = "doc-1",
    *,
    status: str = "extracted",
) -> dict[str, object]:
    return {
        "evidence_id": evidence_id,
        "case_id": case_id,
        "document_id": document_id,
        "page_number": 1,
        "char_start": 0,
        "char_end": 10,
        "quote": "paid 1000",
        "text_hash": "hash-1",
        "status": status,
    }


def _fact(
    fact_id: str = "fact-1",
    case_id: str = "case-1",
    evidence_ids: list[str] | None = None,
    *,
    status: str = "extracted",
) -> dict[str, object]:
    return {
        "fact_id": fact_id,
        "case_id": case_id,
        "fact_type": "payment",
        "normalized_statement": "Payment was made",
        "evidence_ids": evidence_ids if evidence_ids is not None else ["ev-1"],
        "status": status,
    }


def test_build_minimal_package() -> None:
    pkg = build_case_analysis_package(
        case_meta=_case_meta(),
        documents=[_doc()],
        evidence=[_evidence()],
        facts=[_fact()],
        version=1,
    )

    assert pkg.case_id == "case-1"
    assert pkg.version == 1
    assert pkg.schema_version == PACKAGE_SCHEMA_VERSION
    assert tuple(pkg.sections.keys()) == SECTION_ORDER
    assert pkg.section("documents").count == 1
    assert pkg.section("evidence").count == 1
    assert pkg.section("facts").count == 1
    assert pkg.section("events").count == 0

    validation = validate_package(pkg)
    assert validation.ok is True
    assert validation.errors == []
    assert validation.missing_ids == []


def test_empty_sections_are_present_and_valid() -> None:
    pkg = build_case_analysis_package(case_meta=_case_meta(), version=1)

    assert tuple(pkg.sections.keys()) == SECTION_ORDER
    for name in SECTION_ORDER:
        assert pkg.section(name).count == 0
        assert pkg.section(name).items == []

    validation = validate_package(pkg)
    assert validation.ok is True


def test_missing_id_is_reported() -> None:
    pkg = build_case_analysis_package(
        case_meta=_case_meta(),
        facts=[
            {
                "case_id": "case-1",
                "fact_type": "payment",
                "normalized_statement": "No id fact",
                "evidence_ids": ["ev-1"],
            }
        ],
        evidence=[_evidence()],
    )

    validation = validate_package(pkg)

    assert validation.ok is False
    assert any("missing primary id" in err for err in validation.errors)
    assert any("missing required field: fact_id" in err for err in validation.errors)


def test_missing_reference_id_is_reported() -> None:
    pkg = build_case_analysis_package(
        case_meta=_case_meta(),
        facts=[_fact(evidence_ids=["ev-missing"])],
        evidence=[_evidence(evidence_id="ev-1")],
    )

    validation = validate_package(pkg)

    assert validation.ok is False
    assert validation.missing_ids
    assert any("unresolved reference evidence_ids=ev-missing" in err for err in validation.errors)


def test_cross_case_record_is_reported() -> None:
    pkg = build_case_analysis_package(
        case_meta=_case_meta(case_id="case-1"),
        documents=[_doc(doc_id="doc-1", case_id="case-2")],
    )

    validation = validate_package(pkg)

    assert validation.ok is False
    assert validation.cross_case_ids
    assert any("case_id mismatch" in err for err in validation.errors)


def test_versioning_is_preserved_and_validated() -> None:
    pkg_v1 = build_case_analysis_package(case_meta=_case_meta(), version=1)
    pkg_v2 = build_case_analysis_package(case_meta=_case_meta(), version=2)

    assert pkg_v1.version == 1
    assert pkg_v2.version == 2
    assert validate_package(pkg_v1).ok is True
    assert validate_package(pkg_v2).ok is True

    bad = build_case_analysis_package(case_meta=_case_meta(), version=1)
    bad_dict = package_to_dict(bad)
    bad_dict["version"] = 0
    bad_pkg = from_dict(bad_dict)
    validation = validate_package(bad_pkg)

    assert validation.ok is False
    assert any("version must be a positive integer" in err for err in validation.errors)

def test_deterministic_build_and_serialization() -> None:
    docs_a = [_doc("doc-2"), _doc("doc-1")]
    evidence_a = [_evidence("ev-2", document_id="doc-2"), _evidence("ev-1", document_id="doc-1")]
    facts_a = [
        _fact("fact-2", evidence_ids=["ev-2"]),
        _fact("fact-1", evidence_ids=["ev-1"]),
    ]

    docs_b = list(reversed(docs_a))
    evidence_b = list(reversed(evidence_a))
    facts_b = list(reversed(facts_a))

    pkg_a = build_case_analysis_package(
        case_meta=_case_meta(),
        documents=docs_a,
        evidence=evidence_a,
        facts=facts_a,
        version=3,
    )
    pkg_b = build_case_analysis_package(
        case_meta=_case_meta(),
        documents=docs_b,
        evidence=evidence_b,
        facts=facts_b,
        version=3,
    )

    dict_a = package_to_dict(pkg_a)
    dict_b = package_to_dict(pkg_b)

    assert dict_a == dict_b
    assert [item["document_id"] for item in dict_a["sections"]["documents"]["items"]] == ["doc-1", "doc-2"]
    assert [item["evidence_id"] for item in dict_a["sections"]["evidence"]["items"]] == ["ev-1", "ev-2"]
    assert [item["fact_id"] for item in dict_a["sections"]["facts"]["items"]] == ["fact-1", "fact-2"]


def test_package_roundtrip_from_dict() -> None:
    pkg = build_case_analysis_package(
        case_meta=_case_meta(),
        documents=[_doc()],
        evidence=[_evidence()],
        facts=[_fact()],
        claims=[
            {
                "claim_id": "claim-1",
                "case_id": "case-1",
                "text": "Payment confirmed",
                "support_status": "SUPPORTED",
                "verification_status": "VERIFIED",
                "fact_ids": ["fact-1"],
                "evidence_ids": ["ev-1"],
            }
        ],
        version=2,
    )

    payload = package_to_dict(pkg)
    restored = from_dict(payload)

    assert restored.case_id == pkg.case_id
    assert restored.version == pkg.version
    assert restored.schema_version == pkg.schema_version
    assert package_to_dict(restored) == payload
    assert validate_package(restored).ok is True


def test_provenance_verified_evidence_requires_quote_and_document() -> None:
    bad_evidence = {
        "evidence_id": "ev-bad",
        "case_id": "case-1",
        "page_number": 2,
        "status": "source_verified",
        "text_hash": "h",
        # missing quote and document_id/manifest_id
    }
    pkg = build_case_analysis_package(case_meta=_case_meta(), evidence=[bad_evidence])

    validation = validate_package(pkg)

    assert validation.ok is False
    assert any("verified status requires quote" in err for err in validation.errors)
    assert any("verified status requires document_id/manifest_id" in err for err in validation.errors)
    assert validation.provenance_issues


def test_claim_without_sources_is_invalid_unless_unverifiable() -> None:
    bad_claim = {
        "claim_id": "claim-1",
        "case_id": "case-1",
        "text": "Unsupported claim",
        "support_status": "SUPPORTED",
        "verification_status": "PENDING",
    }
    pkg = build_case_analysis_package(case_meta=_case_meta(), claims=[bad_claim])

    validation = validate_package(pkg)

    assert validation.ok is False
    assert any("cannot be SUPPORTED without source refs" in err for err in validation.errors)

    unverifiable_claim = {
        "claim_id": "claim-2",
        "case_id": "case-1",
        "text": "Needs review",
        "support_status": "UNVERIFIABLE",
        "verification_status": "REVIEW_REQUIRED",
    }
    pkg2 = build_case_analysis_package(case_meta=_case_meta(), claims=[unverifiable_claim])
    validation2 = validate_package(pkg2)
    assert validation2.ok is True
