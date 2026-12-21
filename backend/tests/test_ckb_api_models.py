"""Тесты Pydantic-схем CKB API (контрактный слой, без runtime wiring)."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.schemas.ckb import (
    BuildRequest,
    BuildStatus,
    CkbBuildMode,
    CkbBuildStatus,
    CkbBuildStatusOut,
    CkbCaseStatusOut,
    CkbErrorOut,
    CkbEvidenceCandidateItemOut,
    CkbEvidencePackCandidateOut,
    CkbMode,
    CkbPreviewOut,
    CkbPreviewPageOut,
    CkbPublicationStatus,
    CkbQueryRequest,
    CkbQueryResponseOut,
    CkbRecordType,
    CkbSourceRefOut,
    EvidencePackCandidate,
    PreviewResponse,
    QueryRequest,
    QueryResponse,
)

CASE_ID = UUID("9d2d4f7e-2d8d-4ab0-9e1d-8e2f0d4f0abc")
OTHER_CASE_ID = UUID("00000000-0000-0000-0000-000000000999")
JOB_ID = UUID("5f6a5b8e-6c4b-4f19-9d2a-3b5fd0a9f111")
SNAPSHOT_ID = UUID("7b2d4f7e-0000-4ab0-9e1d-8e2f0d4f0def")
DOC_ID = UUID("0a2d4f7e-0000-4ab0-9e1d-8e2f0d4f0ccc")
SPAN_ID = UUID("2a2d4f7e-0000-4ab0-9e1d-8e2f0d4f0eee")
NOW = datetime(2026, 6, 12, 10, 0, tzinfo=UTC)


def _source_ref(*, case_id: UUID = CASE_ID, snapshot_id: UUID = SNAPSHOT_ID) -> dict[str, object]:
    return {
        "case_id": case_id,
        "snapshot_id": snapshot_id,
        "document_id": DOC_ID,
        "source_span_id": SPAN_ID,
        "page_no": 2,
        "paragraph_no": 3,
        "char_start": 10,
        "char_end": 20,
        "anchor_validation_status": "verified",
    }


def _citation(*, case_id: UUID = CASE_ID, snapshot_id: UUID = SNAPSHOT_ID) -> dict[str, object]:
    return {
        "citation_id": "c1",
        "source": _source_ref(case_id=case_id, snapshot_id=snapshot_id),
        "quote": "Короткая проверенная цитата.",
        "quote_sha256": "a" * 64,
    }


def test_task_name_aliases_are_available() -> None:
    assert BuildRequest is not None
    assert BuildStatus is CkbBuildStatus
    assert QueryRequest is CkbQueryRequest
    assert QueryResponse is CkbQueryResponseOut
    assert PreviewResponse is CkbPreviewOut
    assert EvidencePackCandidate is CkbEvidencePackCandidateOut


def test_build_status_enum_compatible_with_db_values() -> None:
    assert CkbBuildStatus.QUEUED.value == "queued"
    assert CkbBuildStatus.RUNNING.value == "running"
    assert CkbBuildStatus.VALIDATING.value == "validating"
    assert CkbBuildStatus.PUBLISHED.value == "published"
    assert CkbBuildStatus.FAILED.value == "failed"
    assert CkbBuildStatus.ROLLED_BACK.value == "rolled_back"
    assert CkbBuildStatus.PARTIAL.value == "partial"
    assert {item.value for item in CkbBuildStatus} == {
        "queued",
        "running",
        "validating",
        "published",
        "failed",
        "rolled_back",
        "partial",
    }


def test_publication_status_enum_compatible_with_db_values() -> None:
    assert {item.value for item in CkbPublicationStatus} == {
        "none",
        "staged",
        "validated",
        "published",
        "rolled_back",
        "superseded",
    }


def test_mode_enum_has_no_active() -> None:
    assert {item.value for item in CkbMode} == {
        "off",
        "build_only",
        "shadow",
        "manual_preview",
    }
    with pytest.raises(ValueError):
        CkbMode("active")


def test_build_request_valid_payload() -> None:
    req = BuildRequest.model_validate(
        {
            "mode": "incremental",
            "force": False,
            "publish": False,
            "source_document_ids": [str(DOC_ID)],
            "max_documents": 100,
            "dry_run": True,
            "idempotency_key": "ckb-build-001",
        }
    )

    assert req.mode is CkbBuildMode.incremental
    assert req.max_documents == 100
    assert req.source_document_ids == [DOC_ID]


def test_build_request_rejects_invalid_mode_and_limits() -> None:
    with pytest.raises(ValidationError):
        BuildRequest.model_validate({"mode": "active"})

    with pytest.raises(ValidationError):
        BuildRequest.model_validate({"max_documents": 0})

    with pytest.raises(ValidationError):
        BuildRequest.model_validate({"max_documents": 501})

    with pytest.raises(ValidationError):
        BuildRequest.model_validate({"source_document_ids": [str(DOC_ID), str(DOC_ID)]})


def test_build_request_forbids_extra_fields() -> None:
    with pytest.raises(ValidationError):
        BuildRequest.model_validate({"mode": "full", "unexpected": True})


def test_error_shape_is_bounded_and_safe() -> None:
    err = CkbErrorOut.model_validate(
        {
            "code": "SNAPSHOT_NOT_PUBLISHED",
            "message": "Снапшот не опубликован.",
            "case_id": str(CASE_ID),
            "job_id": str(JOB_ID),
            "snapshot_id": None,
            "details": {"mode": "shadow", "top_k": 10, "retry": False},
        }
    )

    payload = err.model_dump()
    assert payload["code"] == "SNAPSHOT_NOT_PUBLISHED"
    assert payload["details"]["mode"] == "shadow"
    assert "stacktrace" not in payload
    assert "traceback" not in payload


def test_error_rejects_raw_long_message_and_details() -> None:
    with pytest.raises(ValidationError):
        CkbErrorOut.model_validate({"code": "INTERNAL_ERROR", "message": "x" * 501})

    with pytest.raises(ValidationError):
        CkbErrorOut.model_validate(
            {
                "code": "INVALID_REQUEST",
                "message": "bad",
                "details": {"doc": "y" * 201},
            }
        )

    with pytest.raises(ValidationError):
        CkbErrorOut.model_validate(
            {
                "code": "INVALID_REQUEST",
                "message": "bad",
                "details": {f"k{i}": i for i in range(21)},
            }
        )


def test_build_status_requires_case_and_job_ids() -> None:
    status = CkbBuildStatusOut.model_validate(
        {
            "job_id": str(JOB_ID),
            "case_id": str(CASE_ID),
            "status": "validating",
            "stage": "validating",
            "progress": 90,
            "created_at": NOW.isoformat(),
            "requested_mode": "incremental",
            "effective_mode": "shadow",
            "publication_status": "staged",
            "stats": {"documents_seen": 1, "documents_indexed": 1},
        }
    )

    assert status.case_id == CASE_ID
    assert status.status is CkbBuildStatus.VALIDATING
    assert status.publication_status is CkbPublicationStatus.staged

    with pytest.raises(ValidationError):
        CkbBuildStatusOut.model_validate(
            {
                "job_id": str(JOB_ID),
                "status": "queued",
                "created_at": NOW.isoformat(),
                "requested_mode": "full",
                "effective_mode": "build_only",
            }
        )


def test_build_status_rejects_mismatched_error_scope() -> None:
    with pytest.raises(ValidationError):
        CkbBuildStatusOut.model_validate(
            {
                "job_id": str(JOB_ID),
                "case_id": str(CASE_ID),
                "status": "failed",
                "created_at": NOW.isoformat(),
                "requested_mode": "full",
                "effective_mode": "build_only",
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": "Ошибка",
                    "case_id": str(OTHER_CASE_ID),
                },
            }
        )


def test_case_status_requires_case_id_and_validates_nested_scope() -> None:
    out = CkbCaseStatusOut.model_validate(
        {
            "case_id": str(CASE_ID),
            "feature_enabled": True,
            "mode": "manual_preview",
            "current_snapshot_status": "published",
            "stale": False,
        }
    )
    assert out.mode is CkbMode.manual_preview

    with pytest.raises(ValidationError):
        CkbCaseStatusOut.model_validate({"feature_enabled": True, "mode": "off"})

    with pytest.raises(ValidationError):
        CkbCaseStatusOut.model_validate(
            {
                "case_id": str(CASE_ID),
                "feature_enabled": True,
                "mode": "shadow",
                "latest_job": {
                    "job_id": str(JOB_ID),
                    "case_id": str(OTHER_CASE_ID),
                    "status": "queued",
                    "created_at": NOW.isoformat(),
                    "requested_mode": "full",
                    "effective_mode": "shadow",
                },
            }
        )


def test_query_request_validation_and_bounds() -> None:
    req = CkbQueryRequest.model_validate({"query": "  срок оплаты  ", "top_k": 5})
    assert req.query == "срок оплаты"
    assert req.top_k == 5

    with pytest.raises(ValidationError):
        CkbQueryRequest.model_validate({"query": "   ", "top_k": 5})

    with pytest.raises(ValidationError):
        CkbQueryRequest.model_validate({"query": "ok", "top_k": 0})

    with pytest.raises(ValidationError):
        CkbQueryRequest.model_validate({"query": "ok", "top_k": 51})

    with pytest.raises(ValidationError):
        CkbQueryRequest.model_validate({"query": "x" * 4001, "top_k": 1})


def test_query_response_valid_payload_and_case_scope() -> None:
    resp = CkbQueryResponseOut.model_validate(
        {
            "case_id": str(CASE_ID),
            "query_id": str(UUID("1f2d4f7e-3333-4ab0-9e1d-8e2f0d4f0222")),
            "snapshot_id": str(SNAPSHOT_ID),
            "mode": "shadow",
            "items": [
                {
                    "rank": 1,
                    "score": 0.9,
                    "record_type": "assertion",
                    "record_id": str(UUID("a12d4f7e-0000-4ab0-9e1d-8e2f0d4f0bbb")),
                    "text": "Ответчик оплатил долг.",
                    "citations": [_citation()],
                    "verification_status": "verified",
                    "review_status": "pending",
                    "truth_status": "UNDETERMINED",
                }
            ],
            "warnings": [],
        }
    )

    assert resp.items[0].record_type is CkbRecordType.assertion
    assert resp.items[0].citations[0].source.case_id == CASE_ID

    with pytest.raises(ValidationError):
        CkbQueryResponseOut.model_validate(
            {
                "case_id": str(CASE_ID),
                "query_id": str(UUID("1f2d4f7e-3333-4ab0-9e1d-8e2f0d4f0222")),
                "snapshot_id": str(SNAPSHOT_ID),
                "mode": "shadow",
                "items": [
                    {
                        "rank": 1,
                        "record_type": "assertion",
                        "record_id": "x",
                        "text": "bad",
                        "citations": [_citation(case_id=OTHER_CASE_ID)],
                    }
                ],
            }
        )


def test_query_response_rejects_mismatched_snapshot_scope() -> None:
    with pytest.raises(ValidationError):
        CkbQueryResponseOut.model_validate(
            {
                "case_id": str(CASE_ID),
                "query_id": str(UUID("1f2d4f7e-3333-4ab0-9e1d-8e2f0d4f0222")),
                "snapshot_id": str(SNAPSHOT_ID),
                "mode": "shadow",
                "items": [
                    {
                        "rank": 1,
                        "record_type": "assertion",
                        "record_id": "x",
                        "text": "bad",
                        "citations": [
                            _citation(snapshot_id=UUID("00000000-0000-0000-0000-000000000777"))
                        ],
                    }
                ],
            }
        )


def test_preview_response_valid_and_rejects_staging_path() -> None:
    preview = CkbPreviewOut.model_validate(
        {
            "case_id": str(CASE_ID),
            "snapshot_id": str(SNAPSHOT_ID),
            "publication_status": "published",
            "pages": [
                {
                    "page_id": "index",
                    "title": "Index",
                    "path": "wiki/index.md",
                    "checksum_sha256": "b" * 64,
                }
            ],
            "rendered_at": NOW.isoformat(),
        }
    )

    assert preview.publication_status is CkbPublicationStatus.published

    with pytest.raises(ValidationError):
        CkbPreviewPageOut.model_validate(
            {"page_id": "x", "title": "X", "path": ".staging/wiki/index.md"}
        )

    with pytest.raises(ValidationError):
        CkbPreviewPageOut.model_validate(
            {"page_id": "x", "title": "X", "path": "../secrets.md"}
        )

    with pytest.raises(ValidationError):
        CkbPreviewOut.model_validate(
            {
                "case_id": str(CASE_ID),
                "snapshot_id": str(SNAPSHOT_ID),
                "publication_status": "published",
                "pages": [{"page_id": "x", "title": "X", "path": "wiki/index.md"}] * 501,
            }
        )


def test_evidence_pack_candidate_is_shadow_only_and_scoped() -> None:
    candidate = CkbEvidencePackCandidateOut.model_validate(
        {
            "case_id": str(CASE_ID),
            "snapshot_id": str(SNAPSHOT_ID),
            "generated_at": NOW.isoformat(),
            "candidate_evidence_pack": {"items": []},
            "candidate_context": {"summary": "ok"},
            "diagnostics": {"items": 0},
        }
    )

    assert candidate.source == "ckb_shadow"
    assert candidate.production_eligible is False
    assert candidate.adapter == "ckb_shadow_v1"

    with pytest.raises(ValidationError):
        CkbEvidencePackCandidateOut.model_validate(
            {
                "case_id": str(CASE_ID),
                "snapshot_id": str(SNAPSHOT_ID),
                "generated_at": NOW.isoformat(),
                "source": "production",
                "production_eligible": False,
            }
        )

    with pytest.raises(ValidationError):
        CkbEvidencePackCandidateOut.model_validate(
            {
                "case_id": str(CASE_ID),
                "snapshot_id": str(SNAPSHOT_ID),
                "generated_at": NOW.isoformat(),
                "source": "ckb_shadow",
                "production_eligible": True,
            }
        )


def test_evidence_candidate_item_bounds() -> None:
    item = CkbEvidenceCandidateItemOut.model_validate(
        {
            "candidate_id": "cand-1",
            "fact_text": "Факт",
            "source": _source_ref(),
            "citations": [_citation()],
            "mapping_confidence": 0.5,
        }
    )
    assert item.mapping_confidence == 0.5

    with pytest.raises(ValidationError):
        CkbEvidenceCandidateItemOut.model_validate(
            {
                "candidate_id": "cand-1",
                "fact_text": "Факт",
                "source": _source_ref(),
                "mapping_confidence": 1.5,
            }
        )


def test_source_ref_rejects_invalid_char_span() -> None:
    with pytest.raises(ValidationError):
        CkbSourceRefOut.model_validate(
            {
                "case_id": str(CASE_ID),
                "snapshot_id": str(SNAPSHOT_ID),
                "document_id": str(DOC_ID),
                "char_start": 10,
                "char_end": 2,
            }
        )


def test_query_response_requires_case_id() -> None:
    with pytest.raises(ValidationError):
        CkbQueryResponseOut.model_validate(
            {
                "query_id": str(UUID("1f2d4f7e-3333-4ab0-9e1d-8e2f0d4f0222")),
                "snapshot_id": str(SNAPSHOT_ID),
                "mode": "shadow",
                "items": [],
            }
        )
