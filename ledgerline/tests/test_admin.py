"""Chapter 13: the tenant admin's page and the signed audit export."""

import importlib.util
import json
from datetime import date, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

from app import keys
from app.models import AuditEvent, SsoConnection, User, UserSession, utcnow
from tests.helpers import client_for

_spec = importlib.util.spec_from_file_location(
    "verify_audit_export", Path(__file__).resolve().parent.parent / "scripts" / "verify_audit_export.py")
verifier = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(verifier)


@pytest.fixture()
def admin(db):
    session, users = db
    anita = User(tenant_id=users["clerk"].tenant_id, email="anita@acme.example", name="Anita", role="admin")
    session.add(anita)
    session.commit()
    return anita


def test_only_admins_reach_the_admin_page(db, admin):
    _, users = db
    assert client_for(users["approver"]).get("/admin").status_code == 403
    page = client_for(admin).get("/admin")
    assert page.status_code == 200 and "priya@acme.example" in page.text
    assert "meera@globex.example" not in page.text  # only their own organisation


def test_invite_change_role_and_the_last_admin_rule(db, admin):
    session, users = db
    client = client_for(admin)
    client.post("/admin/users", data={"email": "new@acme.example", "name": "New", "role": "clerk"})
    new = session.scalar(select(User).where(User.email == "new@acme.example"))
    assert new is not None and new.tenant_id == admin.tenant_id
    client.post(f"/admin/users/{users['clerk'].id}/role", data={"role": "approver"})
    session.expire_all()
    assert session.get(User, users["clerk"].id).role == "approver"
    r = client.post(f"/admin/users/{admin.id}/role", data={"role": "clerk"}, follow_redirects=False)
    assert "last+administrator" in r.headers["location"]
    session.expire_all()
    assert session.get(User, admin.id).role == "admin"
    actions = set(session.scalars(select(AuditEvent.action)))
    assert {"user_invited", "role_changed"} <= actions


def test_deactivating_someone_ends_their_sessions_at_once(db, admin):
    session, users = db
    priya = client_for(users["clerk"])
    assert priya.get("/invoices").status_code == 200
    client_for(admin).post(f"/admin/users/{users['clerk'].id}/deactivate")
    assert priya.get("/invoices", follow_redirects=False).status_code in (303, 401)
    assert session.scalar(select(UserSession).where(UserSession.user_id == users["clerk"].id)) is None
    with pytest.raises(Exception, match="deactivated"):
        client_for(users["clerk"])


def test_admins_cannot_touch_other_organisations(db, admin):
    _, users = db
    r = client_for(admin).post(f"/admin/users/{users['other_tenant'].id}/deactivate")
    assert r.status_code == 404


def test_roles_managed_by_sso_groups_are_not_edited_here(db, admin):
    session, users = db
    session.add(SsoConnection(tenant_id=admin.tenant_id, discovery_url="https://x/.well-known/openid-configuration",
                              client_id="c", client_secret_encrypted=keys.encrypt("s"), jit=False,
                              default_role="clerk", role_claim="groups", role_map={}, enforced=False))
    session.commit()
    r = client_for(admin).post(f"/admin/users/{users['clerk'].id}/role", data={"role": "approver"},
                               follow_redirects=False)
    assert "Change+them+there" in r.headers["location"]


def _export(client, fmt):
    today = date.today()
    return client.get("/admin/audit/export", params={"start": str(today - timedelta(days=1)), "end": str(today),
                                                      "format": fmt})


def test_audit_export_csv_and_signed_jsonl_that_detects_tampering(db, admin):
    session, users = db
    client = client_for(admin)
    client.post(f"/admin/users/{users['clerk'].id}/role", data={"role": "approver"})
    csv_body = _export(client, "csv").text
    assert csv_body.startswith("created_at,actor_email") and "role_changed" in csv_body
    assert "anita@acme.example" in csv_body

    body = _export(client, "jsonl").text
    key = client.get("/.well-known/ledgerline-signing-key").json()["public_key"]
    ok, message = verifier.verify_jsonl(body, key)
    assert ok, message
    lines = body.splitlines()
    assert len(lines) >= 3

    n = next(i for i, line in enumerate(lines) if "role_changed" in line)
    changed = lines.copy()
    changed[n] = changed[n].replace("role_changed", "role_unchanged")
    assert verifier.verify_jsonl("\n".join(changed), key) == (
        False, f"line {n + 1}: its content doesn't match its hash (the line was changed)")
    removed = [lines[0], *lines[2:]]
    assert "doesn't follow" in verifier.verify_jsonl("\n".join(removed), key)[1]
    forged = json.loads(lines[-1])
    forged["manifest"]["tenant"] = "Someone Else"
    assert "signature" in verifier.verify_jsonl("\n".join([*lines[:-1], json.dumps(forged)]), key)[1]
    other_key = keys.public_key_b64().replace(keys.public_key_b64()[:4], "AAAA")
    assert not verifier.verify_jsonl(body, other_key)[0]
    assert session.scalar(select(AuditEvent).where(AuditEvent.action == "audit_exported")) is not None


def test_the_signing_key_is_public(db):
    from fastapi.testclient import TestClient

    from app.main import app
    body = TestClient(app).get("/.well-known/ledgerline-signing-key").json()
    assert body["algorithm"] == "Ed25519" and body["key_id"] == keys.key_id()
    assert utcnow()  # (keeps the import list honest)
