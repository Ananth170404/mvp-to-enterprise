"""Enterprise readiness (Chapter 13): customer SSO, deactivated users, offboarding.

  sso_connections, sso_domains   a tenant's own identity provider, and the
                                 verified email domains routed to it
  login_requests.connection_id   which provider a sign-in went to
  users.disabled_at              deactivated by a tenant admin
  tenants.deletion_requested_at  offboarding has started
  deletion_records               proof of deletion, without customer data

The SSO tables are read before anyone has signed in, so (like tenants and
users) they aren't under row-level security; client secrets are encrypted.

The audit log's append-only trigger (0001) gets one exception: deleting a
whole tenant's events, in a transaction that names that tenant in
`ledgerline.purging_tenant` (app/tenant_data.py purge, run as the schema
owner; the app's user has no DELETE on the table at all).

Revision ID: 0011
"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


BLOCK_ALL = """
CREATE OR REPLACE FUNCTION audit_events_block_changes() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit_events is append-only';
END;
$$ LANGUAGE plpgsql;
"""

ALLOW_TENANT_PURGE = """
CREATE OR REPLACE FUNCTION audit_events_block_changes() RETURNS trigger AS $$
BEGIN
    -- Offboarding (Chapter 13): only DELETE, only rows of the tenant this
    -- transaction is purging (set with set_config(..., true), so it ends with it).
    IF TG_OP = 'DELETE' AND OLD.tenant_id = current_setting('ledgerline.purging_tenant', true) THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION 'audit_events is append-only';
END;
$$ LANGUAGE plpgsql;
"""


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute(ALLOW_TENANT_PURGE)
    op.create_table(
        "sso_connections",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("tenant_id", sa.String(length=36), sa.ForeignKey("tenants.id"), nullable=False, unique=True),
        sa.Column("discovery_url", sa.String(length=500), nullable=False),
        sa.Column("client_id", sa.String(length=255), nullable=False),
        sa.Column("client_secret_encrypted", sa.Text(), nullable=False),
        sa.Column("jit", sa.Boolean(), nullable=False),
        sa.Column("default_role", sa.String(length=20), nullable=False),
        sa.Column("role_claim", sa.String(length=100), nullable=True),
        sa.Column("role_map", sa.JSON(), nullable=False),
        sa.Column("enforced", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "sso_domains",
        sa.Column("domain", sa.String(length=253), primary_key=True),
        sa.Column("tenant_id", sa.String(length=36), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("connection_id", sa.String(length=36),
                  sa.ForeignKey("sso_connections.id", ondelete="CASCADE"), nullable=False),
        sa.Column("verification_token", sa.String(length=64), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("verified_how", sa.String(length=300), nullable=True),
    )
    op.add_column("login_requests", sa.Column("connection_id", sa.String(length=36), nullable=True))
    op.add_column("users", sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("tenants", sa.Column("deletion_requested_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "deletion_records",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("purged_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("counts", sa.JSON(), nullable=False),
        sa.Column("certificate_sha256", sa.String(length=64), nullable=False),
    )
    op.create_index("ix_deletion_records_tenant_id", "deletion_records", ["tenant_id"])


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute(BLOCK_ALL)
    op.drop_index("ix_deletion_records_tenant_id", table_name="deletion_records")
    op.drop_table("deletion_records")
    op.drop_column("tenants", "deletion_requested_at")
    op.drop_column("users", "disabled_at")
    op.drop_column("login_requests", "connection_id")
    op.drop_table("sso_domains")
    op.drop_table("sso_connections")
