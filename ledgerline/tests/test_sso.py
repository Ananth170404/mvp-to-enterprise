"""Chapter 13: customer single sign-on, against a fake customer identity provider.

As in test_auth.py, only the provider's network calls are replaced; Ledgerline's
own checks (state, nonce, signature, issuer, audience) and the connection's
rules (domains, tenant, provisioning, roles, enforcement) are real.
"""

import html
import time
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import auth, keys, sso
from app.main import app
from app.models import AuditEvent, SsoConnection, SsoDomain, User, UserSession, utcnow
from tests.helpers import client_for

ISSUER = "https://login.globex.example/realms/globex"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture()
def globex_sso(db, monkeypatch):
    """Globex's own provider, connected with globex.example verified. Set .claims for the next token."""
    session, users = db
    tenant_id = users["other_tenant"].tenant_id
    conn = SsoConnection(tenant_id=tenant_id, discovery_url=f"{ISSUER}/.well-known/openid-configuration",
                         client_id="ledgerline", client_secret_encrypted=keys.encrypt("globex-secret"), jit=True,
                         default_role="clerk", role_claim="groups",
                         role_map={"ap-approvers": "approver", "it-admins": "admin"}, enforced=False)
    session.add(conn)
    session.flush()
    session.add(SsoDomain(domain="globex.example", tenant_id=tenant_id, connection_id=conn.id,
                          verification_token="t", verified_at=utcnow(), verified_how="test"))
    session.add(SsoDomain(domain="globex-unverified.example", tenant_id=tenant_id, connection_id=conn.id,
                          verification_token="t2"))
    session.commit()

    class Fake:
        claims: dict = {}
        nonce: str | None = None

    fake = Fake()
    config = {"issuer": ISSUER, "authorization_endpoint": f"{ISSUER}/auth", "token_endpoint": f"{ISSUER}/token",
              "jwks_uri": f"{ISSUER}/certs"}
    provider = auth._Provider(conn.discovery_url)
    monkeypatch.setattr(provider, "config", lambda: config)
    monkeypatch.setattr(provider, "signing_key", lambda token: KEY.public_key())
    monkeypatch.setitem(auth._customer_providers, conn.discovery_url, provider)

    class TokenResponse:
        status_code = 200

        def json(self):
            now = int(time.time())
            claims = {"iss": ISSUER, "aud": "ledgerline", "iat": now, "exp": now + 300, "nonce": fake.nonce,
                      **fake.claims}
            return {"id_token": jwt.encode(claims, KEY, algorithm="RS256")}

    def token_endpoint(url, data, auth, timeout):
        assert url == config["token_endpoint"] and auth == ("ledgerline", "globex-secret")
        return TokenResponse()

    monkeypatch.setattr("app.auth.httpx.post", token_endpoint)
    fake.conn_id = conn.id
    return fake


