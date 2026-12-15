"""Make work for the workers: queue re-extraction for invoices already saved (guide Chapter 11).

    python -m app.make_work --count 30

The same as pressing "Re-extract" on that many invoices: each gets one job,
which a worker runs exactly as it runs a new upload's. Nothing about the
invoices changes until a worker extracts them again. On staging this runs as a
one-off ECS task (scripts/make_work.ps1), inside the VPC, because uploading
needs a sign-in and staging's only sign-in is Cognito. It lives in app/, not
scripts/, because the production image contains only app/ (like app/drill.py).
"""

import argparse

from sqlalchemy import select

from app import jobs
from app.db import SessionLocal, set_tenant
from app.models import Invoice, Tenant


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--count", type=int, default=30)
    args = parser.parse_args()

    session = SessionLocal()
    tenant_ids = session.scalars(select(Tenant.id)).all()
    session.close()

    queued = 0
    for tenant_id in tenant_ids:
        if queued >= args.count:
            break
        session = SessionLocal()
        set_tenant(session, tenant_id)
        invoices = session.scalars(
            select(Invoice).where(Invoice.tenant_id == tenant_id,
                                  Invoice.status.in_(("needs_review", "extraction_failed")))
            .order_by(Invoice.created_at).limit(args.count - queued)
        ).all()
        for invoice in invoices:
            jobs.enqueue_extraction(invoice)
            queued += 1
        session.close()
    print(f"Queued {queued} re-extraction job(s)" + ("" if queued == args.count else
          f" (only {queued} invoices are in review or failed; upload more for a bigger batch)"))


if __name__ == "__main__":
    main()
