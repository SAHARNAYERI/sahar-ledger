"""Add persistent tax and occupation profile."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_tax_profiles"
down_revision: str | None = "0004_offline_features"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tax_profiles",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column(
            "profile_id",
            sa.CHAR(36),
            sa.ForeignKey("profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("tax_year", sa.Integer(), nullable=False),
        sa.Column("employment_type", sa.String(32), nullable=False),
        sa.Column("income_basis", sa.String(8), nullable=False),
        sa.Column("occupation_code", sa.String(48), nullable=False),
        sa.Column("filing_status", sa.String(32), nullable=False),
        sa.Column("annual_deductions", sa.Numeric(19, 4), nullable=False),
        sa.Column("tax_withheld_ytd", sa.Numeric(19, 4), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_tax_profiles_profile_id", "tax_profiles", ["profile_id"], unique=True)


def downgrade() -> None:
    op.drop_table("tax_profiles")