def _sign_in(client: TestClient, fake, email: str, sub: str, groups: list[str]):
    r = client.get("/auth/login", params={"email": email}, follow_redirects=False)
    assert r.status_code == 303, r.text
    url = urlsplit(r.headers["location"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == f"{ISSUER}/auth"  # Globex's provider, not ours
    query = parse_qs(url.query)
    assert query["login_hint"] == [email]
    fake.nonce = query["nonce"][0]
    fake.claims = {"sub": sub, "email": email, "name": email.split("@")[0].title(), "groups": groups}
    return client.get("/auth/callback", params={"code": "c", "state": query["state"][0]}, follow_redirects=False)


def _user(session, email):
    session.expire_all()
    return session.scalar(select(User).where(User.email == email))


def test_existing_user_signs_in_through_their_company_and_is_linked(db, globex_sso):
    session, users = db
    client = TestClient(app)
    r = _sign_in(client, globex_sso, "meera@globex.example", "meera-sub", ["ap-approvers"])
    assert r.status_code == 303 and client.get("/invoices").status_code == 200
    meera = _user(session, "meera@globex.example")
    assert meera.id == users["other_tenant"].id and meera.oidc_subject == f"{ISSUER}|meera-sub"
    row = session.scalar(select(UserSession).where(UserSession.user_id == meera.id))
    assert row.method == "sso"
    # SSO sessions are shorter: someone removed at their company loses access within hours.
    lifetime = (row.expires_at - row.created_at).total_seconds() / 3600
    assert round(lifetime) == auth.settings.sso_session_hours


def test_new_people_are_provisioned_with_roles_from_their_groups(db, globex_sso):
    session, users = db
    _sign_in(TestClient(app), globex_sso, "ravi@globex.example", "ravi-sub", ["finance"])
    _sign_in(TestClient(app), globex_sso, "kiran@globex.example", "kiran-sub", ["finance", "it-admins"])
    ravi, kiran = _user(session, "ravi@globex.example"), _user(session, "kiran@globex.example")
    assert (ravi.role, kiran.role) == ("clerk", "admin")
    assert ravi.tenant_id == kiran.tenant_id == users["other_tenant"].tenant_id
    actions = session.scalars(select(AuditEvent.action).where(AuditEvent.entity_id == ravi.id)).all()
    assert "user_provisioned" in actions


def test_roles_follow_the_company_groups_at_every_sign_in(db, globex_sso):
    session, _ = db
    _sign_in(TestClient(app), globex_sso, "meera@globex.example", "meera-sub", ["ap-approvers"])
    _sign_in(TestClient(app), globex_sso, "meera@globex.example", "meera-sub", [])  # removed from the group
    assert _user(session, "meera@globex.example").role == "clerk"
    assert session.scalar(select(AuditEvent).where(AuditEvent.action == "role_synced")) is not None


def test_a_customer_provider_cannot_sign_in_someone_from_another_tenant(db, globex_sso):
    session, users = db
    # Globex's IT creates "priya@acme.example" in their own provider. The email
    # isn't routed there, and even a token claiming it is refused.
    r = TestClient(app).get("/auth/login", params={"email": "priya@acme.example"}, follow_redirects=False)
    assert ISSUER not in r.headers.get("location", "")
    client = TestClient(app)
    r = client.get("/auth/login", params={"email": "someone@globex.example"}, follow_redirects=False)
    query = parse_qs(urlsplit(r.headers["location"]).query)
    globex_sso.nonce = query["nonce"][0]
    globex_sso.claims = {"sub": "evil", "email": "priya@acme.example", "groups": ["it-admins"]}
    r = client.get("/auth/callback", params={"code": "c", "state": query["state"][0]}, follow_redirects=False)
    assert r.status_code == 403 and "can't be used for this email" in html.unescape(r.text)
    assert _user(session, "priya@acme.example").oidc_subject is None
    assert session.scalar(select(UserSession).where(UserSession.user_id == users["clerk"].id)) is None


def test_unverified_domains_are_not_routed(db, globex_sso):
    r = TestClient(app).get("/auth/login", params={"email": "x@globex-unverified.example"}, follow_redirects=False)
    assert ISSUER not in r.headers.get("location", "")


def test_enforced_sso_refuses_other_sign_ins_for_that_tenant_only(db, globex_sso):
    session, users = db
    conn = session.get(SsoConnection, globex_sso.conn_id)
    conn.enforced = True
    session.commit()
    client = TestClient(app)
    r = client.post("/login", data={"user_id": users["other_tenant"].id}, follow_redirects=False)
    assert r.status_code in (400, 403)  # dev login: refused (CSRF or SSO rule), never a session
    with pytest.raises(auth.SignInFailed, match="single sign-on"):
        client_for(users["other_tenant"])
    client_for(users["clerk"])  # Acme doesn't enforce SSO
    assert _sign_in(TestClient(app), globex_sso, "meera@globex.example", "m", ["ap-approvers"]).status_code == 303


def test_enforcing_ends_existing_non_sso_sessions(db, globex_sso):
    session, users = db
    client_for(users["other_tenant"])
    client_for(users["clerk"])
    ended = sso.revoke_sessions(session, users["other_tenant"].tenant_id, except_method="sso")
    session.commit()
    assert ended == 1
    assert session.scalar(select(UserSession).where(UserSession.user_id == users["clerk"].id)) is not None


def test_deactivated_people_cannot_sign_in_even_through_sso(db, globex_sso):
    session, users = db
    meera = session.get(User, users["other_tenant"].id)
    meera.disabled_at = utcnow()
    session.commit()
    r = _sign_in(TestClient(app), globex_sso, "meera@globex.example", "meera-sub", ["ap-approvers"])
    assert r.status_code == 403 and "deactivated" in r.text


def test_client_secrets_are_encrypted_at_rest(db, globex_sso):
    session, _ = db
    conn = session.get(SsoConnection, globex_sso.conn_id)
    assert "globex-secret" not in conn.client_secret_encrypted
    assert sso.client_secret(conn) == "globex-secret"


def test_signing_out_does_not_sign_them_out_of_their_company(db, globex_sso):
    client = TestClient(app)
    _sign_in(client, globex_sso, "meera@globex.example", "meera-sub", ["ap-approvers"])
    from tests.helpers import csrf_for
    r = client.post("/logout", data={"csrf_token": csrf_for(client)}, follow_redirects=False)
    assert r.headers["location"] == "/login"


def test_an_unreachable_provider_is_a_503_not_a_500(db, globex_sso, monkeypatch):
    import httpx as real_httpx
    session, _ = db
    provider = auth._Provider("http://idp.invalid/.well-known/openid-configuration")
    monkeypatch.setitem(auth._customer_providers, provider.url, provider)
    conn = session.get(SsoConnection, globex_sso.conn_id)
    conn.discovery_url = provider.url
    session.commit()

    def refused(*a, **k):
        raise real_httpx.ConnectError("Connection refused")

    monkeypatch.setattr("app.auth.httpx.get", refused)
    r = TestClient(app).get("/auth/login", params={"email": "meera@globex.example"}, follow_redirects=False)
    assert r.status_code == 503 and "isn" in r.text and "responding" in r.text
