"""Customer single sign-on: each tenant can sign in through its own identity provider (guide Chapter 13).

Ledgerline's own sign-in (Chapter 7) is one identity provider for everyone.
An enterprise customer wants its staff to use the company's provider (Okta,
Entra ID, Google Workspace): one password, the company's MFA rules, and when
someone leaves, removing them there removes their access everywhere.

    "Sign in with your work email": meera@globex.example
       → globex.example is a verified domain of Globex's connection
       → the browser goes to Globex's provider, not Ledgerline's
       → back at /auth/callback, the ID token must come from THAT provider,
         for THAT connection's client, and the person can only ever land in
         Globex's tenant

The rules that keep one tenant's provider from signing anyone into another:
  * a connection only routes emails at domains verified for it
  * a person signing in through it can only be (or become) a user of its
    tenant, and only with an email at one of its domains
  * a user of a tenant that *enforces* SSO can't sign in any other way

Provisioning: with `jit`, a person the provider vouches for (right domain)
gets an account on first sign-in. Roles come from the provider's groups when
`role_claim`/`role_map` are set, at every sign-in, so changing someone's
group at the company changes their role here.

    python -m app.sso add --tenant "Globex Retail LLP" --domain globex.example \\
        --discovery-url http://keycloak:8180/realms/globex/.well-known/openid-configuration \\
        --client-id ledgerline --client-secret-env GLOBEX_SSO_CLIENT_SECRET \\
        --role-claim groups --map ap-approvers=approver --map it-admins=admin --jit
    python -m app.sso verify-domain globex.example --how "TXT record checked by <name>"
    python -m app.sso enforce "Globex Retail LLP"
    python -m app.sso show
"""

import argparse
import logging
import os
import secrets
import sys

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from app import audit, keys
from app.db import SessionLocal, set_tenant
from app.models import SsoConnection, SsoDomain, Tenant, User, UserSession, utcnow

log = logging.getLogger("ledgerline.sso")

ROLES = ("clerk", "approver", "admin")  # least to most privilege


class SsoRefused(Exception):
    """A sign-in this connection isn't allowed to complete; shown to the person."""


def domain_of(email: str) -> str:
    return email.rsplit("@", 1)[-1].strip().lower() if "@" in email else ""


def connection_for_email(session: Session, email: str) -> SsoConnection | None:
    """Home realm discovery: which customer provider, if any, handles this email."""
    row = session.get(SsoDomain, domain_of(email))
    if row is None or row.verified_at is None:
        return None
    return session.get(SsoConnection, row.connection_id)


def verified_domains(session: Session, connection: SsoConnection) -> set[str]:
    return set(session.scalars(select(SsoDomain.domain).where(
        SsoDomain.connection_id == connection.id, SsoDomain.verified_at.is_not(None))))


def has_connection(session: Session, tenant_id: str) -> bool:
    return session.scalar(select(SsoConnection.id).where(SsoConnection.tenant_id == tenant_id)) is not None


def enforced_for(session: Session, tenant_id: str) -> bool:
    return bool(session.scalar(select(SsoConnection.enforced).where(SsoConnection.tenant_id == tenant_id)))


def client_secret(connection: SsoConnection) -> str:
    return keys.decrypt(connection.client_secret_encrypted)


def role_from_claims(connection: SsoConnection, claims: dict) -> str:
    """The most privileged role any of the person's groups maps to, else the default."""
    if not connection.role_claim:
        return connection.default_role
    groups = claims.get(connection.role_claim) or []
    if isinstance(groups, str):
        groups = [groups]
    # Keycloak can send groups as paths ("/ap-approvers"); providers differ.
    names = {g.strip("/").rsplit("/", 1)[-1] for g in groups if isinstance(g, str)}
    mapped = [connection.role_map[g] for g in names if g in (connection.role_map or {})]
    return max(mapped, key=ROLES.index) if mapped else connection.default_role


