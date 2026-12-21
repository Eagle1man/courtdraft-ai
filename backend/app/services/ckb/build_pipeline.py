"""Deterministic CKB build pipeline (BUILD_ONLY vertical slice).

Read-only over legacy case data; writes only CKB tables.
No LLM, no production draft/RAG/API wiring.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ckb import (
    CkbAssertion,
    CkbAssertionEvidenceLink,
    CkbBuildMode,
    CkbBuildRun,
    CkbBuildStatus,
    CkbCanonicalText,
    CkbDocumentVersion,
    CkbDocumentVersionStatus,
    CkbEvent,
    CkbEventMention,
    CkbLegacyMapping,
    CkbSourceSpan,
)
from app.models.entities import (
    CaseContradiction,
    CaseDocument,
    CaseEvent,
    CaseEventMention,
    CaseEvidenceSpan,
    CaseFact,
    CaseFactEvidenceLink,
    DocumentPage,
    DocumentSpan,
)
from app.services.ckb.canonical_text import (
    build_canonical_text,
    build_input_fingerprint,
    sha256_text,
)
from app.services.ckb.consolidator import consolidate_case
from app.services.ckb.gap_resolver import resolve_gaps_for_build
from app.services.ckb.source_verifier import SourceSpanVerificationInput, verify_source_span

PIPELINE_VERSION = "ckb_build_pipeline_v1"
PARSER_VERSION = "ckb_legacy_projection_v1"
NORMALIZATION_WRAPPER_VERSION = "ckb_projection_wrapper_v1"


class ExtractionAdapter(Protocol):
    """Future LLM extraction interface (no runtime implementation in this slice)."""

    name: str

    async def extract(self, *, case_id: uuid.UUID, canonical_text: str) -> dict[str, Any]:
        """Return structured extraction candidates; must not emit authoritative quotes."""
        ...


@dataclass(slots=True)
class BuildCounters:
    documents_seen: int = 0
    versions_created: int = 0
    versions_reused: int = 0
    canonical_texts_created: int = 0
    canonical_texts_reused: int = 0
    source_spans_created: int = 0
    source_spans_reused: int = 0
    assertions_created: int = 0
    assertions_reused: int = 0
    assertion_links_created: int = 0
    events_created: int = 0
    events_reused: int = 0
    event_mentions_created: int = 0
    event_mentions_reused: int = 0
    legacy_mappings_created: int = 0
    questions_created: int = 0
    identity_decisions_created: int = 0

    def as_dict(self) -> dict[str, int]:
        return asdict(self)


@dataclass(slots=True)
class BuildPipelineResult:
    case_id: uuid.UUID
    build_run_id: uuid.UUID
    idempotency_key: str
    input_snapshot_hash: str
    reused_existing_build: bool
    counters: BuildCounters = field(default_factory=BuildCounters)
    warnings: list[str] = field(default_factory=list)


def _uuid5(namespace: str, value: str) -> uuid.UUID:
    return uuid.uuid5(uuid.UUID("9cf4f3dd-4f72-4ad4-95d6-6ab2f41e8d11"), f"{namespace}:{value}")


async def _get_existing_build(
    session: AsyncSession, *, case_id: uuid.UUID, idempotency_key: str
) -> CkbBuildRun | None:
    stmt = select(CkbBuildRun).where(
        CkbBuildRun.case_id == case_id,
        CkbBuildRun.idempotency_key == idempotency_key,
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def _load_case_snapshot(session: AsyncSession, case_id: uuid.UUID) -> dict[str, Any]:
    documents = list(
        (
            await session.execute(
                select(CaseDocument)
                .where(CaseDocument.case_id == case_id)
                .order_by(CaseDocument.created_at, CaseDocument.id)
            )
        )
        .scalars()
        .all()
    )
    pages = list(
        (
            await session.execute(
                select(DocumentPage)
                .where(DocumentPage.case_id == case_id)
                .order_by(DocumentPage.case_document_id, DocumentPage.page_number, DocumentPage.id)
            )
        )
        .scalars()
        .all()
    )
    doc_spans = list(
        (
            await session.execute(
                select(DocumentSpan)
                .where(DocumentSpan.case_id == case_id)
                .order_by(
                    DocumentSpan.case_document_id,
                    DocumentSpan.page_number,
                    DocumentSpan.char_start,
                    DocumentSpan.id,
                )
            )
        )
        .scalars()
        .all()
    )
    evidence_spans = list(
        (
            await session.execute(
                select(CaseEvidenceSpan)
                .where(CaseEvidenceSpan.case_id == case_id)
                .order_by(
                    CaseEvidenceSpan.document_id,
                    CaseEvidenceSpan.page_number,
                    CaseEvidenceSpan.char_start,
                    CaseEvidenceSpan.id,
                )
            )
        )
        .scalars()
        .all()
    )
    facts = list(
        (
            await session.execute(
                select(CaseFact)
                .where(CaseFact.case_id == case_id)
                .order_by(CaseFact.created_at, CaseFact.id)
            )
        )
        .scalars()
        .all()
    )
    fact_links = list(
        (
            await session.execute(
                select(CaseFactEvidenceLink)
                .where(CaseFactEvidenceLink.case_id == case_id)
                .order_by(CaseFactEvidenceLink.created_at, CaseFactEvidenceLink.id)
            )
        )
        .scalars()
        .all()
    )
    events = list(
        (
            await session.execute(
                select(CaseEvent)
                .where(CaseEvent.case_id == case_id)
                .order_by(CaseEvent.created_at, CaseEvent.id)
            )
        )
        .scalars()
        .all()
    )
    mentions = list(
        (
            await session.execute(
                select(CaseEventMention)
                .where(CaseEventMention.case_id == case_id)
                .order_by(CaseEventMention.created_at, CaseEventMention.id)
            )
        )
        .scalars()
        .all()
    )
    contradictions = list(
        (
            await session.execute(
                select(CaseContradiction)
                .where(CaseContradiction.case_id == case_id)
                .order_by(CaseContradiction.created_at, CaseContradiction.id)
            )
        )
        .scalars()
        .all()
    )
    return {
        "documents": documents,
        "pages": pages,
        "doc_spans": doc_spans,
        "evidence_spans": evidence_spans,
        "facts": facts,
        "fact_links": fact_links,
        "events": events,
        "mentions": mentions,
        "contradictions": contradictions,
    }


def _snapshot_fingerprint(case_id: uuid.UUID, snapshot: dict[str, Any]) -> str:
    documents: list[CaseDocument] = snapshot["documents"]
    pages: list[DocumentPage] = snapshot["pages"]
    doc_spans: list[DocumentSpan] = snapshot["doc_spans"]
    evidence_spans: list[CaseEvidenceSpan] = snapshot["evidence_spans"]
    facts: list[CaseFact] = snapshot["facts"]
    events: list[CaseEvent] = snapshot["events"]
    mentions: list[CaseEventMention] = snapshot["mentions"]
    contradictions: list[CaseContradiction] = snapshot["contradictions"]
    return build_input_fingerprint(
        {
            "case_id": str(case_id),
            "pipeline_version": PIPELINE_VERSION,
            "documents": [
                {
                    "id": str(d.id),
                    "sha256": d.sha256,
                    "updated_at": d.updated_at.isoformat() if d.updated_at else None,
                }
                for d in documents
            ],
            "pages": [
                {
                    "id": str(p.id),
                    "document_id": str(p.case_document_id),
                    "page_no": p.page_number,
                    "text_hash": p.text_hash,
                }
                for p in pages
            ],
            "doc_spans": [
                {
                    "id": str(s.id),
                    "document_id": str(s.case_document_id),
                    "page_no": s.page_number,
                    "char_start": s.char_start,
                    "char_end": s.char_end,
                    "text_hash": s.text_hash,
                }
                for s in doc_spans
            ],
            "evidence_spans": [
                {
                    "id": str(s.id),
                    "document_id": str(s.document_id),
                    "span_id": str(s.span_id) if s.span_id else None,
                    "page_no": s.page_number,
                    "char_start": s.char_start,
                    "char_end": s.char_end,
                    "text_hash": s.text_hash,
                    "status": s.status,
                }
                for s in evidence_spans
            ],
            "facts": [
                {
                    "id": str(f.id),
                    "fact_type": f.fact_type,
                    "status": f.status,
                    "updated_at": f.updated_at.isoformat() if f.updated_at else None,
                }
                for f in facts
            ],
            "events": [
                {
                    "id": str(e.id),
                    "event_type": e.event_type,
                    "status": e.status,
                    "updated_at": e.updated_at.isoformat() if e.updated_at else None,
                }
                for e in events
            ],
            "mentions": [
                {
                    "id": str(m.id),
                    "event_id": str(m.event_id) if m.event_id else None,
                    "status": m.status,
                    "updated_at": m.updated_at.isoformat() if m.updated_at else None,
                }
                for m in mentions
            ],
            "contradictions": [
                {
                    "id": str(c.id),
                    "status": c.status,
                    "updated_at": c.updated_at.isoformat() if c.updated_at else None,
                }
                for c in contradictions
            ],
        }
    )


async def _ensure_legacy_mapping(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    legacy_table: str,
    legacy_id: str,
    ckb_table: str,
    ckb_id: uuid.UUID,
    mapping_type: str,
    notes: str = "",
    counters: BuildCounters,
) -> None:
    stmt = select(CkbLegacyMapping).where(
        CkbLegacyMapping.case_id == case_id,
        CkbLegacyMapping.legacy_table == legacy_table,
        CkbLegacyMapping.legacy_id == legacy_id,
        CkbLegacyMapping.ckb_table == ckb_table,
        CkbLegacyMapping.ckb_id == ckb_id,
        CkbLegacyMapping.mapping_type == mapping_type,
    )
    existing = (await session.execute(stmt)).scalar_one_or_none()
    if existing is not None:
        return
    session.add(
        CkbLegacyMapping(
            case_id=case_id,
            legacy_table=legacy_table,
            legacy_id=legacy_id,
            ckb_table=ckb_table,
            ckb_id=ckb_id,
            mapping_type=mapping_type,
            notes=notes,
        )
    )
    await session.flush()
    counters.legacy_mappings_created += 1


async def _get_or_create_document_version(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    document: CaseDocument,
    pages: list[DocumentPage],
    build_input_fingerprint_value: str,
    counters: BuildCounters,
) -> tuple[CkbDocumentVersion, CkbCanonicalText, dict[int, dict[str, Any]]]:
    built = build_canonical_text(pages)
    source_text = "\n\n".join(
        (p.text or "") for p in sorted(pages, key=lambda p: (p.page_number, str(p.id)))
    )
    source_text_hash = sha256_text(source_text)
    stmt = select(CkbDocumentVersion).where(
        CkbDocumentVersion.case_id == case_id,
        CkbDocumentVersion.document_id == document.id,
        CkbDocumentVersion.source_text_hash == source_text_hash,
        CkbDocumentVersion.canonical_text_hash == built.canonical_text_hash,
        CkbDocumentVersion.normalization_version == built.normalization_version,
        CkbDocumentVersion.parser_version == PARSER_VERSION,
    )
    existing = (await session.execute(stmt)).scalar_one_or_none()
    if existing is not None:
        canonical = (
            await session.execute(
                select(CkbCanonicalText).where(
                    CkbCanonicalText.case_id == case_id,
                    CkbCanonicalText.document_version_id == existing.id,
                )
            )
        ).scalar_one_or_none()
        if canonical is None:
            canonical = CkbCanonicalText(
                case_id=case_id,
                document_version_id=existing.id,
                canonical_text_version=existing.canonical_text_version,
                normalization_version=existing.normalization_version,
                canonical_text=built.canonical_text,
                canonical_text_hash=built.canonical_text_hash,
                page_map_json=built.page_map,
            )
            session.add(canonical)
            await session.flush()
            counters.canonical_texts_created += 1
        else:
            counters.canonical_texts_reused += 1
        counters.versions_reused += 1
        raw_map = canonical.page_map_json or []
        entries = raw_map if isinstance(raw_map, list) else []
        page_map_by_no = {
            int(entry["page_no"]): dict(entry)
            for entry in entries
            if isinstance(entry, dict) and "page_no" in entry
        }
        return existing, canonical, page_map_by_no

    version = CkbDocumentVersion(
        case_id=case_id,
        document_id=document.id,
        source_text_hash=source_text_hash,
        canonical_text_hash=built.canonical_text_hash,
        canonical_text_version=built.canonical_text_version,
        parser_version=PARSER_VERSION,
        ocr_version=None,
        normalization_version=built.normalization_version,
        page_map_json=built.page_map,
        page_count=built.page_count,
        char_count=built.char_count,
        ingested_at=datetime.now(UTC),
        build_input_fingerprint=build_input_fingerprint_value,
        status=CkbDocumentVersionStatus.VERIFIED.value
        if built.page_count > 0
        else CkbDocumentVersionStatus.DRAFT.value,
    )
    session.add(version)
    await session.flush()
    counters.versions_created += 1

    canonical = CkbCanonicalText(
        case_id=case_id,
        document_version_id=version.id,
        canonical_text_version=built.canonical_text_version,
        normalization_version=built.normalization_version,
        canonical_text=built.canonical_text,
        canonical_text_hash=built.canonical_text_hash,
        page_map_json=built.page_map,
    )
    session.add(canonical)
    await session.flush()
    counters.canonical_texts_created += 1
    page_map_by_no = {int(entry["page_no"]): entry for entry in built.page_map}
    return version, canonical, page_map_by_no


def _resolve_legacy_span_payload(
    *,
    quote: str,
    page_no: int | None,
    char_start: int | None,
    char_end: int | None,
    canonical: CkbCanonicalText,
    page_map_by_no: dict[int, dict[str, Any]],
) -> SourceSpanVerificationInput:
    # Use stored offsets only; no text.find fallback.
    expected_hash = canonical.canonical_text_hash
    expected_version = canonical.canonical_text_version
    actual_hash = canonical.canonical_text_hash
    actual_version = canonical.canonical_text_version
    q = quote or ""
    q_hash = sha256_text(q)

    if char_start is None or char_end is None:
        # Fail closed: we do not guess offsets.
        return SourceSpanVerificationInput(
            canonical_text=canonical.canonical_text,
            char_start=None,
            char_end=None,
            quote_exact=q,
            quote_sha256=q_hash,
            expected_canonical_text_hash=expected_hash,
            actual_canonical_text_hash=actual_hash,
            expected_canonical_text_version=expected_version,
            actual_canonical_text_version=actual_version,
        )

    # Legacy offsets may be page-local; CaseEvidenceSpan may also be local.
    # Convert to canonical offsets only when they fit page bounds.
    if page_no is not None and page_no in page_map_by_no:
        page_entry = page_map_by_no[page_no]
        page_start = int(page_entry["page_start_offset"])
        page_end = int(page_entry["page_end_offset"])
        page_len = max(0, page_end - page_start)
        if 0 <= char_start <= page_len and 0 <= char_end <= page_len and char_end > char_start:
            abs_start = page_start + char_start
            abs_end = page_start + char_end
            return SourceSpanVerificationInput(
                canonical_text=canonical.canonical_text,
                char_start=abs_start,
                char_end=abs_end,
                quote_exact=q,
                quote_sha256=q_hash,
                expected_canonical_text_hash=expected_hash,
                actual_canonical_text_hash=actual_hash,
                expected_canonical_text_version=expected_version,
                actual_canonical_text_version=actual_version,
            )

    # Fallback: treat offsets as canonical-absolute only if they are valid in canonical range.
    return SourceSpanVerificationInput(
        canonical_text=canonical.canonical_text,
        char_start=char_start,
        char_end=char_end,
        quote_exact=q,
        quote_sha256=q_hash,
        expected_canonical_text_hash=expected_hash,
        actual_canonical_text_hash=actual_hash,
        expected_canonical_text_version=expected_version,
        actual_canonical_text_version=actual_version,
    )


async def _get_or_create_source_span_from_legacy(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    document_id: uuid.UUID,
    version: CkbDocumentVersion,
    canonical: CkbCanonicalText,
    page_map_by_no: dict[int, dict[str, Any]],
    legacy_table: str,
    legacy_id: str,
    page_no: int | None,
    char_start: int | None,
    char_end: int | None,
    quote: str,
    source_kind: str,
    locator_hash: str | None,
    extraction_method: str,
    counters: BuildCounters,
) -> CkbSourceSpan | None:
    # Idempotency by mapping first.
    mapping_stmt = select(CkbLegacyMapping).where(
        CkbLegacyMapping.case_id == case_id,
        CkbLegacyMapping.legacy_table == legacy_table,
        CkbLegacyMapping.legacy_id == legacy_id,
        CkbLegacyMapping.ckb_table == "ckb_source_spans",
        CkbLegacyMapping.mapping_type == "import",
    )
    existing_mapping = (await session.execute(mapping_stmt)).scalar_one_or_none()
    if existing_mapping is not None:
        existing_span = (
            await session.execute(
                select(CkbSourceSpan).where(
                    CkbSourceSpan.id == existing_mapping.ckb_id, CkbSourceSpan.case_id == case_id
                )
            )
        ).scalar_one_or_none()
        if existing_span is not None:
            counters.source_spans_reused += 1
            return existing_span

    payload = _resolve_legacy_span_payload(
        quote=quote,
        page_no=page_no,
        char_start=char_start,
        char_end=char_end,
        canonical=canonical,
        page_map_by_no=page_map_by_no,
    )
    verification = verify_source_span(payload)
    recomputed_quote = (
        verification.recomputed_quote_exact
        if verification.recomputed_quote_exact is not None
        else (quote or "")
    )
    recomputed_hash = (
        verification.recomputed_quote_sha256
        if verification.recomputed_quote_sha256 is not None
        else sha256_text(quote or "")
    )

    # Store canonical offsets only when verified; keep legacy offsets as provenance only.
    stored_start = payload.char_start if verification.status == "verified" else None
    stored_end = payload.char_end if verification.status == "verified" else None
    span = CkbSourceSpan(
        case_id=case_id,
        document_id=document_id,
        document_version_id=version.id,
        canonical_text_version=version.canonical_text_version,
        page_no=page_no,
        paragraph_no=None,
        char_start=stored_start,
        char_end=stored_end,
        quote_exact=recomputed_quote,
        quote_normalized=" ".join(recomputed_quote.split()),
        quote_sha256=recomputed_hash,
        bbox_json=None,
        locator_hash=locator_hash,
        anchor_confidence=verification.anchor_confidence,
        validation_status=verification.status,
        validator=verification.validator,
        validated_at=datetime.now(UTC),
        source_kind=source_kind,
    )
    # Legacy locator details are carried via mapping notes/provenance.
    session.add(span)
    await session.flush()
    counters.source_spans_created += 1
    await _ensure_legacy_mapping(
        session,
        case_id=case_id,
        legacy_table=legacy_table,
        legacy_id=legacy_id,
        ckb_table="ckb_source_spans",
        ckb_id=span.id,
        mapping_type="import",
        notes=f"validation={verification.status};reason={verification.reason};method={extraction_method}",
        counters=counters,
    )
    return span


async def _project_fact_to_assertion(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    fact: CaseFact,
    source_span_ids: list[uuid.UUID],
    counters: BuildCounters,
) -> CkbAssertion | None:
    mapping_stmt = select(CkbLegacyMapping).where(
        CkbLegacyMapping.case_id == case_id,
        CkbLegacyMapping.legacy_table == "case_facts",
        CkbLegacyMapping.legacy_id == str(fact.id),
        CkbLegacyMapping.ckb_table == "ckb_assertions",
        CkbLegacyMapping.mapping_type == "projection",
    )
    existing_mapping = (await session.execute(mapping_stmt)).scalar_one_or_none()
    if existing_mapping is not None:
        existing = (
            await session.execute(
                select(CkbAssertion).where(
                    CkbAssertion.id == existing_mapping.ckb_id, CkbAssertion.case_id == case_id
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            counters.assertions_reused += 1
            return existing

    normalized = fact.normalized_value or {}
    subject = str(fact.party_role or normalized.get("subject") or "unknown_subject")
    predicate = str(fact.fact_type or normalized.get("predicate") or "fact")
    obj_value = normalized.get("value")
    if obj_value is None and "object" in normalized:
        obj_value = normalized.get("object")
    obj = str(obj_value) if obj_value is not None else None

    assertion = CkbAssertion(
        case_id=case_id,
        subject=subject,
        subject_entity_id=None,
        predicate=predicate,
        object=obj,
        object_entity_id=None,
        assertion_type="DOCUMENT_STATEMENT",
        modality="asserted",
        polarity="positive",
        source_evidence_ids=[str(sid) for sid in source_span_ids],
        event_id=None,
        time_scope_json={"event_date": fact.event_date.isoformat()} if fact.event_date else None,
        valid_time=None,
        recorded_at=datetime.now(UTC),
        verification_status="verified" if source_span_ids else "unverified",
        truth_status="UNDETERMINED",
        review_status="pending",
        confidence=fact.confidence,
        supersedes_assertion_id=None,
        superseded_by_assertion_id=None,
        provenance_json={
            "projection": "case_fact_to_ckb_assertion_v1",
            "legacy_fact_id": str(fact.id),
            "legacy_source": fact.source,
            "legacy_status": fact.status,
        },
        created_by="system",
    )
    session.add(assertion)
    await session.flush()
    counters.assertions_created += 1

    for span_id in source_span_ids:
        link_stmt = select(CkbAssertionEvidenceLink).where(
            CkbAssertionEvidenceLink.case_id == case_id,
            CkbAssertionEvidenceLink.assertion_id == assertion.id,
            CkbAssertionEvidenceLink.source_span_id == span_id,
            CkbAssertionEvidenceLink.link_role == "supports",
        )
        existing_link = (await session.execute(link_stmt)).scalar_one_or_none()
        if existing_link is None:
            session.add(
                CkbAssertionEvidenceLink(
                    case_id=case_id,
                    assertion_id=assertion.id,
                    source_span_id=span_id,
                    link_role="supports",
                )
            )
            await session.flush()
            counters.assertion_links_created += 1

    await _ensure_legacy_mapping(
        session,
        case_id=case_id,
        legacy_table="case_facts",
        legacy_id=str(fact.id),
        ckb_table="ckb_assertions",
        ckb_id=assertion.id,
        mapping_type="projection",
        notes="deterministic projection; truth_status remains UNDETERMINED",
        counters=counters,
    )
    return assertion


async def _project_event(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    event: CaseEvent,
    counters: BuildCounters,
) -> CkbEvent:
    mapping_stmt = select(CkbLegacyMapping).where(
        CkbLegacyMapping.case_id == case_id,
        CkbLegacyMapping.legacy_table == "case_events",
        CkbLegacyMapping.legacy_id == str(event.id),
        CkbLegacyMapping.ckb_table == "ckb_events",
        CkbLegacyMapping.mapping_type == "projection",
    )
    existing_mapping = (await session.execute(mapping_stmt)).scalar_one_or_none()
    if existing_mapping is not None:
        existing = (
            await session.execute(
                select(CkbEvent).where(
                    CkbEvent.id == existing_mapping.ckb_id, CkbEvent.case_id == case_id
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            counters.events_reused += 1
            return existing

    row = CkbEvent(
        case_id=case_id,
        title=event.title or "",
        event_type=event.event_type or "",
        time_start=datetime.combine(event.primary_date_from, datetime.min.time(), tzinfo=UTC)
        if event.primary_date_from
        else (
            datetime.combine(event.primary_date, datetime.min.time(), tzinfo=UTC)
            if event.primary_date
            else None
        ),
        time_end=datetime.combine(event.primary_date_to, datetime.min.time(), tzinfo=UTC)
        if event.primary_date_to
        else None,
        time_precision="exact" if event.primary_date else "unknown",
        time_label=event.primary_date.isoformat() if event.primary_date else "",
        time_expression_raw="",
        status=event.status or "active",
        confidence=event.confidence,
        review_status="pending",
        lifecycle_status=event.status or "active",
        merged_into_event_id=None,
        supersedes_event_id=None,
        provenance_json={
            "projection": "case_event_to_ckb_event_v1",
            "legacy_event_id": str(event.id),
            "identity_key": event.identity_key,
            "identity_version": event.identity_version,
        },
    )
    session.add(row)
    await session.flush()
    counters.events_created += 1
    await _ensure_legacy_mapping(
        session,
        case_id=case_id,
        legacy_table="case_events",
        legacy_id=str(event.id),
        ckb_table="ckb_events",
        ckb_id=row.id,
        mapping_type="projection",
        notes="deterministic projection",
        counters=counters,
    )
    return row


async def _project_event_mention(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    mention: CaseEventMention,
    ckb_event_id: uuid.UUID | None,
    source_span_id: uuid.UUID | None,
    counters: BuildCounters,
) -> CkbEventMention:
    mapping_stmt = select(CkbLegacyMapping).where(
        CkbLegacyMapping.case_id == case_id,
        CkbLegacyMapping.legacy_table == "case_event_mentions",
        CkbLegacyMapping.legacy_id == str(mention.id),
        CkbLegacyMapping.ckb_table == "ckb_event_mentions",
        CkbLegacyMapping.mapping_type == "projection",
    )
    existing_mapping = (await session.execute(mapping_stmt)).scalar_one_or_none()
    if existing_mapping is not None:
        existing = (
            await session.execute(
                select(CkbEventMention).where(
                    CkbEventMention.id == existing_mapping.ckb_id,
                    CkbEventMention.case_id == case_id,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            counters.event_mentions_reused += 1
            return existing

    anchor_text = mention.quote_text or mention.mention_text or ""
    row = CkbEventMention(
        case_id=case_id,
        event_id=ckb_event_id,
        assertion_id=None,
        source_span_id=source_span_id,
        anchor_text=anchor_text,
        normalized_anchor_hash=sha256_text(" ".join(anchor_text.split()).lower()),
        time_start=datetime.combine(mention.factual_action_date, datetime.min.time(), tzinfo=UTC)
        if mention.factual_action_date
        else None,
        time_end=None,
        time_precision="exact" if mention.factual_action_date else "unknown",
        time_label=mention.factual_action_date.isoformat() if mention.factual_action_date else "",
        time_expression_raw="",
        confidence=mention.confidence,
        extraction_method=mention.extraction_method or "legacy_projection",
        status=mention.status or "active",
    )
    session.add(row)
    await session.flush()
    counters.event_mentions_created += 1
    await _ensure_legacy_mapping(
        session,
        case_id=case_id,
        legacy_table="case_event_mentions",
        legacy_id=str(mention.id),
        ckb_table="ckb_event_mentions",
        ckb_id=row.id,
        mapping_type="projection",
        notes="deterministic projection",
        counters=counters,
    )
    return row


async def run_ckb_build(
    session: AsyncSession,
    *,
    case_id: uuid.UUID,
    idempotency_key: str | None = None,
    mode: str = CkbBuildMode.BUILD_ONLY.value,
) -> BuildPipelineResult:
    """Run deterministic CKB projection build for a case.

    This is a local-only, read-only-over-legacy vertical slice. It projects
    existing verified/legacy case facts/events/spans into CKB tables.
    """
    snapshot = await _load_case_snapshot(session, case_id)
    counters = BuildCounters()
    counters.documents_seen = len(snapshot["documents"])
    input_snapshot_hash = _snapshot_fingerprint(case_id, snapshot)
    effective_idempotency_key = idempotency_key or f"ckb-build:{case_id}:{input_snapshot_hash}"

    existing = await _get_existing_build(
        session, case_id=case_id, idempotency_key=effective_idempotency_key
    )
    if existing is not None:
        return BuildPipelineResult(
            case_id=case_id,
            build_run_id=existing.id,
            idempotency_key=effective_idempotency_key,
            input_snapshot_hash=existing.input_snapshot_hash or input_snapshot_hash,
            reused_existing_build=True,
            counters=counters,
            warnings=["reused_existing_build"],
        )

    now = datetime.now(UTC)
    build_run = CkbBuildRun(
        case_id=case_id,
        run_id=uuid.uuid4(),
        status=CkbBuildStatus.RUNNING.value,
        mode=mode,
        started_at=now,
        finished_at=None,
        input_snapshot_hash=input_snapshot_hash,
        document_manifest_ids=[],
        document_version_ids=[],
        source_hashes_json={},
        component_versions_json={
            "pipeline": PIPELINE_VERSION,
            "parser": PARSER_VERSION,
            "normalization": NORMALIZATION_WRAPPER_VERSION,
            "projection": "deterministic_legacy_projection_v1",
        },
        renderer_version="",
        schema_version="ckb.v1",
        counters_json={},
        error_json=None,
        idempotency_key=effective_idempotency_key,
    )
    session.add(build_run)
    await session.flush()

    # Group pages/spans by document.
    pages_by_doc: dict[uuid.UUID, list[DocumentPage]] = {}
    for page in snapshot["pages"]:
        if page.case_document_id is not None:
            pages_by_doc.setdefault(page.case_document_id, []).append(page)

    doc_spans_by_doc: dict[uuid.UUID, list[DocumentSpan]] = {}
    for span in snapshot["doc_spans"]:
        if span.case_document_id is not None:
            doc_spans_by_doc.setdefault(span.case_document_id, []).append(span)

    evidence_spans_by_doc: dict[uuid.UUID, list[CaseEvidenceSpan]] = {}
    for span in snapshot["evidence_spans"]:
        if span.document_id is not None:
            evidence_spans_by_doc.setdefault(span.document_id, []).append(span)

    version_by_document: dict[
        uuid.UUID, tuple[CkbDocumentVersion, CkbCanonicalText, dict[int, dict[str, Any]]]
    ] = {}
    source_span_by_legacy_evidence_id: dict[uuid.UUID, CkbSourceSpan] = {}

    # 1) Canonical versions/texts and source spans import.
    for document in snapshot["documents"]:
        pages = pages_by_doc.get(document.id, [])
        version, canonical, page_map_by_no = await _get_or_create_document_version(
            session,
            case_id=case_id,
            document=document,
            pages=pages,
            build_input_fingerprint_value=input_snapshot_hash,
            counters=counters,
        )
        version_by_document[document.id] = (version, canonical, page_map_by_no)

        for dspan in doc_spans_by_doc.get(document.id, []):
            await _get_or_create_source_span_from_legacy(
                session,
                case_id=case_id,
                document_id=document.id,
                version=version,
                canonical=canonical,
                page_map_by_no=page_map_by_no,
                legacy_table="document_spans",
                legacy_id=str(dspan.id),
                page_no=dspan.page_number,
                char_start=dspan.char_start,
                char_end=dspan.char_end,
                quote=dspan.quote or "",
                source_kind="document_page",
                locator_hash=dspan.text_hash or None,
                extraction_method=dspan.extractor_version or "legacy_document_span",
                counters=counters,
            )

        for espan in evidence_spans_by_doc.get(document.id, []):
            ckb_span = await _get_or_create_source_span_from_legacy(
                session,
                case_id=case_id,
                document_id=document.id,
                version=version,
                canonical=canonical,
                page_map_by_no=page_map_by_no,
                legacy_table="case_evidence_spans",
                legacy_id=str(espan.id),
                page_no=espan.page_number,
                char_start=espan.char_start,
                char_end=espan.char_end,
                quote=espan.quote or "",
                source_kind="derived",
                locator_hash=espan.text_hash or None,
                extraction_method=espan.extraction_method or "legacy_case_evidence_span",
                counters=counters,
            )
            if ckb_span is not None:
                source_span_by_legacy_evidence_id[espan.id] = ckb_span

    # 2) Projection: facts -> assertions + evidence links.
    links_by_fact: dict[uuid.UUID, list[CaseFactEvidenceLink]] = {}
    for link in snapshot["fact_links"]:
        links_by_fact.setdefault(link.fact_id, []).append(link)

    for fact in snapshot["facts"]:
        evidence_ids: list[uuid.UUID] = []
        for link in links_by_fact.get(fact.id, []):
            span = source_span_by_legacy_evidence_id.get(link.evidence_span_id)
            if span is not None and span.validation_status == "verified":
                evidence_ids.append(span.id)
        # Also support fact.evidence_span_ids JSON (legacy shape).
        for raw_id in fact.evidence_span_ids or []:
            try:
                legacy_id = uuid.UUID(str(raw_id))
            except (TypeError, ValueError):
                legacy_id = None
            if legacy_id is None:
                continue
            span = source_span_by_legacy_evidence_id.get(legacy_id)
            if (
                span is not None
                and span.validation_status == "verified"
                and span.id not in evidence_ids
            ):
                evidence_ids.append(span.id)
        await _project_fact_to_assertion(
            session,
            case_id=case_id,
            fact=fact,
            source_span_ids=evidence_ids,
            counters=counters,
        )

    # 3) Projection: events and mentions.
    ckb_event_by_legacy_id: dict[uuid.UUID, CkbEvent] = {}
    for event in snapshot["events"]:
        ckb_event = await _project_event(session, case_id=case_id, event=event, counters=counters)
        ckb_event_by_legacy_id[event.id] = ckb_event

    for mention in snapshot["mentions"]:
        ckb_event_id = (
            ckb_event_by_legacy_id[mention.event_id].id
            if mention.event_id and mention.event_id in ckb_event_by_legacy_id
            else None
        )
        source_span_id = None
        if (
            mention.evidence_span_id
            and mention.evidence_span_id in source_span_by_legacy_evidence_id
        ):
            source_span_id = source_span_by_legacy_evidence_id[mention.evidence_span_id].id
        await _project_event_mention(
            session,
            case_id=case_id,
            mention=mention,
            ckb_event_id=ckb_event_id,
            source_span_id=source_span_id,
            counters=counters,
        )

    # 4) Deterministic gaps/questions and consolidation.
    gap_summary = await resolve_gaps_for_build(session, case_id=case_id, build_id=build_run.id)
    counters.questions_created += gap_summary.created
    consolidation = await consolidate_case(session, case_id=case_id, build_id=build_run.id)
    counters.questions_created += consolidation.questions_created
    counters.identity_decisions_created += consolidation.identity_decisions_created

    build_run.status = CkbBuildStatus.VALIDATING.value
    build_run.finished_at = datetime.now(UTC)
    build_run.counters_json = counters.as_dict()
    build_run.document_version_ids = [str(v.id) for v, _, _ in version_by_document.values()]
    build_run.source_hashes_json = {str(doc.id): doc.sha256 for doc in snapshot["documents"]}
    await session.flush()

    return BuildPipelineResult(
        case_id=case_id,
        build_run_id=build_run.id,
        idempotency_key=effective_idempotency_key,
        input_snapshot_hash=input_snapshot_hash,
        reused_existing_build=False,
        counters=counters,
        warnings=[],
    )

