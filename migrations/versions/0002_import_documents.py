"""Add document import and extraction provenance."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_import_documents"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "import_documents",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column(
            "profile_id",
            sa.CHAR(36),
            sa.ForeignKey("profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("account_id", sa.CHAR(36), sa.ForeignKey("accounts.id")),
        sa.Column("transaction_id", sa.CHAR(36), sa.ForeignKey("transactions.id")),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("media_type", sa.String(100), nullable=False),
        sa.Column("content_sha256", sa.String(64), nullable=False, unique=True),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("document_kind", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("extractor", sa.String(80), nullable=False),
        sa.Column("raw_text", sa.Text(), nullable=False),
        sa.Column("vendor", sa.String(180)),
        sa.Column("document_date", sa.DateTime(timezone=True)),
        sa.Column("total", sa.Numeric(19, 4)),
        sa.Column("tax", sa.Numeric(19, 4)),
        sa.Column("currency", sa.String(3)),
        sa.Column("confidence", sa.Numeric(5, 4), nullable=False),
        sa.Column("warnings_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    for column in ("profile_id", "account_id", "transaction_id", "content_sha256"):
        op.create_index(f"ix_import_documents_{column}", "import_documents", [column])


def downgrade() -> None:
    op.drop_table("import_documents")
