"""Add recoverable deletion for financial records and imported files."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_recycle_bin"
down_revision: str | None = "0005_tax_profiles"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("transactions") as batch:
        batch.add_column(sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
        batch.create_index("ix_transactions_deleted_at", ["deleted_at"])
    with op.batch_alter_table("import_documents") as batch:
        batch.add_column(sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
        batch.create_index("ix_import_documents_deleted_at", ["deleted_at"])


def downgrade() -> None:
    with op.batch_alter_table("import_documents") as batch:
        batch.drop_index("ix_import_documents_deleted_at")
        batch.drop_column("deleted_at")
    with op.batch_alter_table("transactions") as batch:
        batch.drop_index("ix_transactions_deleted_at")
        batch.drop_column("deleted_at")