def resolve_user(session: Session, connection: SsoConnection, claims: dict) -> User:
    """The Ledgerline user for a verified ID token from this connection's provider."""
    subject = f"{claims['iss']}|{claims['sub']}"
    email = (claims.get("email") or "").strip().lower()
    domains = verified_domains(session, connection)
    set_tenant(session, connection.tenant_id)

    user = session.scalar(select(User).where(User.oidc_subject == subject))
    if user is not None and user.tenant_id != connection.tenant_id:
        raise SsoRefused("This sign-in belongs to a different organisation.")
    if user is None:
        # The customer's provider is trusted for its own domains, and only those:
        # it can't vouch for addresses at someone else's.
        if domain_of(email) not in domains:
            log.warning("SSO sign-in for an email outside the connection's domains",
                        extra={"event": "sso_wrong_domain", "tenant_id": connection.tenant_id})
            raise SsoRefused("Your company's sign-in can't be used for this email address.")
        user = session.scalar(select(User).where(User.email == email))
        if user is not None and user.tenant_id != connection.tenant_id:
            raise SsoRefused("This email belongs to a different organisation in Ledgerline.")
        if user is None:
            if not connection.jit:
                raise SsoRefused("You've signed in, but you don't have a Ledgerline account yet. "
                                 "Ask an administrator at your company to invite you.")
            name = claims.get("name") or " ".join(filter(None, [claims.get("given_name"), claims.get("family_name")]))
            user = User(tenant_id=connection.tenant_id, email=email, name=name or email,
                        role=role_from_claims(connection, claims))
            session.add(user)
            session.flush()
            audit.record(session, tenant_id=user.tenant_id, actor_id=None, entity="user", entity_id=user.id,
                         action="user_provisioned", after={"email": email, "role": user.role, "via": "sso"})
            log.info("Provisioned a user on first SSO sign-in", extra={"event": "sso_jit", "user_id": user.id})
        # First SSO sign-in for this person: link (or move) their identity here.
        # Moving from Ledgerline's own sign-in is how an existing customer
        # switches to SSO; their history stays with the same user.
        before = user.oidc_subject
        user.oidc_subject = subject
        audit.record(session, tenant_id=user.tenant_id, actor_id=user.id, entity="user", entity_id=user.id,
                     action="identity_linked", before={"subject": before} if before else None,
                     after={"subject": subject, "via": "sso"})
    if user.disabled_at is not None:
        raise SsoRefused("Your Ledgerline account has been deactivated by your administrator.")
    # Roles follow the provider's groups, when the connection maps them.
    if connection.role_claim:
        role = role_from_claims(connection, claims)
        if role != user.role:
            audit.record(session, tenant_id=user.tenant_id, actor_id=None, entity="user", entity_id=user.id,
                         action="role_synced", before={"role": user.role}, after={"role": role, "via": "sso"})
            user.role = role
    return user


def revoke_sessions(session: Session, tenant_id: str, *, except_method: str | None = None,
                    user_id: str | None = None) -> int:
    """End sessions now: a user's, or a tenant's (except those signed in by `except_method`)."""
    users = select(User.id).where(User.tenant_id == tenant_id)
    if user_id:
        users = users.where(User.id == user_id)
    query = delete(UserSession).where(UserSession.user_id.in_(users))
    if except_method:
        query = query.where(UserSession.method != except_method)
    return session.execute(query).rowcount


# ---------------------------------------------------------------- command line (operators)


def _tenant(session: Session, name_or_id: str) -> Tenant:
    tenant = session.scalar(select(Tenant).where(or_(Tenant.id == name_or_id, Tenant.name == name_or_id)))
    if tenant is None:
        raise SystemExit(f"No tenant {name_or_id!r}.")
    set_tenant(session, tenant.id)
    return tenant


def add(args) -> None:
    secret = os.environ.get(args.client_secret_env or "")
    if not secret:
        raise SystemExit(f"Set the client secret in the environment variable {args.client_secret_env} "
                         "(not on the command line: it would end up in shell history).")
    role_map = {}
    for item in args.map or []:
        group, _, role = item.partition("=")
        if role not in ROLES:
            raise SystemExit(f"--map {item}: role must be one of {', '.join(ROLES)}")
        role_map[group] = role
    with SessionLocal() as session:
        tenant = _tenant(session, args.tenant)
        if session.scalar(select(SsoConnection).where(SsoConnection.tenant_id == tenant.id)):
            raise SystemExit(f"{tenant.name} already has a connection. Remove it first (`remove`).")
        conn = SsoConnection(tenant_id=tenant.id, discovery_url=args.discovery_url, client_id=args.client_id,
                             client_secret_encrypted=keys.encrypt(secret), jit=args.jit,
                             default_role=args.default_role, role_claim=args.role_claim, role_map=role_map,
                             enforced=False)
        session.add(conn)
        session.flush()
        for domain in args.domain:
            if session.get(SsoDomain, domain.lower()):
                raise SystemExit(f"{domain} is already claimed by another connection.")
            session.add(SsoDomain(domain=domain.lower(), tenant_id=tenant.id, connection_id=conn.id,
                                  verification_token=secrets.token_hex(16)))
        audit.record(session, tenant_id=tenant.id, actor_id=None, entity="sso_connection", entity_id=conn.id,
                     action="sso_added", after={"domains": args.domain, "client_id": args.client_id,
                                                "jit": args.jit, "role_map": role_map})
        session.commit()
        print(f"Added SSO for {tenant.name}. Domains are unverified; before they're used, ask the customer to")
        print("publish these DNS TXT records, check them, then run verify-domain:")
        for d in session.scalars(select(SsoDomain).where(SsoDomain.connection_id == conn.id)):
            print(f"  {d.domain}  TXT  ledgerline-verification={d.verification_token}")


