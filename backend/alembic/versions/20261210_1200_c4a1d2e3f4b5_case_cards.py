"""case cards module

Revision ID: c4a1d2e3f4b5
Revises: c0b000000001
Create Date: 2026-12-10 12:00:00.000000

Таблица карточек дела — узел графа с жизненным циклом.
Только переносимые типы: JSON (не JSONB), String (не enum),
DateTime(timezone=True).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c4a1d2e3f4b5"
down_revision: str | None = "c0b000000001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "case_cards",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("case_id", sa.String(length=200), nullable=False),
        sa.Column("type", sa.String(length=40), nullable=False),
        sa.Column("domain", sa.String(length=20), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False, server_default=""),
        sa.Column(
            "status", sa.String(length=20), nullable=False, server_default="draft"
        ),
        sa.Column(
            "priority", sa.String(length=20), nullable=False, server_default="normal"
        ),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("links", sa.JSON(), nullable=False),
        sa.Column("source_refs", sa.JSON(), nullable=False),
        sa.Column("needs_check", sa.JSON(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("history", sa.JSON(), nullable=False),
        sa.Column(
            "created",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("case_cards", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_case_cards_case_id"), ["case_id"], unique=False
        )
        batch_op.create_index(batch_op.f("ix_case_cards_type"), ["type"], unique=False)
        batch_op.create_index(
            batch_op.f("ix_case_cards_domain"), ["domain"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_case_cards_status"), ["status"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_case_cards_priority"), ["priority"], unique=False
        )
        batch_op.create_index(
            "ix_case_cards_case_type_status",
            ["case_id", "type", "status"],
            unique=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("case_cards", schema=None) as batch_op:
        batch_op.drop_index("ix_case_cards_case_type_status")
        batch_op.drop_index(batch_op.f("ix_case_cards_priority"))
        batch_op.drop_index(batch_op.f("ix_case_cards_status"))
        batch_op.drop_index(batch_op.f("ix_case_cards_domain"))
        batch_op.drop_index(batch_op.f("ix_case_cards_type"))
        batch_op.drop_index(batch_op.f("ix_case_cards_case_id"))
    op.drop_table("case_cards")
