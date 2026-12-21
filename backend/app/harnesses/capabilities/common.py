"""Helpers for Phase 2 capability wrappers."""

from __future__ import annotations

from typing import Any

from app.harnesses.contracts import (
    CapabilityInput,
    CapabilityResult,
    CapabilityStatus,
    EvidenceRef,
    ValidationResult,
    ValidationStatus,
    sha256_text,
)


def ok_validation() -> ValidationResult:
    return ValidationResult(status=ValidationStatus.OK)


def invalid_validation(message: str) -> ValidationResult:
    return ValidationResult(status=ValidationStatus.INVALID, errors=[message])


def require_case_id(payload: CapabilityInput) -> ValidationResult:
    if not (payload.case_id or "").strip():
        return invalid_validation("case_id is required")
    return ok_validation()


def span_to_evidence_ref(span: dict[str, Any], *, ref_id: str | None = None) -> EvidenceRef | None:
    document_id = str(span.get("document_id") or span.get("manifest_id") or "")
    page = span.get("page_number") or span.get("page")
    span_start = span.get("char_start")
    span_end = span.get("char_end")
    if not document_id or (page is None and (span_start is None or span_end is None)):
        return None
    quote = str(span.get("quote") or span.get("text") or "")
    quote_hash = str(span.get("text_hash") or "") or None
    if quote_hash and not quote_hash.startswith("sha256:"):
        quote_hash = "sha256:" + quote_hash
    if not quote_hash and quote:
        quote_hash = sha256_text(quote)
    if not quote_hash and not quote:
        return None
    metadata = {
        "span_id": span.get("span_id"),
        "evidence_span_id": span.get("evidence_span_id"),
        "manifest_id": span.get("manifest_id"),
        "source": span.get("source"),
        "status": span.get("status"),
    }
    if ref_id is not None:
        metadata["ref_id"] = ref_id
    metadata = {k: v for k, v in metadata.items() if v is not None}
    return EvidenceRef(
        document_id=document_id,
        page=page if page is not None else None,
        page_label=str(span.get("page_label")) if span.get("page_label") is not None else None,
        span_start=span_start if span_start is not None else None,
        span_end=span_end if span_end is not None else None,
        quote_hash=quote_hash,
        quote=quote or None,
        manifest_id=str(span.get("manifest_id")) if span.get("manifest_id") else None,
        metadata=metadata,
    )


def result(
    *,
    capability_id: str,
    capability_version: str,
    status: CapabilityStatus,
    data: dict[str, Any] | None = None,
    evidence_refs: list[EvidenceRef] | None = None,
    warnings: list[str] | None = None,
    uncertainties: list[str] | None = None,
    state_updates: dict[str, Any] | None = None,
    metrics: dict[str, Any] | None = None,
) -> CapabilityResult:
    return CapabilityResult(
        status=status,
        data=data or {},
        evidence_refs=evidence_refs or [],
        warnings=list(warnings or []),
        uncertainties=list(uncertainties or []),
        capability_id=capability_id,
        capability_version=capability_version,
        state_updates=state_updates or {},
        metrics=metrics or {},
    )
