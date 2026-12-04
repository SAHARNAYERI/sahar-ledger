"""Add offline document preservation and manual monthly income."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_offline_features"
down_revision: str | None = "0003_benchmarks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("import_documents") as batch:
        batch.add_column(sa.Column("storage_path", sa.String(500), nullable=True))
        batch.add_column(
            sa.Column("import_origin", sa.String(20), nullable=False, server_default="local_file")
        )
    op.create_table(
        "monthly_income_overrides",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column(
            "profile_id",
            sa.CHAR(36),
            sa.ForeignKey("profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("month", sa.String(7), nullable=False),
        sa.Column("gross_income", sa.Numeric(19, 4), nullable=False),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_monthly_income_overrides_profile_id", "monthly_income_overrides", ["profile_id"]
    )
    op.create_index(
        "uq_income_override_profile_month",
        "monthly_income_overrides",
        ["profile_id", "month"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_table("monthly_income_overrides")
    with op.batch_alter_table("import_documents") as batch:
        batch.drop_column("import_origin")
        batch.drop_column("storage_path")
