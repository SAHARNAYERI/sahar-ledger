"""QMA Insight business workspaces and deterministic analytics.

Revision ID: 0008
Revises: 0007
"""

import sqlalchemy as sa
from alembic import op

revision = "0008_qma_insight_business"
down_revision = "0007_recommendation_decisions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column("email", sa.String(320), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)
    op.create_table(
        "workspaces",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("owner_id", sa.CHAR(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("plan", sa.String(24), nullable=False),
        sa.Column("credits", sa.Integer(), nullable=False),
        sa.Column("access_status", sa.String(20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_workspaces_owner_id", "workspaces", ["owner_id"])
    op.create_table(
        "memberships",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column("workspace_id", sa.CHAR(36), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("user_id", sa.CHAR(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("role", sa.String(20), nullable=False),
    )
    op.create_index("ix_memberships_workspace_id", "memberships", ["workspace_id"])
    op.create_index("ix_memberships_user_id", "memberships", ["user_id"])
    op.create_index(
        "uq_membership_workspace_user", "memberships", ["workspace_id", "user_id"], unique=True
    )
    op.create_table(
        "products",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column("workspace_id", sa.CHAR(36), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("sku", sa.String(100), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("category", sa.String(120)),
        sa.Column("unit_cost", sa.Numeric(19, 4), nullable=False),
        sa.Column("list_price", sa.Numeric(19, 4), nullable=False),
        sa.Column("stock_on_hand", sa.Numeric(19, 4), nullable=False),
        sa.Column("reorder_point", sa.Numeric(19, 4), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_products_workspace_id", "products", ["workspace_id"])
    op.create_index("uq_product_workspace_sku", "products", ["workspace_id", "sku"], unique=True)
    op.create_table(
        "business_events",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column("workspace_id", sa.CHAR(36), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("product_id", sa.CHAR(36), sa.ForeignKey("products.id")),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("quantity", sa.Numeric(19, 4), nullable=False),
        sa.Column("unit_amount", sa.Numeric(19, 4), nullable=False),
        sa.Column("unit_cost", sa.Numeric(19, 4), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("source_ref", sa.String(255)),
        sa.Column("confidence", sa.Numeric(5, 4), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_business_events_workspace_id", "business_events", ["workspace_id"])
    op.create_index("ix_business_events_occurred_at", "business_events", ["occurred_at"])
    op.create_index(
        "ix_business_event_workspace_date", "business_events", ["workspace_id", "occurred_at"]
    )
    op.create_table(
        "business_snapshots",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column("workspace_id", sa.CHAR(36), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("label", sa.String(120), nullable=False),
        sa.Column("metrics_json", sa.Text(), nullable=False),
        sa.Column("evidence_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_business_snapshots_workspace_id", "business_snapshots", ["workspace_id"])
    op.create_table(
        "business_audit_events",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column("workspace_id", sa.CHAR(36), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("actor_email", sa.String(320), nullable=False),
        sa.Column("action", sa.String(80), nullable=False),
        sa.Column("entity_type", sa.String(40), nullable=False),
        sa.Column("entity_id", sa.String(64), nullable=False),
        sa.Column("detail_json", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_business_audit_events_workspace_id", "business_audit_events", ["workspace_id"]
    )


def downgrade() -> None:
    for table in (
        "business_audit_events",
        "business_snapshots",
        "business_events",
        "products",
        "memberships",
        "workspaces",
        "users",
    ):
        op.drop_table(table)
