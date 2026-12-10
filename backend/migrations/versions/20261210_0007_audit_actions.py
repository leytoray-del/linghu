"""audit entries describe actions

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-10 12:00:00

Three nullable columns and an index are added to audit_logs. The entries written before this release
described database rows rather than actions; with the administrator's agreement they are removed, and they
are the only rows this migration deletes. No other table is touched.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("audit_logs", sa.Column("summary", sa.String(length=300), nullable=True))
    op.add_column("audit_logs", sa.Column("details", sa.JSON(), nullable=True))
    op.add_column("audit_logs", sa.Column("link", sa.String(length=200), nullable=True))
    op.create_index("ix_audit_logs_action", "audit_logs", ["action"])
    op.execute("DELETE FROM audit_logs WHERE summary IS NULL")


def downgrade() -> None:
    op.drop_index("ix_audit_logs_action", table_name="audit_logs")
    with op.batch_alter_table("audit_logs") as batch_op:
        batch_op.drop_column("link")
        batch_op.drop_column("details")
        batch_op.drop_column("summary")
