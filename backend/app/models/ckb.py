"""ORM-модели Case Knowledge Base (CKB) — additive storage/domain слой.

Только storage: без API, без pipeline, без wiring в production.
Source of truth — DB; Markdown materialization вне этого слоя.

Совместимость: SQLite/PostgreSQL (Uuid, JSON не JSONB, String вместо native Enum,
DateTime(timezone=True), batch-safe migration).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.entities import Base, TimestampMixin, _uuid


class CkbDocumentVersionStatus(StrEnum):
    DRAFT = "draft"
    VERIFIED = "verified"
    INVALID = "invalid"


class CkbSourceSpanValidationStatus(StrEnum):
    UNVERIFIED = "unverified"
    VERIFIED = "verified"
    AMBIGUOUS = "ambiguous"
    INVALID = "invalid"
    STALE = "stale"


class CkbBuildStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    VALIDATING = "validating"
    PUBLISHED = "published"
    FAILED = "failed"
    ROLLED_BACK = "rolled_back"
    PARTIAL = "partial"


class CkbBuildMode(StrEnum):
    BUILD_ONLY = "build_only"
    SHADOW = "shadow"
    MANUAL_PREVIEW = "manual_preview"


class CkbPublicationStatus(StrEnum):
    STAGED = "staged"
    VALIDATED = "validated"
    PUBLISHED = "published"
    ROLLED_BACK = "rolled_back"
    SUPERSEDED = "superseded"


class CkbAssertionType(StrEnum):
    PARTY_POSITION = "PARTY_POSITION"
    DOCUMENT_STATEMENT = "DOCUMENT_STATEMENT"
    COURT_FINDING = "COURT_FINDING"
    MODEL_INFERENCE = "MODEL_INFERENCE"
    HUMAN_REVIEWED = "HUMAN_REVIEWED"


class CkbTruthStatus(StrEnum):
    UNDETERMINED = "UNDETERMINED"


class CkbVerificationStatus(StrEnum):
    UNVERIFIED = "unverified"
    VERIFIED = "verified"
    AMBIGUOUS = "ambiguous"
    CONTRADICTED = "contradicted"
    REJECTED = "rejected"


class CkbReviewStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    NEEDS_REVIEW = "needs_review"
    SUPERSEDED = "superseded"


class CkbQuestionStatus(StrEnum):
    OPEN = "open"
    ANSWERED = "answered"
    DEFERRED = "deferred"
    CLOSED = "closed"


class CkbConflictResolutionStatus(StrEnum):
    UNRESOLVED = "unresolved"
    RESOLVED = "resolved"
    DEFERRED = "deferred"


class CkbDocumentVersion(TimestampMixin, Base):
    """P0-A: persisted immutable document version / canonical text SSOT anchor."""

    __tablename__ = "ckb_document_versions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("case_documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_text_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    canonical_text_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    canonical_text_version: Mapped[str] = mapped_column(String(128), nullable=False)
    parser_version: Mapped[str] = mapped_column(String(100), nullable=False)
    ocr_version: Mapped[str | None] = mapped_column(String(100), nullable=True)
    normalization_version: Mapped[str] = mapped_column(String(100), nullable=False)
    page_map_json: Mapped[dict[str, Any] | list[Any]] = mapped_column(
        JSON, nullable=False, default=list
    )
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    char_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    build_input_fingerprint: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=CkbDocumentVersionStatus.DRAFT.value
    )

    __table_args__ = (
        Index("ix_ckb_document_versions_case_document", "case_id", "document_id"),
        Index("ix_ckb_document_versions_case_status", "case_id", "status"),
        UniqueConstraint(
            "document_id",
            "source_text_hash",
            "canonical_text_hash",
            "normalization_version",
            "parser_version",
            name="uq_ckb_document_versions_doc_hash_norm_parser",
        ),
    )


class CkbCanonicalText(TimestampMixin, Base):
    """P0-A: canonical normalized text used for offsets/quotes."""

    __tablename__ = "ckb_canonical_texts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    document_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("ckb_document_versions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    canonical_text_version: Mapped[str] = mapped_column(String(128), nullable=False)
    normalization_version: Mapped[str] = mapped_column(String(100), nullable=False)
    canonical_text: Mapped[str] = mapped_column(Text, nullable=False)
    canonical_text_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    page_map_json: Mapped[dict[str, Any] | list[Any]] = mapped_column(
        JSON, nullable=False, default=list
    )

    __table_args__ = (
        UniqueConstraint("document_version_id", name="uq_ckb_canonical_texts_document_version"),
        Index("ix_ckb_canonical_texts_case_version", "case_id", "canonical_text_version"),
    )


class CkbSourceSpan(TimestampMixin, Base):
    """Canonical evidence anchor bound to case/document/version/canonical text."""

    __tablename__ = "ckb_source_spans"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("case_documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    document_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("ckb_document_versions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    canonical_text_version: Mapped[str] = mapped_column(String(128), nullable=False)
    page_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    paragraph_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    char_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    char_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    quote_exact: Mapped[str] = mapped_column(Text, nullable=False)
    quote_normalized: Mapped[str] = mapped_column(Text, nullable=False)
    quote_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    bbox_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    locator_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    anchor_confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    validation_status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=CkbSourceSpanValidationStatus.UNVERIFIED.value,
        index=True,
    )
    validator: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    validated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source_kind: Mapped[str] = mapped_column(String(30), nullable=False, default="derived")

    __table_args__ = (
        Index("ix_ckb_source_spans_case_document", "case_id", "document_id"),
        Index("ix_ckb_source_spans_case_locator", "case_id", "locator_hash"),
        Index("ix_ckb_source_spans_case_validation", "case_id", "validation_status"),
    )


class CkbBuildRun(TimestampMixin, Base):
    """Build/run lifecycle manifest."""

    __tablename__ = "ckb_build_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, default=_uuid, index=True)
    status: Mapped[str] = mapped_column(
        String(30), nullable=False, default=CkbBuildStatus.QUEUED.value
    )
    mode: Mapped[str] = mapped_column(
        String(30), nullable=False, default=CkbBuildMode.BUILD_ONLY.value
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    input_snapshot_hash: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    document_manifest_ids: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    document_version_ids: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    source_hashes_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    component_versions_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    renderer_version: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    schema_version: Mapped[str] = mapped_column(String(100), nullable=False, default="ckb.v1")
    counters_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    error_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(200), nullable=True)

    __table_args__ = (
        Index("ix_ckb_build_runs_case_status", "case_id", "status"),
        UniqueConstraint("case_id", "idempotency_key", name="uq_ckb_build_runs_case_idempotency"),
    )


class CkbWikiVersion(TimestampMixin, Base):
    """Published/staged immutable wiki version snapshot manifest."""

    __tablename__ = "ckb_wiki_versions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    wiki_build_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("ckb_build_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    publication_status: Mapped[str] = mapped_column(
        String(30), nullable=False, default=CkbPublicationStatus.STAGED.value
    )
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    previous_version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ckb_wiki_versions.id", ondelete="SET NULL"), nullable=True
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    snapshot_path: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    current_pointer: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    manifest_sha256: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    content_checksum_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    page_index_json: Mapped[dict[str, Any] | list[Any]] = mapped_column(
        JSON, nullable=False, default=list
    )
    input_snapshot_hash: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    builder_version: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    compat_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        Index("ix_ckb_wiki_versions_case_status", "case_id", "publication_status"),
        Index(
            "uq_ckb_wiki_versions_case_current_published",
            "case_id",
            unique=True,
            sqlite_where=(
                is_current.is_(True) & (publication_status == CkbPublicationStatus.PUBLISHED.value)
            ),
            postgresql_where=(
                is_current.is_(True) & (publication_status == CkbPublicationStatus.PUBLISHED.value)
            ),
        ),
    )


class CkbPublicationPointer(TimestampMixin, Base):
    """Current published pointer / publish lock state per case."""

    __tablename__ = "ckb_publication_pointers"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False
    )
    current_wiki_version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ckb_wiki_versions.id", ondelete="SET NULL"), nullable=True
    )
    publish_lock_token: Mapped[str | None] = mapped_column(String(128), nullable=True)
    publish_lock_acquired_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    publish_idempotency_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    last_publish_status: Mapped[str] = mapped_column(String(30), nullable=False, default="idle")
    last_error_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    __table_args__ = (UniqueConstraint("case_id", name="uq_ckb_publication_pointers_case"),)


class CkbEntity(TimestampMixin, Base):
    __tablename__ = "ckb_entities"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False)
    canonical_name: Mapped[str] = mapped_column(String(500), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    attributes_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="active")
    provenance_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    __table_args__ = (
        Index("ix_ckb_entities_case_type", "case_id", "entity_type"),
        Index("ix_ckb_entities_case_normalized_name", "case_id", "normalized_name"),
    )


class CkbEntityMention(TimestampMixin, Base):
    __tablename__ = "ckb_entity_mentions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    entity_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("ckb_entities.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_span_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ckb_source_spans.id", ondelete="SET NULL"), nullable=True, index=True
    )
    mention_text: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_text: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)

    __table_args__ = (Index("ix_ckb_entity_mentions_case_entity", "case_id", "entity_id"),)


class CkbEvent(TimestampMixin, Base):
    __tablename__ = "ckb_events"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(Text, nullable=False, default="")
    event_type: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    time_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    time_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    time_precision: Mapped[str] = mapped_column(String(30), nullable=False, default="unknown")
    time_label: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    time_expression_raw: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="active")
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    review_status: Mapped[str] = mapped_column(
        String(30), nullable=False, default=CkbReviewStatus.PENDING.value
    )
    lifecycle_status: Mapped[str] = mapped_column(String(30), nullable=False, default="active")
    merged_into_event_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ckb_events.id", ondelete="SET NULL"), nullable=True
    )
    supersedes_event_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ckb_events.id", ondelete="SET NULL"), nullable=True
    )
    provenance_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    __table_args__ = (
        Index("ix_ckb_events_case_status", "case_id", "status"),
        Index("ix_ckb_events_case_lifecycle", "case_id", "lifecycle_status"),
    )


class CkbAssertion(TimestampMixin, Base):
    __tablename__ = "ckb_assertions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    subject_entity_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ckb_entities.id", ondelete="SET NULL"), nullable=True
    )
    predicate: Mapped[str] = mapped_column(Text, nullable=False)
    object: Mapped[str | None] = mapped_column(Text, nullable=True)
    object_entity_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ckb_entities.id", ondelete="SET NULL"), nullable=True
    )
    assertion_type: Mapped[str] = mapped_column(String(40), nullable=False)
    modality: Mapped[str] = mapped_column(String(30), nullable=False, default="asserted")
    polarity: Mapped[str] = mapped_column(String(20), nullable=False, default="positive")
    source_evidence_ids: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    event_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ckb_events.id", ondelete="SET NULL"), nullable=True, index=True
    )
    time_scope_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    valid_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    verification_status: Mapped[str] = mapped_column(
        String(30), nullable=False, default=CkbVerificationStatus.UNVERIFIED.value
    )
    truth_status: Mapped[str] = mapped_column(
        String(30), nullable=False, default=CkbTruthStatus.UNDETERMINED.value
    )
    review_status: Mapped[str] = mapped_column(
        String(30), nullable=False, default=CkbReviewStatus.PENDING.value
    )
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    supersedes_assertion_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ckb_assertions.id", ondelete="SET NULL"), nullable=True
    )
    superseded_by_assertion_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ckb_assertions.id", ondelete="SET NULL"), nullable=True
    )
    provenance_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_by: Mapped[str] = mapped_column(String(100), nullable=False, default="system")

    __table_args__ = (
        Index("ix_ckb_assertions_case_type", "case_id", "assertion_type"),
        Index("ix_ckb_assertions_case_review", "case_id", "review_status"),
        Index("ix_ckb_assertions_case_verification", "case_id", "verification_status"),
    )


class CkbAssertionEvidenceLink(TimestampMixin, Base):
    __tablename__ = "ckb_assertion_evidence_links"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    assertion_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("ckb_assertions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_span_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("ckb_source_spans.id", ondelete="CASCADE"), nullable=False, index=True
    )
    link_role: Mapped[str] = mapped_column(String(40), nullable=False, default="supports")

    __table_args__ = (
        UniqueConstraint(
            "assertion_id",
            "source_span_id",
            "link_role",
            name="uq_ckb_assertion_evidence_links_assertion_span_role",
        ),
        Index("ix_ckb_assertion_evidence_links_case_assertion", "case_id", "assertion_id"),
    )


class CkbEventMention(TimestampMixin, Base):
    __tablename__ = "ckb_event_mentions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ckb_events.id", ondelete="SET NULL"), nullable=True, index=True
    )
    assertion_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ckb_assertions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    source_span_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ckb_source_spans.id", ondelete="SET NULL"), nullable=True, index=True
    )
    anchor_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    normalized_anchor_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    time_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    time_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    time_precision: Mapped[str] = mapped_column(String(30), nullable=False, default="unknown")
    time_label: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    time_expression_raw: Mapped[str] = mapped_column(Text, nullable=False, default="")
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    extraction_method: Mapped[str] = mapped_column(String(50), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="active")

    __table_args__ = (
        Index("ix_ckb_event_mentions_case_event", "case_id", "event_id"),
        Index("ix_ckb_event_mentions_case_status", "case_id", "status"),
    )


class CkbEventIdentityDecision(TimestampMixin, Base):
    """Append-only identity/merge decision."""

    __tablename__ = "ckb_event_identity_decisions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    left_event_mention_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ckb_event_mentions.id", ondelete="SET NULL"), nullable=True
    )
    right_event_mention_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ckb_event_mentions.id", ondelete="SET NULL"), nullable=True
    )
    left_event_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ckb_events.id", ondelete="SET NULL"), nullable=True
    )
    right_event_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ckb_events.id", ondelete="SET NULL"), nullable=True
    )
    decision: Mapped[str] = mapped_column(String(40), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    decided_by: Mapped[str] = mapped_column(String(100), nullable=False, default="system")
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    provenance_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    __table_args__ = (
        Index("ix_ckb_event_identity_decisions_case_decision", "case_id", "decision"),
    )


class CkbContradiction(TimestampMixin, Base):
    __tablename__ = "ckb_contradictions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    contradiction_type: Mapped[str] = mapped_column(String(50), nullable=False)
    severity: Mapped[str] = mapped_column(String(20), nullable=False, default="medium")
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="open")
    left_assertion_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ckb_assertions.id", ondelete="SET NULL"), nullable=True
    )
    right_assertion_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ckb_assertions.id", ondelete="SET NULL"), nullable=True
    )
    left_event_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ckb_events.id", ondelete="SET NULL"), nullable=True
    )
    right_event_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ckb_events.id", ondelete="SET NULL"), nullable=True
    )
    context_alignment_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    detection_method: Mapped[str] = mapped_column(String(50), nullable=False, default="")
    detected_by: Mapped[str] = mapped_column(String(100), nullable=False, default="system")
    resolution_status: Mapped[str] = mapped_column(
        String(30), nullable=False, default=CkbConflictResolutionStatus.UNRESOLVED.value
    )
    resolution_note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    provenance_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    __table_args__ = (
        Index("ix_ckb_contradictions_case_status", "case_id", "status"),
        Index("ix_ckb_contradictions_case_resolution", "case_id", "resolution_status"),
    )


class CkbQuestion(TimestampMixin, Base):
    __tablename__ = "ckb_questions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    build_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ckb_build_runs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    question_type: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[str] = mapped_column(
        String(30), nullable=False, default=CkbQuestionStatus.OPEN.value
    )
    priority: Mapped[str] = mapped_column(String(20), nullable=False, default="medium")
    question_text: Mapped[str] = mapped_column(Text, nullable=False)
    related_assertion_ids: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    related_event_ids: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    related_source_span_ids: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    blocking_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    recommended_action: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_ckb_questions_case_status", "case_id", "status"),
        Index("ix_ckb_questions_case_priority", "case_id", "priority"),
    )


class CkbLegacyMapping(TimestampMixin, Base):
    """P0-C: explicit mapping from legacy rows to CKB rows (no dual-write)."""

    __tablename__ = "ckb_legacy_mappings"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    legacy_table: Mapped[str] = mapped_column(String(100), nullable=False)
    legacy_id: Mapped[str] = mapped_column(String(100), nullable=False)
    ckb_table: Mapped[str] = mapped_column(String(100), nullable=False)
    ckb_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    mapping_type: Mapped[str] = mapped_column(String(50), nullable=False, default="import")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")

    __table_args__ = (
        UniqueConstraint(
            "case_id",
            "legacy_table",
            "legacy_id",
            "ckb_table",
            "ckb_id",
            "mapping_type",
            name="uq_ckb_legacy_mappings_case_legacy_ckb_type",
        ),
        Index("ix_ckb_legacy_mappings_case_legacy", "case_id", "legacy_table", "legacy_id"),
        Index("ix_ckb_legacy_mappings_case_ckb", "case_id", "ckb_table", "ckb_id"),
    )
