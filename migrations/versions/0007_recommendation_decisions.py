"""Persist local user decisions for explainable recommendations."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007_recommendation_decisions"
down_revision: str | None = "0006_recycle_bin"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "recommendation_decisions",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column(
            "profile_id",
            sa.CHAR(36),
            sa.ForeignKey("profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("recommendation_id", sa.String(32), nullable=False),
        sa.Column("decision", sa.String(20), nullable=False),
        sa.Column("remind_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_recommendation_decisions_profile_id", "recommendation_decisions", ["profile_id"]
    )
    op.create_index(
        "ix_recommendation_decisions_recommendation_id",
        "recommendation_decisions",
        ["recommendation_id"],
    )
    op.create_index(
        "uq_recommendation_decision_profile_recommendation",
        "recommendation_decisions",
        ["profile_id", "recommendation_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_table("recommendation_decisions")
