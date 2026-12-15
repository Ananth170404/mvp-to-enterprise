"""Offboarding: give a customer all their data, then delete it and prove it (guide Chapter 13).

    python -m app.tenant_data export  "Globex Retail LLP"              → data/exports/<tenant>-<date>.zip
    python -m app.tenant_data request-deletion "Globex Retail LLP"     starts the grace period; nobody can sign in
    python -m app.tenant_data cancel-deletion  "Globex Retail LLP"
    python -m app.tenant_data purge <tenant id> [--grace-days N]       deletes everything, writes a signed certificate

Contracts with business customers (and India's DPDP Act, for personal data)
expect three things at the end: the customer gets their data back in a usable
form; it's then deleted, including files; and you can show that it was.

  export   Read as the app, inside the tenant (row-level security applies, so
           nothing of another tenant's can end up in the file). One JSON-lines
           file per table, the original documents, and a signed manifest with
           every file's SHA-256.
  request  Records the request, ends every session and blocks sign-in. The
           grace period (DELETION_GRACE_DAYS, 30) is for "we didn't mean it".
  purge    Runs as the schema owner, not the app: the app's database user
           can't delete audit or usage events, by design, and shouldn't be
           able to delete a whole tenant either. Deletes rows (children first),
           then files (every version, for S3), checks nothing is left, and
           writes a certificate listing what was deleted and what still exists
           elsewhere for a while (backups, logs).
"""

import argparse
import hashlib
import io
import json
import sys
import zipfile
from datetime import timedelta
from pathlib import Path

from sqlalchemy import create_engine, or_, select, text
from sqlalchemy.orm import Session, sessionmaker

from app import audit, keys, sso
from app.config import database_url_from_env, settings
from app.db import SessionLocal, set_tenant
from app.models import Base, DeletionRecord, Tenant, User, utcnow
from app.storage import storage, tenant_prefix

ROOT = Path(__file__).resolve().parent.parent
EXPORTS = ROOT / "data" / "exports"
DELETIONS = ROOT / "data" / "deletions"
# Copies in storage too: in AWS this runs as a one-off task whose disk vanishes
# when it stops (scripts/offboard.ps1). Exports expire there after 30 days (a
# lifecycle rule: an export is the customer's data, not ours to keep);
# certificates are kept.
STORED_EXPORTS = "offboarding/exports/"
STORED_CERTIFICATES = "offboarding/certificates/"

# Child tables without tenant_id: (foreign key column, parent table).
CHILDREN = {"invoice_lines": ("invoice_id", "invoices"), "po_lines": ("po_id", "purchase_orders"),
            "sessions": ("user_id", "users")}
NOT_EXPORTED = {"sessions"}  # live sign-in tokens (hashed) are nobody's business data
SECRET_COLUMNS = {"sso_connections": {"client_secret_encrypted"}}
NOT_TENANT_DATA = {"tenants", "login_requests", "rate_limits", "deletion_records"}


def _tables() -> list:
    """Every table holding a tenant's rows, parents before children."""
    return [t for t in Base.metadata.sorted_tables
            if t.name not in NOT_TENANT_DATA and ("tenant_id" in t.c or t.name in CHILDREN)]


def _where(table, tenant_id: str):
    if "tenant_id" in table.c:
        return table.c.tenant_id == tenant_id
    fk, parent = CHILDREN[table.name]
    parent_table = Base.metadata.tables[parent]
    return table.c[fk].in_(select(parent_table.c.id).where(parent_table.c.tenant_id == tenant_id))


def _find(session: Session, name_or_id: str) -> Tenant:
    tenant = session.scalar(select(Tenant).where(or_(Tenant.id == name_or_id, Tenant.name == name_or_id)))
    if tenant is None:
        raise SystemExit(f"No tenant {name_or_id!r}.")
    return tenant


def _jsonl(rows) -> bytes:
    return "".join(json.dumps(dict(r), default=str, ensure_ascii=False) + "\n" for r in rows).encode()


def _canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode()


# ---------------------------------------------------------------- export