def verify_domain(args) -> None:
    with SessionLocal() as session:
        row = session.get(SsoDomain, args.domain.lower())
        if row is None:
            raise SystemExit(f"No connection claims {args.domain}.")
        set_tenant(session, row.tenant_id)
        row.verified_at, row.verified_how = utcnow(), args.how
        audit.record(session, tenant_id=row.tenant_id, actor_id=None, entity="sso_domain", entity_id=row.connection_id,
                     action="sso_domain_verified", after={"domain": row.domain, "how": args.how})
        session.commit()
        print(f"{row.domain} verified ({args.how}).")


def set_enforced(args, enforced: bool) -> None:
    with SessionLocal() as session:
        tenant = _tenant(session, args.tenant)
        conn = session.scalar(select(SsoConnection).where(SsoConnection.tenant_id == tenant.id))
        if conn is None:
            raise SystemExit(f"{tenant.name} has no SSO connection.")
        conn.enforced = enforced
        ended = revoke_sessions(session, tenant.id, except_method="sso") if enforced else 0
        audit.record(session, tenant_id=tenant.id, actor_id=None, entity="sso_connection", entity_id=conn.id,
                     action="sso_enforced" if enforced else "sso_not_enforced", after={"sessions_ended": ended})
        session.commit()
        print(f"SSO {'enforced' if enforced else 'no longer enforced'} for {tenant.name}."
              + (f" Ended {ended} session(s) not signed in through SSO." if enforced else ""))


def remove(args) -> None:
    with SessionLocal() as session:
        tenant = _tenant(session, args.tenant)
        conn = session.scalar(select(SsoConnection).where(SsoConnection.tenant_id == tenant.id))
        if conn is None:
            raise SystemExit(f"{tenant.name} has no SSO connection.")
        session.execute(delete(SsoDomain).where(SsoDomain.connection_id == conn.id))
        session.delete(conn)
        audit.record(session, tenant_id=tenant.id, actor_id=None, entity="sso_connection", entity_id=conn.id,
                     action="sso_removed")
        session.commit()
        print(f"Removed SSO for {tenant.name}.")


def show(args) -> None:
    with SessionLocal() as session:
        for conn in session.scalars(select(SsoConnection)):
            tenant = session.get(Tenant, conn.tenant_id)
            domains = session.scalars(select(SsoDomain).where(SsoDomain.connection_id == conn.id)).all()
            print(f"{tenant.name}: client {conn.client_id} at {conn.discovery_url}")
            print(f"  enforced={conn.enforced} jit={conn.jit} default_role={conn.default_role} "
                  f"role_claim={conn.role_claim} role_map={conn.role_map}")
            for d in domains:
                state = f"verified {d.verified_at:%Y-%m-%d} ({d.verified_how})" if d.verified_at else "NOT verified"
                print(f"  {d.domain}: {state}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    a = sub.add_parser("add", help="connect a tenant to its identity provider")
    a.add_argument("--tenant", required=True)
    a.add_argument("--domain", action="append", required=True)
    a.add_argument("--discovery-url", required=True)
    a.add_argument("--client-id", required=True)
    a.add_argument("--client-secret-env", required=True, help="name of the environment variable holding the secret")
    a.add_argument("--jit", action="store_true", help="create accounts on first sign-in")
    a.add_argument("--default-role", default="clerk", choices=ROLES)
    a.add_argument("--role-claim", help="ID token claim with the person's groups, e.g. groups")
    a.add_argument("--map", action="append", help="GROUP=ROLE, repeatable")
    v = sub.add_parser("verify-domain")
    v.add_argument("domain")
    v.add_argument("--how", required=True, help="how ownership was checked, for the record")
    for name in ("enforce", "unenforce", "remove"):
        sub.add_parser(name).add_argument("tenant")
    sub.add_parser("show")
    args = parser.parse_args(argv)
    {"add": add, "verify-domain": verify_domain, "enforce": lambda a: set_enforced(a, True),
     "unenforce": lambda a: set_enforced(a, False), "remove": remove, "show": show}[args.command](args)
    sys.stdout.flush()


if __name__ == "__main__":
    main()
