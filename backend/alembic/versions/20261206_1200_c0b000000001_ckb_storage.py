"""ckb storage tables

Revision ID: ckb0000000001
Revises: 4a42372ae6fa
Create Date: 2026-12-06 12:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c0b000000001"
down_revision: str | None = "4a42372ae6fa"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ckb_document_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("source_text_hash", sa.String(length=64), nullable=False),
        sa.Column("canonical_text_hash", sa.String(length=64), nullable=False),
        sa.Column("canonical_text_version", sa.String(length=128), nullable=False),
        sa.Column("parser_version", sa.String(length=100), nullable=False),
        sa.Column("ocr_version", sa.String(length=100), nullable=True),
        sa.Column("normalization_version", sa.String(length=100), nullable=False),
        sa.Column("page_map_json", sa.JSON(), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=False),
        sa.Column("char_count", sa.Integer(), nullable=False),
        sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("build_input_fingerprint", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["document_id"], ["case_documents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "document_id",
            "source_text_hash",
            "canonical_text_hash",
            "normalization_version",
            "parser_version",
            name="uq_ckb_document_versions_doc_hash_norm_parser",
        ),
    )
    with op.batch_alter_table("ckb_document_versions", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_ckb_document_versions_case_id"), ["case_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_ckb_document_versions_document_id"), ["document_id"], unique=False
        )
        batch_op.create_index(
            "ix_ckb_document_versions_case_document", ["case_id", "document_id"], unique=False
        )
        batch_op.create_index(
            "ix_ckb_document_versions_case_status", ["case_id", "status"], unique=False
        )

    op.create_table(
        "ckb_canonical_texts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("document_version_id", sa.Uuid(), nullable=False),
        sa.Column("canonical_text_version", sa.String(length=128), nullable=False),
        sa.Column("normalization_version", sa.String(length=100), nullable=False),
        sa.Column("canonical_text", sa.Text(), nullable=False),
        sa.Column("canonical_text_hash", sa.String(length=64), nullable=False),
        sa.Column("page_map_json", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["document_version_id"], ["ckb_document_versions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("document_version_id", name="uq_ckb_canonical_texts_document_version"),
    )
    with op.batch_alter_table("ckb_canonical_texts", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_ckb_canonical_texts_case_id"), ["case_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_ckb_canonical_texts_document_version_id"),
            ["document_version_id"],
            unique=False,
        )
        batch_op.create_index(
            "ix_ckb_canonical_texts_case_version",
            ["case_id", "canonical_text_version"],
            unique=False,
        )

    op.create_table(
        "ckb_source_spans",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("document_version_id", sa.Uuid(), nullable=False),
        sa.Column("canonical_text_version", sa.String(length=128), nullable=False),
        sa.Column("page_no", sa.Integer(), nullable=True),
        sa.Column("paragraph_no", sa.Integer(), nullable=True),
        sa.Column("char_start", sa.Integer(), nullable=True),
        sa.Column("char_end", sa.Integer(), nullable=True),
        sa.Column("quote_exact", sa.Text(), nullable=False),
        sa.Column("quote_normalized", sa.Text(), nullable=False),
        sa.Column("quote_sha256", sa.String(length=64), nullable=False),
        sa.Column("bbox_json", sa.JSON(), nullable=True),
        sa.Column("locator_hash", sa.String(length=128), nullable=True),
        sa.Column("anchor_confidence", sa.Float(), nullable=False),
        sa.Column("validation_status", sa.String(length=20), nullable=False),
        sa.Column("validator", sa.String(length=100), nullable=False),
        sa.Column("validated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_kind", sa.String(length=30), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["document_id"], ["case_documents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["document_version_id"], ["ckb_document_versions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("ckb_source_spans", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_ckb_source_spans_case_id"), ["case_id"], unique=False)
        batch_op.create_index(
            batch_op.f("ix_ckb_source_spans_document_id"), ["document_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_ckb_source_spans_document_version_id"),
            ["document_version_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_ckb_source_spans_validation_status"), ["validation_status"], unique=False
        )
        batch_op.create_index(
            "ix_ckb_source_spans_case_document", ["case_id", "document_id"], unique=False
        )
        batch_op.create_index(
            "ix_ckb_source_spans_case_locator", ["case_id", "locator_hash"], unique=False
        )
        batch_op.create_index(
            "ix_ckb_source_spans_case_validation", ["case_id", "validation_status"], unique=False
        )

    op.create_table(
        "ckb_build_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("mode", sa.String(length=30), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("input_snapshot_hash", sa.String(length=128), nullable=False),
        sa.Column("document_manifest_ids", sa.JSON(), nullable=False),
        sa.Column("document_version_ids", sa.JSON(), nullable=False),
        sa.Column("source_hashes_json", sa.JSON(), nullable=False),
        sa.Column("component_versions_json", sa.JSON(), nullable=False),
        sa.Column("renderer_version", sa.String(length=100), nullable=False),
        sa.Column("schema_version", sa.String(length=100), nullable=False),
        sa.Column("counters_json", sa.JSON(), nullable=False),
        sa.Column("error_json", sa.JSON(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=200), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "case_id", "idempotency_key", name="uq_ckb_build_runs_case_idempotency"
        ),
    )
    with op.batch_alter_table("ckb_build_runs", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_ckb_build_runs_case_id"), ["case_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_ckb_build_runs_run_id"), ["run_id"], unique=False)
        batch_op.create_index("ix_ckb_build_runs_case_status", ["case_id", "status"], unique=False)

    op.create_table(
        "ckb_wiki_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("wiki_build_id", sa.Uuid(), nullable=False),
        sa.Column("publication_status", sa.String(length=30), nullable=False),
        sa.Column("is_current", sa.Boolean(), nullable=False),
        sa.Column("previous_version_id", sa.Uuid(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("snapshot_path", sa.String(length=500), nullable=False),
        sa.Column("current_pointer", sa.String(length=500), nullable=False),
        sa.Column("manifest_sha256", sa.String(length=64), nullable=False),
        sa.Column("content_checksum_json", sa.JSON(), nullable=False),
        sa.Column("page_index_json", sa.JSON(), nullable=False),
        sa.Column("input_snapshot_hash", sa.String(length=128), nullable=False),
        sa.Column("builder_version", sa.String(length=100), nullable=False),
        sa.Column("compat_notes", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["wiki_build_id"], ["ckb_build_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["previous_version_id"], ["ckb_wiki_versions.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("ckb_wiki_versions", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_ckb_wiki_versions_case_id"), ["case_id"], unique=False)
        batch_op.create_index(
            batch_op.f("ix_ckb_wiki_versions_wiki_build_id"), ["wiki_build_id"], unique=False
        )
        batch_op.create_index(
            "ix_ckb_wiki_versions_case_status", ["case_id", "publication_status"], unique=False
        )
        batch_op.create_index(
            "uq_ckb_wiki_versions_case_current_published",
            ["case_id"],
            unique=True,
            sqlite_where=sa.text("is_current = 1 AND publication_status = 'published'"),
            postgresql_where=sa.text("is_current = true AND publication_status = 'published'"),
        )

    op.create_table(
        "ckb_publication_pointers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("current_wiki_version_id", sa.Uuid(), nullable=True),
        sa.Column("publish_lock_token", sa.String(length=128), nullable=True),
        sa.Column("publish_lock_acquired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("publish_idempotency_key", sa.String(length=200), nullable=True),
        sa.Column("last_publish_status", sa.String(length=30), nullable=False),
        sa.Column("last_error_json", sa.JSON(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["current_wiki_version_id"], ["ckb_wiki_versions.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("case_id", name="uq_ckb_publication_pointers_case"),
    )

    op.create_table(
        "ckb_entities",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("entity_type", sa.String(length=50), nullable=False),
        sa.Column("canonical_name", sa.String(length=500), nullable=False),
        sa.Column("normalized_name", sa.String(length=500), nullable=False),
        sa.Column("attributes_json", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("provenance_json", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("ckb_entities", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_ckb_entities_case_id"), ["case_id"], unique=False)
        batch_op.create_index("ix_ckb_entities_case_type", ["case_id", "entity_type"], unique=False)
        batch_op.create_index(
            "ix_ckb_entities_case_normalized_name", ["case_id", "normalized_name"], unique=False
        )

    op.create_table(
        "ckb_entity_mentions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        sa.Column("source_span_id", sa.Uuid(), nullable=True),
        sa.Column("mention_text", sa.Text(), nullable=False),
        sa.Column("normalized_text", sa.String(length=500), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["entity_id"], ["ckb_entities.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_span_id"], ["ckb_source_spans.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("ckb_entity_mentions", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_ckb_entity_mentions_case_id"), ["case_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_ckb_entity_mentions_entity_id"), ["entity_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_ckb_entity_mentions_source_span_id"), ["source_span_id"], unique=False
        )
        batch_op.create_index(
            "ix_ckb_entity_mentions_case_entity", ["case_id", "entity_id"], unique=False
        )

    op.create_table(
        "ckb_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column("time_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("time_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("time_precision", sa.String(length=30), nullable=False),
        sa.Column("time_label", sa.String(length=200), nullable=False),
        sa.Column("time_expression_raw", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("review_status", sa.String(length=30), nullable=False),
        sa.Column("lifecycle_status", sa.String(length=30), nullable=False),
        sa.Column("merged_into_event_id", sa.Uuid(), nullable=True),
        sa.Column("supersedes_event_id", sa.Uuid(), nullable=True),
        sa.Column("provenance_json", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["merged_into_event_id"], ["ckb_events.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["supersedes_event_id"], ["ckb_events.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("ckb_events", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_ckb_events_case_id"), ["case_id"], unique=False)
        batch_op.create_index("ix_ckb_events_case_status", ["case_id", "status"], unique=False)
        batch_op.create_index(
            "ix_ckb_events_case_lifecycle", ["case_id", "lifecycle_status"], unique=False
        )

    op.create_table(
        "ckb_assertions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("subject_entity_id", sa.Uuid(), nullable=True),
        sa.Column("predicate", sa.Text(), nullable=False),
        sa.Column("object", sa.Text(), nullable=True),
        sa.Column("object_entity_id", sa.Uuid(), nullable=True),
        sa.Column("assertion_type", sa.String(length=40), nullable=False),
        sa.Column("modality", sa.String(length=30), nullable=False),
        sa.Column("polarity", sa.String(length=20), nullable=False),
        sa.Column("source_evidence_ids", sa.JSON(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=True),
        sa.Column("time_scope_json", sa.JSON(), nullable=True),
        sa.Column("valid_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("verification_status", sa.String(length=30), nullable=False),
        sa.Column("truth_status", sa.String(length=30), nullable=False),
        sa.Column("review_status", sa.String(length=30), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("supersedes_assertion_id", sa.Uuid(), nullable=True),
        sa.Column("superseded_by_assertion_id", sa.Uuid(), nullable=True),
        sa.Column("provenance_json", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.String(length=100), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["subject_entity_id"], ["ckb_entities.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["object_entity_id"], ["ckb_entities.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["event_id"], ["ckb_events.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["supersedes_assertion_id"], ["ckb_assertions.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["superseded_by_assertion_id"], ["ckb_assertions.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("ckb_assertions", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_ckb_assertions_case_id"), ["case_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_ckb_assertions_event_id"), ["event_id"], unique=False)
        batch_op.create_index(
            "ix_ckb_assertions_case_type", ["case_id", "assertion_type"], unique=False
        )
        batch_op.create_index(
            "ix_ckb_assertions_case_review", ["case_id", "review_status"], unique=False
        )
        batch_op.create_index(
            "ix_ckb_assertions_case_verification", ["case_id", "verification_status"], unique=False
        )

    op.create_table(
        "ckb_assertion_evidence_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("assertion_id", sa.Uuid(), nullable=False),
        sa.Column("source_span_id", sa.Uuid(), nullable=False),
        sa.Column("link_role", sa.String(length=40), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["assertion_id"], ["ckb_assertions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_span_id"], ["ckb_source_spans.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "assertion_id",
            "source_span_id",
            "link_role",
            name="uq_ckb_assertion_evidence_links_assertion_span_role",
        ),
    )
    with op.batch_alter_table("ckb_assertion_evidence_links", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_ckb_assertion_evidence_links_case_id"), ["case_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_ckb_assertion_evidence_links_assertion_id"),
            ["assertion_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_ckb_assertion_evidence_links_source_span_id"),
            ["source_span_id"],
            unique=False,
        )
        batch_op.create_index(
            "ix_ckb_assertion_evidence_links_case_assertion",
            ["case_id", "assertion_id"],
            unique=False,
        )

    op.create_table(
        "ckb_event_mentions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=True),
        sa.Column("assertion_id", sa.Uuid(), nullable=True),
        sa.Column("source_span_id", sa.Uuid(), nullable=True),
        sa.Column("anchor_text", sa.Text(), nullable=False),
        sa.Column("normalized_anchor_hash", sa.String(length=64), nullable=False),
        sa.Column("time_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("time_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("time_precision", sa.String(length=30), nullable=False),
        sa.Column("time_label", sa.String(length=200), nullable=False),
        sa.Column("time_expression_raw", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("extraction_method", sa.String(length=50), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["event_id"], ["ckb_events.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["assertion_id"], ["ckb_assertions.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["source_span_id"], ["ckb_source_spans.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("ckb_event_mentions", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_ckb_event_mentions_case_id"), ["case_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_ckb_event_mentions_event_id"), ["event_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_ckb_event_mentions_assertion_id"), ["assertion_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_ckb_event_mentions_source_span_id"), ["source_span_id"], unique=False
        )
        batch_op.create_index(
            "ix_ckb_event_mentions_case_event", ["case_id", "event_id"], unique=False
        )
        batch_op.create_index(
            "ix_ckb_event_mentions_case_status", ["case_id", "status"], unique=False
        )

    op.create_table(
        "ckb_event_identity_decisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("left_event_mention_id", sa.Uuid(), nullable=True),
        sa.Column("right_event_mention_id", sa.Uuid(), nullable=True),
        sa.Column("left_event_id", sa.Uuid(), nullable=True),
        sa.Column("right_event_id", sa.Uuid(), nullable=True),
        sa.Column("decision", sa.String(length=40), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("decided_by", sa.String(length=100), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("provenance_json", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["left_event_mention_id"], ["ckb_event_mentions.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["right_event_mention_id"], ["ckb_event_mentions.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["left_event_id"], ["ckb_events.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["right_event_id"], ["ckb_events.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("ckb_event_identity_decisions", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_ckb_event_identity_decisions_case_id"), ["case_id"], unique=False
        )
        batch_op.create_index(
            "ix_ckb_event_identity_decisions_case_decision", ["case_id", "decision"], unique=False
        )

    op.create_table(
        "ckb_contradictions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("contradiction_type", sa.String(length=50), nullable=False),
        sa.Column("severity", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("left_assertion_id", sa.Uuid(), nullable=True),
        sa.Column("right_assertion_id", sa.Uuid(), nullable=True),
        sa.Column("left_event_id", sa.Uuid(), nullable=True),
        sa.Column("right_event_id", sa.Uuid(), nullable=True),
        sa.Column("context_alignment_json", sa.JSON(), nullable=False),
        sa.Column("detection_method", sa.String(length=50), nullable=False),
        sa.Column("detected_by", sa.String(length=100), nullable=False),
        sa.Column("resolution_status", sa.String(length=30), nullable=False),
        sa.Column("resolution_note", sa.Text(), nullable=False),
        sa.Column("provenance_json", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["left_assertion_id"], ["ckb_assertions.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["right_assertion_id"], ["ckb_assertions.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["left_event_id"], ["ckb_events.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["right_event_id"], ["ckb_events.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("ckb_contradictions", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_ckb_contradictions_case_id"), ["case_id"], unique=False
        )
        batch_op.create_index(
            "ix_ckb_contradictions_case_status", ["case_id", "status"], unique=False
        )
        batch_op.create_index(
            "ix_ckb_contradictions_case_resolution", ["case_id", "resolution_status"], unique=False
        )

    op.create_table(
        "ckb_questions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("build_id", sa.Uuid(), nullable=True),
        sa.Column("question_type", sa.String(length=50), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("priority", sa.String(length=20), nullable=False),
        sa.Column("question_text", sa.Text(), nullable=False),
        sa.Column("related_assertion_ids", sa.JSON(), nullable=False),
        sa.Column("related_event_ids", sa.JSON(), nullable=False),
        sa.Column("related_source_span_ids", sa.JSON(), nullable=False),
        sa.Column("blocking_reason", sa.Text(), nullable=True),
        sa.Column("recommended_action", sa.Text(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["build_id"], ["ckb_build_runs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("ckb_questions", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_ckb_questions_case_id"), ["case_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_ckb_questions_build_id"), ["build_id"], unique=False)
        batch_op.create_index("ix_ckb_questions_case_status", ["case_id", "status"], unique=False)
        batch_op.create_index(
            "ix_ckb_questions_case_priority", ["case_id", "priority"], unique=False
        )

    op.create_table(
        "ckb_legacy_mappings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("legacy_table", sa.String(length=100), nullable=False),
        sa.Column("legacy_id", sa.String(length=100), nullable=False),
        sa.Column("ckb_table", sa.String(length=100), nullable=False),
        sa.Column("ckb_id", sa.Uuid(), nullable=False),
        sa.Column("mapping_type", sa.String(length=50), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "case_id",
            "legacy_table",
            "legacy_id",
            "ckb_table",
            "ckb_id",
            "mapping_type",
            name="uq_ckb_legacy_mappings_case_legacy_ckb_type",
        ),
    )
    with op.batch_alter_table("ckb_legacy_mappings", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_ckb_legacy_mappings_case_id"), ["case_id"], unique=False
        )
        batch_op.create_index(
            "ix_ckb_legacy_mappings_case_legacy",
            ["case_id", "legacy_table", "legacy_id"],
            unique=False,
        )
        batch_op.create_index(
            "ix_ckb_legacy_mappings_case_ckb", ["case_id", "ckb_table", "ckb_id"], unique=False
        )


def downgrade() -> None:
    for table in [
        "ckb_legacy_mappings",
        "ckb_questions",
        "ckb_contradictions",
        "ckb_event_identity_decisions",
        "ckb_event_mentions",
        "ckb_assertion_evidence_links",
        "ckb_assertions",
        "ckb_events",
        "ckb_entity_mentions",
        "ckb_entities",
        "ckb_publication_pointers",
        "ckb_wiki_versions",
        "ckb_build_runs",
        "ckb_source_spans",
        "ckb_canonical_texts",
        "ckb_document_versions",
    ]:
        op.drop_table(table)
