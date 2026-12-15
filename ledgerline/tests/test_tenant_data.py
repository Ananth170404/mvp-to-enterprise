"""Chapter 13: a tenant's data exported, then deleted, with a certificate."""

import importlib.util
import json
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app import keys, tenant_data
from app.db import SessionLocal
from app.models import AuditEvent, DeletionRecord, Invoice, SsoConnection, Tenant, User
from app.storage import storage, tenant_prefix
from tests.helpers import client_for, upload

_spec = importlib.util.spec_from_file_location(
    "verify_audit_export", Path(__file__).resolve().parent.parent / "scripts" / "verify_audit_export.py")
verifier = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(verifier)


@pytest.fixture(autouse=True)
def _files_in_tmp(tmp_path, monkeypatch):
    monkeypatch.setattr(tenant_data, "DELETIONS", tmp_path / "deletions")
    monkeypatch.setattr(tenant_data, "EXPORTS", tmp_path / "exports")


@pytest.fixture()
def two_tenants_with_data(db, manifest):
    session, users = db
    acme_client, globex_client = client_for(users["clerk"]), client_for(users["other_tenant"])
    for item in manifest[:3]:
        upload(acme_client, item)
    for item in manifest[3:5]:
        upload(globex_client, item)
    globex_id = users["other_tenant"].tenant_id
    session.add(SsoConnection(tenant_id=globex_id, discovery_url="https://x/.well-known/openid-configuration",
                              client_id="c", client_secret_encrypted=keys.encrypt("very-secret"), jit=False,
                              default_role="clerk", role_claim=None, role_map={}, enforced=False))
    session.commit()
    return session, users, globex_id


def test_export_has_everything_of_one_tenant_and_nothing_else(two_tenants_with_data, tmp_path):
    session, users, globex_id = two_tenants_with_data
    path = tenant_data.export("Globex Retail LLP", tmp_path / "globex.zip")
    z = zipfile.ZipFile(path)
    manifest = json.loads(z.read("manifest.json"))
    assert manifest["tables"]["invoices"]["rows"] == 2 and len(manifest["files"]) == 2
    assert manifest["tables"]["invoice_lines"]["rows"] > 0
    for name in z.namelist():
        if name.startswith("tables/"):
            for line in z.read(name).decode().splitlines():
                row = json.loads(line)
                assert row.get("tenant_id", globex_id) == globex_id, name  # no other tenant's rows
    assert b"client_secret" not in z.read("tables/sso_connections.jsonl")
    assert "tables/sessions.jsonl" not in z.namelist()
    assert storage.get(tenant_data.STORED_EXPORTS + path.name) == path.read_bytes()  # kept off the task's disk
    sig = json.loads(z.read("manifest.sig"))
    assert verifier.signature_ok(keys.public_key_b64(), verifier.canonical(manifest), sig["signature"])
    for file, digest in manifest["files"].items():
        import hashlib
        assert hashlib.sha256(z.read(file)).hexdigest() == digest


def test_requesting_deletion_blocks_sign_in_and_purge_waits_for_the_grace_period(two_tenants_with_data):
    session, users, globex_id = two_tenants_with_data
    tenant_data.request_deletion("Globex Retail LLP")
    with pytest.raises(Exception, match="being closed"):
        client_for(users["other_tenant"])
    with pytest.raises(SystemExit, match="grace period"):
        tenant_data.purge(globex_id, session_factory=SessionLocal)
    tenant_data.cancel_deletion("Globex Retail LLP")
    client_for(users["other_tenant"])


def test_purge_deletes_every_row_and_file_and_certifies_it(two_tenants_with_data):
    session, users, globex_id = two_tenants_with_data
    acme_id = users["clerk"].tenant_id
    acme_before = session.scalar(select(func.count()).select_from(Invoice).where(Invoice.tenant_id == acme_id))
    acme_files = len(storage.list(tenant_prefix(acme_id)))
    assert storage.list(tenant_prefix(globex_id))
    with pytest.raises(SystemExit, match="wasn't requested"):
        tenant_data.purge(globex_id, grace_days=0, session_factory=SessionLocal)
    tenant_data.request_deletion(globex_id)
    result = tenant_data.purge(globex_id, grace_days=0, session_factory=SessionLocal)

    session.expire_all()
    assert session.get(Tenant, globex_id) is None
    assert tenant_data.remaining(session, globex_id) == {}
    assert storage.list(tenant_prefix(globex_id)) == []
    assert not storage._path(tenant_prefix(globex_id)).exists()  # no empty folder named after them
    assert result["files_deleted"] == 2 and result["rows_deleted"]["invoices"] == 2
    assert result["rows_deleted"]["audit_events"] > 0 and result["rows_deleted"]["users"] == 1
    # Acme untouched.
    assert session.scalar(select(func.count()).select_from(Invoice).where(Invoice.tenant_id == acme_id)) == acme_before
    assert len(storage.list(tenant_prefix(acme_id))) == acme_files
    assert session.scalar(select(User).where(User.email == "priya@acme.example")) is not None
    assert session.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.tenant_id == acme_id)) > 0
    # The certificate verifies, and only its hash stays in the database.
    text = Path(result["certificate"]).read_text()
    ok, message = verifier.verify_certificate(text, keys.public_key_b64())
    assert ok, message
    assert storage.get(tenant_data.STORED_CERTIFICATES + Path(result["certificate"]).name).decode() == text
    record = session.scalar(select(DeletionRecord).where(DeletionRecord.tenant_id == globex_id))
    assert record is not None and "Globex" not in json.dumps(record.counts)
    tampered = json.loads(text)
    tampered["certificate"]["files_deleted"] = 0
    assert not verifier.verify_certificate(json.dumps(tampered), keys.public_key_b64())[0]
