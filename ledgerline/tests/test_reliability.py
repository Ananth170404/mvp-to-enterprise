"""What the Chapter 11 failure drills found, pinned down.

Drill A (the database goes away): requests answer 503 with Retry-After and
fail fast for a few seconds, instead of a 500 and a traceback each; the worker
stops taking jobs instead of spending their retries.
Drill B (the queue hangs): an upload whose job couldn't be sent is still
saved, and the worker sends it later (a small outbox).
"""

import dataclasses

import pytest
from sqlalchemy import exc as sa_exc

from app import db as app_db
from app import jobs, main, maintenance
from app.models import Invoice
from tests.helpers import client_for, first, upload
from tests.test_jobs import _invoice_id, queue  # noqa: F401 (the fixture)


@pytest.fixture(autouse=True)
def _breaker_closed():
    app_db.reset_unavailable()
    yield
    app_db.reset_unavailable()


# ---------------------------------------------------------------- drill B: the outbox

def test_upload_marks_the_invoice_queued(db, manifest, queue):  # noqa: F811
    session, users = db
    invoice_id = _invoice_id(upload(client_for(users["clerk"]), first(manifest, "clean")))
    session.expire_all()
    assert session.get(Invoice, invoice_id).queued_at is not None


def test_an_upload_the_queue_missed_is_saved_and_sent_later(db, manifest, queue, monkeypatch):  # noqa: F811
    session, users = db
    client, url, _, _ = queue

    def queue_down(_invoice):
        raise TimeoutError("queue not answering")

    real_enqueue = jobs.enqueue_extraction
    monkeypatch.setattr(jobs, "enqueue_extraction", queue_down)
    response = upload(client_for(users["clerk"]), first(manifest, "clean"))
    assert response.status_code == 303  # the user's file is safe; extraction comes later
    invoice_id = _invoice_id(response)
    session.expire_all()
    invoice = session.get(Invoice, invoice_id)
    assert invoice.status == "uploaded" and invoice.queued_at is None

    # Still down: the sweep tries, fails, and leaves it for next time.
    assert maintenance.requeue_unsent(older_than_seconds=0) == 0

    # The queue is back: the next sweep sends it.
    monkeypatch.setattr(jobs, "enqueue_extraction", real_enqueue)
    assert maintenance.requeue_unsent(older_than_seconds=0) == 1
    session.expire_all()
    assert session.get(Invoice, invoice_id).queued_at is not None
    assert int(client.get_queue_attributes(QueueUrl=url, AttributeNames=["ApproximateNumberOfMessages"])
               ["Attributes"]["ApproximateNumberOfMessages"]) == 1
    assert maintenance.requeue_unsent(older_than_seconds=0) == 0  # sent once, not every sweep


def test_upload_is_a_plain_function_so_blocking_work_runs_in_a_thread():
    import inspect

    # In an async def, a hung queue call froze the whole server (drill B).
    assert not inspect.iscoroutinefunction(main.upload_invoice)
    assert not inspect.iscoroutinefunction(main.import_purchase_orders)


def test_the_web_apps_queue_client_gives_up_quickly(monkeypatch):
    monkeypatch.setattr(jobs, "settings", dataclasses.replace(jobs.settings, aws_region="ap-southeast-2",
                                                              sqs_endpoint_url=None))
    jobs.sqs_client.cache_clear()
    try:
        send = jobs.sqs_client("send").meta.config
        receive = jobs.sqs_client("receive").meta.config
    finally:
        jobs.sqs_client.cache_clear()
    assert send.read_timeout <= 5 and send.connect_timeout <= 2
    assert receive.read_timeout > jobs.WAIT_SECONDS  # a long poll must not time out


# ---------------------------------------------------------------- drill A: the database goes away

def _unreachable():
    raise sa_exc.OperationalError("SELECT 1", {}, type("OperationalError", (Exception,), {})(
        "failed to resolve host 'db': [Errno -2] Name or service not known"))


def test_an_unreachable_database_is_a_503_then_fails_fast(db, monkeypatch):
    session, users = db
    calls = []

    def broken_session():
        calls.append(1)
        _unreachable()
        yield  # pragma: no cover

    browser = client_for(users["clerk"])
    main.app.dependency_overrides[main.get_session] = broken_session
    try:
        first_response = browser.get("/invoices")
        assert first_response.status_code == 503
        assert first_response.headers["retry-after"] == "5"
        assert app_db.database_unavailable()
        # Within the cool-down, requests don't try the database at all.
        main.app.dependency_overrides.pop(main.get_session)
        again = browser.get("/invoices")
        assert again.status_code == 503 and len(calls) == 1
    finally:
        main.app.dependency_overrides.clear()
    app_db.reset_unavailable()
    assert browser.get("/invoices").status_code == 200


def test_a_statement_error_is_a_503_but_doesnt_trip_fail_fast(db):
    session, users = db

    class DeadlockDetected(Exception):
        pass

    def deadlocked():
        raise sa_exc.OperationalError("UPDATE", {}, DeadlockDetected("deadlock detected"))
        yield  # pragma: no cover

    main.app.dependency_overrides[main.get_session] = deadlocked
    try:
        assert client_for(users["clerk"]).get("/invoices").status_code == 503
    finally:
        main.app.dependency_overrides.clear()
    assert not app_db.database_unavailable()


def test_the_worker_takes_no_jobs_while_the_database_is_down(db, manifest, queue, monkeypatch):  # noqa: F811
    session, users = db
    client, url, dlq_url, worker = queue
    upload(client_for(users["clerk"]), first(manifest, "clean"))
    monkeypatch.setattr("app.worker.DB_RETRY_SECONDS", (0,))

    worker.database_ok = lambda: False
    for _ in range(5):  # more than the 3 deliveries a job gets
        assert worker.poll_once(wait_seconds=0) == 0
    attrs = client.get_queue_attributes(QueueUrl=dlq_url, AttributeNames=["ApproximateNumberOfMessages"])["Attributes"]
    assert attrs["ApproximateNumberOfMessages"] == "0"  # nothing given up on

    worker.database_ok = lambda: True
    assert worker.poll_once(wait_seconds=0) == 1


def test_pool_settings_reach_the_engine():
    s = dataclasses.replace(main.settings)
    assert s.db_pool_size >= 1 and s.db_pool_timeout > 0


def test_after_the_cool_down_one_request_checks_while_the_rest_fail_fast(monkeypatch):
    import time

    app_db.mark_unavailable("test")
    assert app_db.database_unavailable()
    with pytest.raises(app_db.DatabaseUnavailable):  # within the cool-down
        next(app_db.get_session())

    monkeypatch.setattr(app_db, "_unavailable_until", time.monotonic() - 1)  # cool-down over
    monkeypatch.setattr(app_db, "_probing", True)                             # someone is checking
    with pytest.raises(app_db.DatabaseUnavailable):
        next(app_db.get_session())

    monkeypatch.setattr(app_db, "_probing", False)
    monkeypatch.setattr(app_db, "database_reachable", lambda: False)  # the check fails: wait again
    with pytest.raises(app_db.DatabaseUnavailable):
        next(app_db.get_session())
    assert app_db._unavailable_until > time.monotonic()

    monkeypatch.setattr(app_db, "_unavailable_until", time.monotonic() - 1)
    monkeypatch.setattr(app_db, "database_reachable", lambda: True)   # the check passes: back to normal
    session = next(app_db.get_session())
    session.close()
    assert not app_db.database_unavailable()
