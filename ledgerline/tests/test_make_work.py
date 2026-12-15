"""scripts/make_work: queues one re-extraction job per invoice in review (Chapter 11)."""

import sys

from tests.helpers import client_for, first, upload
from tests.test_jobs import queue  # noqa: F401 (the fixture)


def test_make_work_queues_one_job_per_invoice_in_review(db, manifest, queue, monkeypatch, capsys):  # noqa: F811
    session, users = db
    client, url, _, worker = queue
    browser = client_for(users["clerk"])
    for kind in ("clean", "po_mismatch"):
        upload(browser, first(manifest, kind))
    while worker.poll_once(wait_seconds=0):
        pass  # extract both: they're now in review

    from scripts import make_work
    monkeypatch.setattr(sys, "argv", ["make_work", "--count", "5"])
    make_work.main()
    assert "Queued 2 re-extraction job(s) (only 2 invoices" in capsys.readouterr().out
    waiting = client.get_queue_attributes(QueueUrl=url, AttributeNames=["ApproximateNumberOfMessages"])
    assert waiting["Attributes"]["ApproximateNumberOfMessages"] == "2"
    assert worker.poll_once(wait_seconds=0) == 1  # a worker runs it like any job
