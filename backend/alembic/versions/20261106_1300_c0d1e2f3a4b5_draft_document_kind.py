"""drafts.document_kind: разделение проектов на решение и иск.

Revision ID: c0d1e2f3a4b5
Revises: c3f81a5b7d02
Create Date: 2026-11-06 13:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "c0d1e2f3a4b5"
down_revision = "c3f81a5b7d02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("drafts") as batch_op:
        batch_op.add_column(
            sa.Column(
                "document_kind",
                sa.String(length=20),
                nullable=False,
                server_default="judgment",
            )
        )
        batch_op.create_index(
            batch_op.f("ix_drafts_document_kind"), ["document_kind"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("drafts") as batch_op:
        batch_op.drop_index(batch_op.f("ix_drafts_document_kind"))
        batch_op.drop_column("document_kind")
