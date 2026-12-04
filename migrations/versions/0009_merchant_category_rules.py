"""Persist user-confirmed merchant category rules.

Revision ID: 0009
Revises: 0008
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009_merchant_category_rules"
down_revision: str | None = "0008_qma_insight_business"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "merchant_category_rules",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column(
            "profile_id",
            sa.CHAR(36),
            sa.ForeignKey("profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("merchant_key", sa.String(180), nullable=False),
        sa.Column("merchant_label", sa.String(180), nullable=False),
        sa.Column("category_code", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_merchant_category_rules_profile_id",
        "merchant_category_rules",
        ["profile_id"],
    )
    op.create_index(
        "uq_merchant_category_rule_profile_key",
        "merchant_category_rules",
        ["profile_id", "merchant_key"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_table("merchant_category_rules")
