"""Plans and metering (Chapter 12): tenants.plan and the usage_events ledger.

Existing tenants are put on Pro: introducing plans mustn't take away anything
a customer already uses (the agent is a Pro feature), so they keep everything
until someone decides otherwise with `python -m app.metering set-plan`. New
tenants start on the trial. usage_events gets the same row-level
security as every tenant table, and the app's database user can't update or
delete its rows (scripts/db_roles.sql): the meter is insert-only.

Revision ID: 0010
"""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

CURRENT = "current_setting('app.tenant_id', true)"


def upgrade() -> None:
    op.add_column("tenants", sa.Column("plan", sa.String(length=20), nullable=False, server_default="pro"))
    with op.batch_alter_table("tenants") as batch:
        batch.alter_column("plan", server_default="trial", existing_type=sa.String(length=20), existing_nullable=False)
    op.create_table(
        "usage_events",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("tenant_id", sa.String(length=36), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("kind", sa.String(length=30), nullable=False),
        sa.Column("ref", sa.String(length=36), nullable=True),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("period", sa.String(length=7), nullable=False),
        sa.Column("plan", sa.String(length=20), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "kind", "ref"),
    )
    op.create_index("ix_usage_events_tenant_period", "usage_events", ["tenant_id", "period", "kind"])

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("ALTER TABLE usage_events ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON usage_events "
                   f"USING (tenant_id = {CURRENT}) WITH CHECK (tenant_id = {CURRENT})")
        # Insert-only for the app (also in scripts/db_roles.sql, for new databases).
        has_app_user = bind.execute(sa.text("SELECT 1 FROM pg_roles WHERE rolname = 'ledgerline_app'")).first()
        if has_app_user:
            op.execute("REVOKE UPDATE, DELETE ON usage_events FROM ledgerline_app")


def downgrade() -> None:
    op.drop_table("usage_events")
    op.drop_column("tenants", "plan")
