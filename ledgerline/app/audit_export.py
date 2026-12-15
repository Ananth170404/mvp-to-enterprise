"""A tenant's audit log, exported in a form they can check (guide Chapter 13).

Enterprise customers ask for their audit log: for their auditors, for their
own security tools (a SIEM), and to keep beyond our retention. Two formats:

  csv     for people and spreadsheets
  jsonl   for tools, and *verifiable*: each line carries the hash of the line
          before it (a hash chain), and the last line is a manifest (tenant,
          period, count, final hash) signed with Ledgerline's Ed25519 key.
          scripts/verify_audit_export.py checks a file with only the public key
          (GET /.well-known/ledgerline-signing-key): a line changed, removed,
          reordered or added after export breaks the chain or the signature.

What the signature proves: this is exactly what Ledgerline exported. It
doesn't prove the database wasn't altered before the export; that's what the
insert-only grants are for (scripts/db_roles.sql), and, beyond that, writing
the chain at insert time or shipping events out as they happen.
"""

import csv
import hashlib
import io
import json
from collections.abc import Iterator
from datetime import UTC, date, datetime, time

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import keys
from app.models import AuditEvent, Tenant, User, utcnow

FORMAT = "ledgerline-audit-export/1"
GENESIS = "0" * 64
COLUMNS = ["created_at", "actor_email", "actor_id", "entity", "entity_id", "action", "before", "after", "id"]


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode()


def _bounds(start: date, end: date) -> tuple[datetime, datetime]:
    """[start, end] as whole UTC days."""
    return datetime.combine(start, time.min, UTC), datetime.combine(end, time.max, UTC)


def events(session: Session, tenant_id: str, start: date, end: date) -> Iterator[dict]:
    """The tenant's events in the period, oldest first, as plain dicts (row-level security applies)."""
    lo, hi = _bounds(start, end)
    emails = dict(session.execute(select(User.id, User.email).where(User.tenant_id == tenant_id)).all())
    rows = session.scalars(
        select(AuditEvent).where(AuditEvent.tenant_id == tenant_id, AuditEvent.created_at >= lo,
                                 AuditEvent.created_at <= hi)
        .order_by(AuditEvent.created_at, AuditEvent.id)
    )
    for e in rows:
        created = e.created_at if e.created_at.tzinfo else e.created_at.replace(tzinfo=UTC)
        yield {"id": e.id, "created_at": created.isoformat(), "actor_id": e.actor_id,
               "actor_email": emails.get(e.actor_id) if e.actor_id else "system", "entity": e.entity,
               "entity_id": e.entity_id, "action": e.action, "before": e.before, "after": e.after}


def to_csv(rows: Iterator[dict]) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=COLUMNS)
    writer.writeheader()
    for r in rows:
        writer.writerow({**r, "before": json.dumps(r["before"]) if r["before"] else "",
                         "after": json.dumps(r["after"]) if r["after"] else ""})
    return out.getvalue()


def to_signed_jsonl(rows: Iterator[dict], *, tenant: Tenant, start: date, end: date, exported_by: str) -> str:
    lines, prev, count = [], GENESIS, 0
    for r in rows:
        record = {**r, "seq": count + 1, "prev": prev}
        record["hash"] = hashlib.sha256(canonical(record)).hexdigest()
        lines.append(canonical(record).decode())
        prev, count = record["hash"], count + 1
    manifest = {"format": FORMAT, "tenant_id": tenant.id, "tenant": tenant.name, "from": start.isoformat(),
                "to": end.isoformat(), "events": count, "last_hash": prev, "exported_at": utcnow().isoformat(),
                "exported_by": exported_by, "key_id": keys.key_id()}
    lines.append(canonical({"manifest": manifest, "signature": keys.sign(canonical(manifest))}).decode())
    return "\n".join(lines) + "\n"
