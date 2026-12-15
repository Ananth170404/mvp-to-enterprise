# Chapter 13, part 2: Enterprise features in practice

> **In this part:** Globex gets its own identity provider (a second Keycloak realm), and Ledgerline gets per-tenant SSO, a tenant admin page, a verifiable audit export, and tenant export and deletion. Real results: Globex's staff signed in through their company, two of them provisioned on first sign-in with roles from their groups; Globex's provider was refused when it claimed an Acme address; a person Globex disabled kept their open session, and only an admin deactivation ended it at once. A 99-event audit export verified, and one changed word was caught at line 86. Globex's data was exported (244 rows, 30 files), then deleted (246 rows, 30 files) with a signed certificate. Three things only the real runs found: the audit log's own trigger blocked the purge, five refused uploads had left files with no record, and a slow-starting provider turned every sign-in into a 500. Concepts are in [part 1](13-enterprise-readiness.md).

Run on 15 December 2026 on a Windows laptop (PowerShell 5, Docker Desktop, Keycloak 26.4.5). A few results come from my Linux workspace with Postgres and Keycloak, and are marked "(workspace)".

---

## Contents

- [13B.1 What changed in the code](#13b1-what-changed-in-the-code)
- [13B.2 Demo A: Globex signs in through its own provider](#13b2-demo-a-globex-signs-in-through-its-own-provider)
- [13B.3 Demo B: the admin page and a verifiable audit export](#13b3-demo-b-the-admin-page-and-a-verifiable-audit-export)
- [13B.4 Demo C: Globex leaves](#13b4-demo-c-globex-leaves)
- [13B.5 What went wrong](#13b5-what-went-wrong)
- [13B.6 Troubleshooting](#13b6-troubleshooting)
- [13B.7 Checklist](#13b7-checklist)

---

## 13B.1 What changed in the code

| File | What it does |
|---|---|
| [`app/sso.py`](../ledgerline/app/sso.py) | New. Connections and verified domains; which connection an email belongs to; the rules for who a connection may sign in (its tenant, its domains); JIT; roles from groups; enforcement; ending sessions. CLI: `add`, `verify-domain`, `enforce`, `unenforce`, `remove`, `show`. |
| [`app/auth.py`](../ledgerline/app/auth.py) | One provider per discovery URL; sign-in goes to Ledgerline's or the customer's; the callback uses the connection's client and rules; rules for everyone (deactivated, tenant closing, SSO enforced); SSO sessions last 4 hours; an unreachable provider is a 503. |
| [`app/keys.py`](../ledgerline/app/keys.py) | New. Encrypts customers' client secrets (Fernet); signs exports and certificates (Ed25519). Development keys outside production only. |
| [`app/admin.py`](../ledgerline/app/admin.py), [`admin.html`](../ledgerline/app/templates/admin.html) | New. The admin role's page: people, invite, role, deactivate, sign out everywhere, SSO status, audit export. The public signing key at `/.well-known/ledgerline-signing-key`. |
| [`app/audit_export.py`](../ledgerline/app/audit_export.py), [`scripts/verify_audit_export.py`](../ledgerline/scripts/verify_audit_export.py) | New. CSV and signed, hash-chained JSON lines; a standalone verifier for exports and certificates. |
| [`app/tenant_data.py`](../ledgerline/app/tenant_data.py) | New. `export`, `request-deletion`, `cancel-deletion`, `purge` (as the schema owner), `purge-files`. |
| [`app/storage.py`](../ledgerline/app/storage.py) | `list` and `delete_prefix`; for S3, deletes every version and delete marker. |
| [`app/main.py`](../ledgerline/app/main.py), [`login.html`](../ledgerline/app/templates/login.html) | "Work email" on the sign-in page; SSO sign-outs don't sign people out of their company; the admin pages; the quota lock taken before storing an upload. |
| Migration [`0011`](../ledgerline/migrations/versions/0011_enterprise.py) | `sso_connections`, `sso_domains`, `deletion_records`; `users.disabled_at`, `tenants.deletion_requested_at`, `login_requests.connection_id`; the audit trigger's purge exception. |
| [`deploy/keycloak/globex-realm.json`](../ledgerline/deploy/keycloak/globex-realm.json) | New. Globex's provider: Meera (ap-approvers), Ravi (finance), Kiran (it-admins), and a fake priya@acme.example. A `groups` claim in the ID token. |
| [`scripts/sso_check.py`](../ledgerline/scripts/sso_check.py) | New. Signs in as each person the way a browser would (both providers' pages), and reports where they landed; `--leaver` disables Ravi at Globex mid-session. |
| `app/seed.py`, realm | Anita, Acme's admin. |
| `.gitignore` | `data/exports/`, `data/deletions/`, `data/costs/`: an export *is* a customer's data. |
| Tests | `test_sso.py` (11), `test_admin.py` (7), `test_tenant_data.py` (3). 168 in all. |

---

## 13B.2 Demo A: Globex signs in through its own provider

### Setup

```powershell
docker compose up -d --build
docker compose up -d --force-recreate keycloak      # imports the "globex" realm
docker compose run --rm --no-deps -e GLOBEX_SSO_CLIENT_SECRET=globex-local-client-secret api python -m app.sso add --tenant "Globex Retail LLP" --domain globex.example --discovery-url http://keycloak:8180/realms/globex/.well-known/openid-configuration --client-id ledgerline --client-secret-env GLOBEX_SSO_CLIENT_SECRET --role-claim groups --map ap-approvers=approver --map it-admins=admin --jit
```
```
Added SSO for Globex Retail LLP. Domains are unverified; before they're used, ask the customer to
publish these DNS TXT records, check them, then run verify-domain:
  globex.example  TXT  ledgerline-verification=96547fcf00cba71dc9741e2cce56b736
```

`RATE_LIMITS` in `.env` got `signin=1000/600` for the demo: `sso_check` signs in about 12 times a run, and the normal limit is 30 per 10 minutes per address (my workspace hit it on the third run).

### Before the domain is verified (workspace)

The connection exists, but `globex.example` isn't routed to it:

```
meera@globex.example (Globex approver, existing user)   [ledgerline] the provider refused: Invalid username or password.
```

Typing a Globex address still goes to Ledgerline's own sign-in, which doesn't know Globex's passwords. An unverified claim routes nothing.

### Verified

```powershell
docker compose run --rm --no-deps api python -m app.sso verify-domain globex.example --how "local demo: TXT record not checked"
docker compose run --rm api python -m scripts.sso_check
```
```
meera@globex.example (Globex approver, existing user)            [globex] signed in as Meera (Globex approver) · approver
ravi@globex.example (Globex finance, new)                        [globex] signed in as Ravi Globex · clerk
kiran@globex.example (Globex IT admin, new)                      [globex] signed in as Kiran Globex · admin
priya@acme.example (Globex's provider claiming an Acme address)  [globex] Ledgerline refused (HTTP 403): Your company's sign-in can't be used for this email address.
meera@globex.example (Meera through Ledgerline's own sign-in)    [ledgerline] Ledgerline refused (HTTP 403): Your organisation signs in to Ledgerline with single sign-on. Use "Sign in with your work email".
priya@acme.example (Acme clerk, Ledgerline's own sign-in)        [ledgerline] signed in as Priya (AP clerk) · clerk
```

- **Meera** existed already (Chapter 7, linked to Ledgerline's own provider). Her first SSO sign-in moved her identity to Globex's provider, keeping her history; the audit log records the move.
- **Ravi and Kiran** didn't exist. They were created on first sign-in (JIT), as clerk (no mapped group) and admin (`it-admins`).
- **The Acme address from Globex's provider** is refused, though the token is validly signed by a provider Ledgerline trusts. Globex's provider is trusted for `globex.example`, and nothing else.
- **Acme** is untouched: Priya still uses Ledgerline's own sign-in.

### Roles follow the company's groups (workspace)

Meera was removed from `ap-approvers` in Globex's provider, then signed in again:

```
meera@globex.example  [globex] signed in as Meera (Globex approver) · clerk
```

The role changed at sign-in, with a `role_synced` audit event. Nobody at Ledgerline was asked.

### Enforced

```powershell
docker compose run --rm --no-deps api python -m app.sso enforce "Globex Retail LLP"
```
```
SSO enforced for Globex Retail LLP. Ended 1 session(s) not signed in through SSO.
```

The ended session was a development sign-in from an earlier chapter's demo. From now on, any other way in for Globex's people is refused.

### The leaver

```powershell
docker compose run --rm api python -m scripts.sso_check --leaver
```
```
ravi signs in:                          [globex] signed in as Ravi Globex · clerk
Globex's IT disables ravi in their provider.
ravi's open Ledgerline session, /invoices: HTTP 200 (still in)
ravi signs in again:                    [globex] the provider refused: Account is disabled, contact your administrator.
```

Disabling Ravi at Globex stopped his next sign-in, not his current session. This is the gap SSO alone leaves. Ledgerline's SSO sessions now last 4 hours instead of 12, so the gap is bounded; an admin deactivation (Demo B) closes it at once; SCIM would close it automatically.

---

## 13B.3 Demo B: the admin page and a verifiable audit export

Kiran, Globex's IT admin (made admin by his group), signs in at `http://localhost:8007/login` with his work email, opens **Admin**, and deactivates Ravi. Then:

```powershell
docker compose run --rm api python -m scripts.sso_check
```
```
ravi@globex.example (Globex finance, new)  [globex] Ledgerline refused (HTTP 403): Your Ledgerline account has been deactivated by your administrator.
```

Globex's provider still vouches for Ravi; Ledgerline refuses him anyway. Deactivation in the app is independent of the provider, and immediate: his sessions ended when Kiran clicked.

### The export

Kiran exports December's audit log as "Signed JSON lines":

```powershell
docker compose run --rm --no-deps api python scripts/verify_audit_export.py data/exports/audit.jsonl --url http://api:8000
```
```
OK: 99 events for Globex Retail LLP, 2026-12-01 to 2026-12-15, signed by key 719227fad53c69f1
```

### Tampering

One word changed (an account that was provisioned, made to look invited):

```powershell
(Get-Content data\exports\audit.jsonl) -replace '"user_provisioned"','"user_invited"' | Set-Content data\exports\audit-tampered.jsonl
```
```
line 86: its content doesn't match its hash (the line was changed)
```

The first line removed:

```
line 1: doesn't follow line 0 (a line was removed, added or reordered)
```

The first tampering attempt (`role_synced` → `role_changed`) still verified, which looked like a failure. It wasn't: there was no `role_synced` event in the file, so nothing had changed. A verifier is only as good as the test of it; make sure the test actually changed something.

---

## 13B.4 Demo C: Globex leaves

### Export

```powershell
docker compose run --rm --no-deps api python -m app.tenant_data export "Globex Retail LLP"
```
```
Exported Globex Retail LLP: 244 rows in 16 tables, 30 files → /app/data/exports/b1441b09-...-20261215T163346Z.zip (216,609 bytes)
```

### Deletion requested

```powershell
docker compose run --rm --no-deps api python -m app.tenant_data request-deletion "Globex Retail LLP"
```
```
Deletion requested for Globex Retail LLP (b1441b09-fe66-4dea-b6dd-a2c943be969a). Sign-in is blocked. Purge from 2027-01-14.
```
```
meera@globex.example  [globex] Ledgerline refused (HTTP 403): This organisation's Ledgerline account is being closed.
ravi@globex.example   [globex] Ledgerline refused (HTTP 403): Your Ledgerline account has been deactivated by your administrator.
kiran@globex.example  [globex] Ledgerline refused (HTTP 403): This organisation's Ledgerline account is being closed.
priya@acme.example    [ledgerline] signed in as Priya (AP clerk) · clerk
```

### The grace period, then the purge

```powershell
docker compose run --rm --no-deps api python -m app.tenant_data purge b1441b09-fe66-4dea-b6dd-a2c943be969a
```
```
Still in the grace period until 2027-01-14 16:33 UTC.
```
```powershell
docker compose run --rm --no-deps api python -m app.tenant_data purge b1441b09-fe66-4dea-b6dd-a2c943be969a --grace-days 0
```
```
Purged Globex Retail LLP: 246 rows, 30 files. Remaining: {'rows_remaining': 0, 'files_remaining': 0}.
  audit_events          105
  documents              25
  extraction_runs        52
  invoices               25
  sso_connections         1
  sso_domains             1
  usage_events           33
  users                   3
  tenants                 1
Certificate: /app/data/deletions/b1441b09-fe66-4dea-b6dd-a2c943be969a.json
```

- **246 rows deleted vs 244 exported**: two audit events were written after the export (`data_exported`, `deletion_requested`).
- **30 files for 25 documents**: see 13B.5 below. Deleting by the tenant's storage prefix found five files the database had no record of.
- `purge` takes the tenant's **ID**, not its name, on purpose: harder to purge the wrong one by a typo.

### The certificate

```powershell
docker compose run --rm --no-deps api python scripts/verify_audit_export.py data/deletions/b1441b09-fe66-4dea-b6dd-a2c943be969a.json --url http://api:8000
```
```
OK: deletion of tenant b1441b09-fe66-4dea-b6dd-a2c943be969a on 2026-12-15T16:41:44.112312+00:00, 246 rows and 30 files, signed by key 719227fad53c69f1
```

The certificate also lists what still exists elsewhere: database backups until the last pre-deletion backup expires (7 days), log entries (IDs, no invoice content), and what was sent to the model provider. And Globex is gone from billing:

```
Tenant                       Plan     Month    Invoices Included  Over Dupes Refused  Bill (INR)
Acme Manufacturing Pvt Ltd   pro      2026-12        60     1500     0    10       0       9,999
```

(The next `docker compose up` re-creates an empty Globex from the seed data. That's the demo's seed, not a resurrection.)

---

## 13B.5 What went wrong

> **The audit log's own trigger blocked the purge (workspace).** Chapter 1's trigger refuses any change to `audit_events`, even by the database owner. The first purge on Postgres failed with `audit_events is append-only`, and because the purge is one transaction, nothing at all was deleted. The tests run on SQLite, which doesn't have the trigger, and passed. The fix (migration 0011) gives the trigger one exception: deleting rows of the tenant named in the transaction's `ledgerline.purging_tenant` setting. The app's database user still can't delete at all; naming another tenant still fails.

> **Five refused uploads had left their files behind.** Globex had 25 documents and 30 files. The five were Chapter 12's uploads refused at the trial's cap: the upload stored the file, *then* took the quota lock and found the month used up. The refusal was right; the file stayed, with no record pointing to it, holding a customer's invoice. A row-based deletion would never have found it; deleting by storage prefix did. The fix: take the lock before storing. Re-run (workspace): 40 uploads 10 at a time against a 25-invoice trial gave 25 accepted and 25 files, twice.

> **Every sign-in was a 500 after recreating Keycloak.** The first start of a new Keycloak container rebuilt itself for 103 seconds and took 108.5 s to listen; my "wait ~30 s" was wrong, and every sign-in in the meantime crashed with `httpx.ConnectError`. Nothing was wrong with SSO. But a customer's provider being down is a real event, so it's now a 503: "The sign-in service isn't responding right now. Please try again in a minute."

> **`purge <Globex ID>` in PowerShell.** `<` is a redirection operator; placeholders in commands need a real value.

> **A tampering test that didn't tamper.** See 13B.3.

---

## 13B.6 Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Every sign-in 500 (`ConnectError`), or now 503 | The provider isn't up yet (first Keycloak start: ~2 minutes) | `docker compose logs keycloak` until "Listening on" |
| A Globex email goes to Ledgerline's own sign-in | The domain isn't verified | `app.sso verify-domain`; `app.sso show` |
| "can't be used for this email address" | The provider vouched for an email outside its verified domains | Intended. Add the domain to the connection if it's really theirs |
| "signs in with single sign-on" | The tenant enforces SSO, or the person is linked to it | "Work email" on the sign-in page |
| "You don't have a Ledgerline account yet" | JIT is off for the connection | An admin invites them |
| A role can't be changed on the admin page | Roles come from the company's groups | Change the group in their IdP |
| `sso_check` shows 429 | Sign-in rate limit (30 per 10 minutes) | `RATE_LIMITS=signin=1000/600` locally |
| Verifier: "isn't a signed manifest" or JSON errors | File re-encoded (PowerShell 5 adds a BOM; the verifier tolerates it) or cut | Copy the downloaded file, don't edit it |
| `purge`: "Rows still present" | A new table holds tenant data and isn't covered | Nothing was committed; add the table's relationship to `CHILDREN` |
| `purge`: "audit_events is append-only" | Migration 0011 not applied | `docker compose up -d --build` (runs migrations) |
| A "deleted" S3 object still recoverable | Versioned bucket: deleting hides it | `delete_prefix` removes every version; the role needs `s3:DeleteObjectVersion` |

---

## 13B.7 Checklist

You've seen enterprise readiness in practice when you can:

- [ ] Explain why an unverified domain routes nothing, and why a customer's IdP can't sign in another tenant's people
- [ ] Sign in through a customer's provider, with an account and role created from it
- [ ] Show the leaver gap, and the three ways to close it
- [ ] Deactivate someone as a tenant admin and watch their access end, whatever their IdP says
- [ ] Export the audit log, verify it, and show a changed or missing line being caught
- [ ] Export a tenant, request deletion, and explain the grace period
- [ ] Purge a tenant and read its certificate, including what still exists elsewhere
- [ ] Explain why the purge found more files than the database knew about

---

**Next:** [Chapter 14, Team and process](14-team-and-process.md).
