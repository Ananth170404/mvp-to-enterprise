"""model routing and prompt-injection signals

Revision ID: 0007
Revises: 0006

Chapter 9. extraction_runs records which part of the model route made each
call (primary, escalation, fallback) and why; invoices keep the signs that
their document tried to instruct the model. Both nullable or defaulted, so the
old code keeps working while this runs (expand, guide 2.6).
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("extraction_runs", sa.Column("route_role", sa.String(length=20), nullable=True))
    op.add_column("extraction_runs", sa.Column("route_reason", sa.String(length=200), nullable=True))
    op.add_column("invoices", sa.Column("document_signals", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("invoices", "document_signals")
    op.drop_column("extraction_runs", "route_reason")
    op.drop_column("extraction_runs", "route_role")
