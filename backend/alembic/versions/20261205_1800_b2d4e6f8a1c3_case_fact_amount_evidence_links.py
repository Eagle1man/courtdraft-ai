"""case fact amount evidence links

Revision ID: b2d4e6f8a1c3
Revises: 8c79e5eefc4b
Create Date: 2026-12-05 18:00:00.000000

"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b2d4e6f8a1c3"
down_revision: str | None = "8c79e5eefc4b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "case_fact_evidence_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("fact_id", sa.Uuid(), nullable=False),
        sa.Column("evidence_span_id", sa.Uuid(), nullable=False),
        sa.Column("link_role", sa.String(length=40), nullable=False),
        sa.Column("quote_match_status", sa.String(length=30), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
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
        sa.ForeignKeyConstraint(["fact_id"], ["case_facts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["evidence_span_id"],
            ["case_evidence_spans.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("case_fact_evidence_links", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_case_fact_evidence_links_case_id"),
            ["case_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_case_fact_evidence_links_fact_id"),
            ["fact_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_case_fact_evidence_links_evidence_span_id"),
            ["evidence_span_id"],
            unique=False,
        )
        batch_op.create_unique_constraint(
            "uq_case_fact_evidence_links_fact_span_role",
            ["fact_id", "evidence_span_id", "link_role"],
        )

    op.create_table(
        "case_amount_evidence_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("amount_item_id", sa.Uuid(), nullable=False),
        sa.Column("evidence_span_id", sa.Uuid(), nullable=False),
        sa.Column("link_role", sa.String(length=40), nullable=False),
        sa.Column("quote_match_status", sa.String(length=30), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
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
            ["amount_item_id"],
            ["case_amount_items.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["evidence_span_id"],
            ["case_evidence_spans.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("case_amount_evidence_links", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_case_amount_evidence_links_case_id"),
            ["case_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_case_amount_evidence_links_amount_item_id"),
            ["amount_item_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_case_amount_evidence_links_evidence_span_id"),
            ["evidence_span_id"],
            unique=False,
        )
        batch_op.create_unique_constraint(
            "uq_case_amount_evidence_links_amount_span_role",
            ["amount_item_id", "evidence_span_id", "link_role"],
        )


def downgrade() -> None:
    with op.batch_alter_table("case_amount_evidence_links", schema=None) as batch_op:
        batch_op.drop_constraint(
            "uq_case_amount_evidence_links_amount_span_role",
            type_="unique",
        )
        batch_op.drop_index(batch_op.f("ix_case_amount_evidence_links_evidence_span_id"))
        batch_op.drop_index(batch_op.f("ix_case_amount_evidence_links_amount_item_id"))
        batch_op.drop_index(batch_op.f("ix_case_amount_evidence_links_case_id"))

    op.drop_table("case_amount_evidence_links")

    with op.batch_alter_table("case_fact_evidence_links", schema=None) as batch_op:
        batch_op.drop_constraint(
            "uq_case_fact_evidence_links_fact_span_role",
            type_="unique",
        )
        batch_op.drop_index(batch_op.f("ix_case_fact_evidence_links_evidence_span_id"))
        batch_op.drop_index(batch_op.f("ix_case_fact_evidence_links_fact_id"))
        batch_op.drop_index(batch_op.f("ix_case_fact_evidence_links_case_id"))

    op.drop_table("case_fact_evidence_links")
