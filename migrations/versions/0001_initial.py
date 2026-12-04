"""Initial production schema."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "profiles",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("country", sa.String(2), nullable=False),
        sa.Column("region", sa.String(3), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("timezone", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "categories",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column("code", sa.String(64), nullable=False, unique=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("parent_code", sa.String(64)),
        sa.Column("nature", sa.String(20), nullable=False),
        sa.Column("is_income", sa.Boolean(), nullable=False),
        sa.Column("is_system", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "accounts",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column(
            "profile_id",
            sa.CHAR(36),
            sa.ForeignKey("profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("type", sa.String(24), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("opening_balance", sa.Numeric(19, 4), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_accounts_profile_id", "accounts", ["profile_id"])
    op.create_table(
        "transactions",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column(
            "profile_id",
            sa.CHAR(36),
            sa.ForeignKey("profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("account_id", sa.CHAR(36), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("transfer_account_id", sa.CHAR(36), sa.ForeignKey("accounts.id")),
        sa.Column("category_id", sa.CHAR(36), sa.ForeignKey("categories.id")),
        sa.Column("type", sa.String(16), nullable=False),
        sa.Column("amount", sa.Numeric(19, 4), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("merchant", sa.String(180)),
        sa.Column("description", sa.String(500)),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("source_ref", sa.String(255)),
        sa.Column("import_batch_id", sa.CHAR(36)),
        sa.Column("recurring_hint", sa.Boolean(), nullable=False),
        sa.Column("is_fixed", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    for name, columns in (
        ("ix_transactions_profile_id", ["profile_id"]),
        ("ix_transactions_account_id", ["account_id"]),
        ("ix_transactions_import_batch_id", ["import_batch_id"]),
        ("ix_transactions_occurred_at", ["occurred_at"]),
        ("ix_transactions_profile_occurred", ["profile_id", "occurred_at"]),
    ):
        op.create_index(name, "transactions", columns)
    op.create_table(
        "audit_logs",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column("profile_id", sa.CHAR(36)),
        sa.Column("entity_type", sa.String(40), nullable=False),
        sa.Column("entity_id", sa.CHAR(36), nullable=False),
        sa.Column("action", sa.String(12), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("before_json", sa.Text()),
        sa.Column("after_json", sa.Text()),
    )
    for name, column in (
        ("ix_audit_logs_profile_id", "profile_id"),
        ("ix_audit_logs_entity_type", "entity_type"),
        ("ix_audit_logs_entity_id", "entity_id"),
    ):
        op.create_index(name, "audit_logs", [column])


def downgrade() -> None:
    op.drop_table("audit_logs")
    op.drop_table("transactions")
    op.drop_table("accounts")
    op.drop_table("categories")
    op.drop_table("profiles")
