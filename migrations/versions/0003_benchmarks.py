"""Add user spending limits for benchmark alerts."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_benchmarks"
down_revision: str | None = "0002_import_documents"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "spending_limits",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column(
            "profile_id",
            sa.CHAR(36),
            sa.ForeignKey("profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("category_code", sa.String(64), nullable=False),
        sa.Column("monthly_limit", sa.Numeric(19, 4), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_spending_limits_profile_id", "spending_limits", ["profile_id"])
    op.create_index(
        "uq_spending_limits_profile_category",
        "spending_limits",
        ["profile_id", "category_code"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_table("spending_limits")
