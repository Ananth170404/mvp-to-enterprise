"""invoices.queued_at: when the extraction job was sent (Chapter 11).

An upload saves the invoice, then sends its job to the queue. If the queue
doesn't answer, the invoice is saved but never queued. queued_at tells the two
apart, so the worker can send the missing ones once the queue is back (a small
"outbox": app.maintenance.requeue_unsent).

Existing rows stay NULL. Any that are still "uploaded" are sent once more,
which is harmless: a job for an invoice that has moved on does nothing.

Revision ID: 0009
"""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("invoices", sa.Column("queued_at", sa.DateTime(timezone=True), nullable=True))
    # The worker looks for uploaded invoices with no queued_at every minute.
    op.create_index("ix_invoices_unqueued", "invoices", ["status_changed_at"],
                    postgresql_where=sa.text("status = 'uploaded' AND queued_at IS NULL"),
                    sqlite_where=sa.text("status = 'uploaded' AND queued_at IS NULL"))


def downgrade() -> None:
    op.drop_index("ix_invoices_unqueued", table_name="invoices")
    op.drop_column("invoices", "queued_at")