def export(name_or_id: str, out: Path | None = None, session_factory=SessionLocal) -> Path:
    session = session_factory()
    try:
        tenant = _find(session, name_or_id)
        set_tenant(session, tenant.id)
        stamp = utcnow().strftime("%Y%m%dT%H%M%SZ")
        out = out or EXPORTS / f"{tenant.id}-{stamp}.zip"
        out.parent.mkdir(parents=True, exist_ok=True)
        manifest = {"format": "ledgerline-tenant-export/1", "tenant_id": tenant.id, "tenant": tenant.name,
                    "exported_at": utcnow().isoformat(), "tables": {}, "files": {}}
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
            tenant_row = {c.name: getattr(tenant, c.name) for c in Tenant.__table__.c}
            body = _jsonl([tenant_row])
            z.writestr("tables/tenant.jsonl", body)
            manifest["tables"]["tenant"] = {"rows": 1, "sha256": hashlib.sha256(body).hexdigest()}
            for table in _tables():
                if table.name in NOT_EXPORTED:
                    continue
                columns = [c for c in table.c if c.name not in SECRET_COLUMNS.get(table.name, set())]
                rows = session.execute(select(*columns).where(_where(table, tenant.id))).mappings().all()
                body = _jsonl(rows)
                z.writestr(f"tables/{table.name}.jsonl", body)
                manifest["tables"][table.name] = {"rows": len(rows), "sha256": hashlib.sha256(body).hexdigest()}
            for key in storage.list(tenant_prefix(tenant.id)):
                data = storage.get(key)
                path = "files/" + key.removeprefix(tenant_prefix(tenant.id))
                z.writestr(path, data)
                manifest["files"][path] = hashlib.sha256(data).hexdigest()
            z.writestr("README.txt", README)
            z.writestr("manifest.json", json.dumps(manifest, indent=2, default=str))
            z.writestr("manifest.sig", json.dumps({"key_id": keys.key_id(),
                                                   "signature": keys.sign(_canonical(manifest))}))
        out.write_bytes(buffer.getvalue())
        storage.put(STORED_EXPORTS + out.name, buffer.getvalue(), "application/zip")
        audit.record(session, tenant_id=tenant.id, actor_id=None, entity="tenant", entity_id=tenant.id,
                     action="data_exported", after={"rows": sum(t["rows"] for t in manifest["tables"].values()),
                                                    "files": len(manifest["files"]),
                                                    "sha256": hashlib.sha256(buffer.getvalue()).hexdigest()})
        session.commit()
        return out
    finally:
        session.close()


README = """Your Ledgerline data

tables/<name>.jsonl   one JSON object per line, one file per table, every
                      column as stored (amounts in minor units: paise)
files/documents/      the original invoice files you uploaded, named by their
                      SHA-256
manifest.json         row counts and the SHA-256 of every file in this archive
manifest.sig          Ledgerline's Ed25519 signature over manifest.json
                      (canonical JSON: sorted keys, no spaces); the public key
                      is at /.well-known/ledgerline-signing-key

Omitted: sign-in sessions, and your SSO client secret.
"""


# ---------------------------------------------------------------- deletion


def request_deletion(name_or_id: str, session_factory=SessionLocal) -> Tenant:
    session = session_factory()
    try:
        tenant = _find(session, name_or_id)
        set_tenant(session, tenant.id)
        tenant.deletion_requested_at = utcnow()
        ended = sso.revoke_sessions(session, tenant.id)
        audit.record(session, tenant_id=tenant.id, actor_id=None, entity="tenant", entity_id=tenant.id,
                     action="deletion_requested", after={"sessions_ended": ended,
                                                         "purge_after_days": settings.deletion_grace_days})
        session.commit()
        return tenant
    finally:
        session.close()


def cancel_deletion(name_or_id: str, session_factory=SessionLocal) -> Tenant:
    session = session_factory()
    try:
        tenant = _find(session, name_or_id)
        set_tenant(session, tenant.id)
        tenant.deletion_requested_at = None
        audit.record(session, tenant_id=tenant.id, actor_id=None, entity="tenant", entity_id=tenant.id,
                     action="deletion_cancelled")
        session.commit()
        return tenant
    finally:
        session.close()


def owner_sessions() -> sessionmaker:
    url = database_url_from_env("MIGRATION_")
    if not url:
        raise SystemExit("Purging runs as the schema owner: set MIGRATION_DATABASE_URL (or MIGRATION_DB_*).")
    return sessionmaker(bind=create_engine(url))


def remaining(session: Session, tenant_id: str) -> dict[str, int]:
    counts = {t.name: session.scalar(select(text("count(*)")).select_from(t).where(_where(t, tenant_id)))
              for t in _tables()}
    counts["tenants"] = session.scalar(select(text("count(*)")).select_from(Tenant.__table__)
                                       .where(Tenant.__table__.c.id == tenant_id))
    return {k: v for k, v in counts.items() if v}


def purge(tenant_id: str, *, grace_days: int | None = None, session_factory=None) -> dict:
    grace = settings.deletion_grace_days if grace_days is None else grace_days
    if settings.is_production and grace < settings.deletion_grace_days:
        raise SystemExit("The grace period can't be shortened in production.")
    session = (session_factory or owner_sessions())()
    try:
        tenant = session.get(Tenant, tenant_id)
        if tenant is None:
            raise SystemExit(f"No tenant with ID {tenant_id!r} (purge takes the ID, not the name, on purpose).")
        if tenant.deletion_requested_at is None:
            raise SystemExit("Deletion wasn't requested for this tenant (request-deletion first).")
        requested = tenant.deletion_requested_at
        requested = requested if requested.tzinfo else requested.replace(tzinfo=utcnow().tzinfo)
        if utcnow() < requested + timedelta(days=grace):
            raise SystemExit(f"Still in the grace period until {requested + timedelta(days=grace):%Y-%m-%d %H:%M} UTC.")
        name = tenant.name
        user_ids = list(session.scalars(select(User.id).where(User.tenant_id == tenant_id)))

        # Rows: children before parents, the tenant last, all in one transaction.
        # The audit log's trigger allows deleting this tenant's events, and
        # only theirs, in this transaction only (migration 0011).
        if session.bind.dialect.name == "postgresql":
            session.execute(text("SELECT set_config('ledgerline.purging_tenant', :t, true)"), {"t": tenant_id})
        deleted = {}
        for table in reversed(_tables()):
            deleted[table.name] = session.execute(table.delete().where(_where(table, tenant_id))).rowcount
        rate_limits = Base.metadata.tables["rate_limits"]
        for uid in user_ids:
            session.execute(rate_limits.delete().where(rate_limits.c.key.like(f"%:{uid}")))
        session.delete(tenant)
        session.flush()
        left = remaining(session, tenant_id)
        if left:
            raise SystemExit(f"Rows still present after deleting: {left}. Nothing was committed.")
        session.commit()

        # Files: after the rows are gone (a re-run finds no tenant, so files
        # are deleted by `purge-files` if this step fails).
        files = storage.delete_prefix(tenant_prefix(tenant_id))
        files_left = len(storage.list(tenant_prefix(tenant_id)))

        purged_at = utcnow()
        certificate = {
            "format": "ledgerline-deletion-certificate/1",
            "tenant_id": tenant_id, "tenant": name,
            "requested_at": requested.isoformat(), "purged_at": purged_at.isoformat(),
            "rows_deleted": {k: v for k, v in sorted(deleted.items()) if v} | {"tenants": 1},
            "rows_deleted_total": sum(deleted.values()) + 1,
            "files_deleted": files,
            "verified": {"rows_remaining": 0, "files_remaining": files_left},
            "still_held_elsewhere": [
                f"Database backups: until {(purged_at + timedelta(days=settings.backup_retention_days)):%Y-%m-%d}, "
                "when the last backup taken before this deletion expires. Backups aren't restored for one tenant.",
                "Application logs: IDs and event names, no invoice content, until the log retention period ends.",
                "Model provider: invoice content sent for extraction, under the provider's API data terms.",
            ],
            "key_id": keys.key_id(),
        }
        signed = {"certificate": certificate, "signature": keys.sign(_canonical(certificate))}
        body = json.dumps(signed, indent=2, default=str).encode()
        DELETIONS.mkdir(parents=True, exist_ok=True)
        path = DELETIONS / f"{tenant_id}.json"
        path.write_bytes(body)
        storage.put(STORED_CERTIFICATES + path.name, body, "application/json")
        session.add(DeletionRecord(tenant_id=tenant_id, requested_at=requested, purged_at=purged_at,
                                   counts=certificate["rows_deleted"], certificate_sha256=hashlib.sha256(body).hexdigest()))
        session.commit()
        return {"certificate": path, **certificate}
    finally:
        session.close()


def purge_files(tenant_id: str) -> int:
    """Finish a purge whose file step failed. Only for a tenant whose rows are gone."""
    with owner_sessions()() as session:
        if session.get(Tenant, tenant_id) is not None:
            raise SystemExit("That tenant still exists; use purge.")
    return storage.delete_prefix(tenant_prefix(tenant_id))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    e = sub.add_parser("export")
    e.add_argument("tenant")
    e.add_argument("--out", type=Path)
    for name in ("request-deletion", "cancel-deletion"):
        sub.add_parser(name).add_argument("tenant")
    p = sub.add_parser("purge")
    p.add_argument("tenant_id")
    p.add_argument("--grace-days", type=int, help="override DELETION_GRACE_DAYS (not shorter, in production)")
    sub.add_parser("purge-files").add_argument("tenant_id")
    args = parser.parse_args(argv)
    if args.command == "export":
        path = export(args.tenant, args.out)
        manifest = json.loads(zipfile.ZipFile(path).read("manifest.json"))
        rows = sum(t["rows"] for t in manifest["tables"].values())
        print(f"Exported {manifest['tenant']}: {rows} rows in {len(manifest['tables'])} tables, "
              f"{len(manifest['files'])} files → {path} ({path.stat().st_size:,} bytes); "
              f"stored as {STORED_EXPORTS}{path.name}")
    elif args.command == "request-deletion":
        tenant = request_deletion(args.tenant)
        print(f"Deletion requested for {tenant.name} ({tenant.id}). Sign-in is blocked. "
              f"Purge from {(tenant.deletion_requested_at + timedelta(days=settings.deletion_grace_days)):%Y-%m-%d}.")
    elif args.command == "cancel-deletion":
        print(f"Deletion cancelled for {cancel_deletion(args.tenant).name}.")
    elif args.command == "purge":
        result = purge(args.tenant_id, grace_days=args.grace_days)
        print(f"Purged {result['tenant']}: {result['rows_deleted_total']} rows, {result['files_deleted']} files. "
              f"Remaining: {result['verified']}.")
        for table, n in result["rows_deleted"].items():
            print(f"  {table:<18} {n:>6}")
        print(f"Certificate: {result['certificate']}; stored as {STORED_CERTIFICATES}{result['certificate'].name}")
    else:
        print(f"Deleted {purge_files(args.tenant_id)} files.")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
