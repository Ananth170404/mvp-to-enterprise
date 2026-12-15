# Chapter 13: Enterprise readiness

> **In this chapter:** what large customers ask for before they buy, and how to build the parts that are code: single sign-on with each customer's own identity provider, provisioning and roles from their groups, a tenant admin who manages access without asking you, an audit log they can export and verify, and offboarding that gives their data back and proves it was deleted. Also the parts that are paper: security questionnaires, certifications, contracts.
>
> **Part 2, [Enterprise features in practice](13b-enterprise-demos.md),** runs all of it on Ledgerline. Globex signs in through its own provider; new staff get accounts on first sign-in with roles from their groups; Globex's provider is refused when it claims an Acme address. Someone Globex disabled kept working in an open session (the gap SSO doesn't close on its own); an admin deactivation closed it at once. A 99-event audit export verified, and changing one word in it was caught at line 86. Globex's data was exported (244 rows, 30 files), sign-in was blocked, and after the grace period 246 rows and 30 files were deleted and certified. The real runs found three things the tests didn't: the audit log's own trigger blocked the purge; five refused uploads had left files behind with no record; and an unreachable identity provider gave a 500.

---

## 13.1 What "enterprise" means

The first large customer doesn't ask whether the product works; they've seen the demo. They ask whether it fits **how they run their company**:

| They ask | Because | Ledgerline (this chapter) |
|---|---|---|
| "Does it work with our Okta / Entra ID?" | One identity, their MFA rules, one place to remove a leaver | Per-tenant OIDC SSO |
| "Can we manage our own users?" | They won't file a ticket to add a clerk | Tenant admin page |
| "Who did what, and can we have it?" | Auditors, their security tools, retention beyond yours | Signed audit export |
| "What happens to our data when we leave?" | Contracts, privacy law, their own policies | Export, deletion, certificate |
| "Fill in our security questionnaire" | Vendor risk process | Evidence from earlier chapters (13.8) |
| "Sign our DPA; what's your SLA?" | Legal and procurement | Paper (13.9) |

None of it adds a feature a clerk would notice. All of it decides whether the deal closes. A typical first enterprise deal spends weeks in security review; the products that pass quickly are the ones where the answers are already true and documented.

---

## 13.2 The words

| Term | Means |
|---|---|
| **IdP** (identity provider) | The system that signs people in: Okta, Entra ID (Azure AD), Google Workspace, Keycloak |
| **SSO** (single sign-on) | Signing in to your app through the customer's IdP |
| **OIDC / SAML** | The two protocols for SSO. OIDC (Chapter 7) is newer, JSON-based; SAML is older, XML-based, and still what many enterprises' IdPs default to |
| **Connection** | One customer's IdP configuration in your app: its address, your client ID and secret there, the email domains it covers |
| **Home realm discovery** | Working out from the email typed which IdP to send someone to |
| **Domain verification** | Proving a customer owns the email domain they claim (usually a DNS TXT record) |
| **JIT provisioning** | Creating an account on first SSO sign-in, from what the IdP says |
| **SCIM** | A standard API the customer's IdP calls to create, update and *deactivate* users in your app, without waiting for them to sign in |
| **Enforced SSO** | The customer's people can sign in only through their IdP |
| **Break-glass account** | An emergency sign-in that doesn't depend on the IdP, for when it's down |
| **Tenant admin** | A customer's own administrator, managing their organisation in your app |
| **Offboarding** | The end of a customer relationship: data returned, then deleted |
| **DPA** | Data processing agreement: the contract on how you handle their (personal) data |
| **Subprocessor** | A third party that handles their data for you: AWS, your model provider |

---

## 13.3 Single sign-on, per customer

Chapter 7 gave Ledgerline one IdP for everyone. Enterprise SSO is **one IdP per customer**, which changes three things.

### Finding the right IdP

The sign-in page asks for a work email first. Its domain picks the connection ("home realm discovery"); with no connection, it's Ledgerline's own sign-in. The browser goes to the customer's IdP, and comes back to the same `/auth/callback`, where the pending sign-in records which connection it went to. Then the ID token must come from **that** connection's IdP, for **that** connection's client.

### The rules that keep tenants apart

A customer's IdP is administered by the customer. Anyone with admin rights there can create any account with any email address. So the app must decide what each IdP is allowed to vouch for:

1. **A connection only routes verified domains.** Without verification, a tenant could claim `gmail.com` or a competitor's domain and receive their people's sign-ins. Verification is a DNS TXT record the customer publishes; only someone who controls the domain can.
2. **A connection can only sign people into its own tenant**, and only with an email at one of its verified domains. Ledgerline refuses an Acme address arriving from Globex's IdP, even with a valid signature.
3. **An identity is linked once.** After the first sign-in, the user is matched by the IdP's subject ID (`issuer|sub`), not by email: emails get reused.

### Provisioning and roles

- **JIT**: a person the IdP vouches for (right domain) gets an account on first sign-in. Easy for the customer, and the account exists only once someone has actually signed in.
- **Roles from groups**: the IdP sends group membership in a claim (`groups`); the connection maps groups to roles (`ap-approvers → approver`). Applied at **every** sign-in, so moving someone between groups at their company changes their role here. The admin page then shows roles as "from company groups" and won't let them be changed locally: a local change would be overwritten at the next sign-in.
- **Enforced SSO**: once on, other sign-in routes are refused for that tenant's people, and existing non-SSO sessions end.

### The leaver problem

SSO's main promise to a customer is "remove someone in one place". **JIT alone doesn't keep it.** Disabling someone at the IdP stops their *next* sign-in, but an open session in your app continues until it expires. In Part 2, Globex disabled Ravi, and his open Ledgerline session went on returning pages.

| Fix | How soon access ends | Cost |
|---|---|---|
| Shorter sessions for SSO users | Within the session length (Ledgerline: 4 hours for SSO, 12 for others) | Re-checks with the IdP more often; silent while their IdP session lasts |
| Admin deactivation in your app | Immediately | Someone has to do it, twice (IdP and app) |
| **SCIM** deprovisioning | Within seconds of the IdP change | An API to build; the standard enterprise answer |
| Back-channel logout (OIDC) | Immediately, if the IdP supports it | Rarely configured in practice |

Ledgerline does the first two; SCIM is the next step for a real enterprise customer.

### Signing out

When an SSO user signs out of Ledgerline, Ledgerline doesn't sign them out of their IdP. That would sign them out of every app at their company. Their IdP session is theirs to end.

### When the IdP is down

If a customer's IdP is down, nobody at that customer can sign in, and with SSO enforced there's no other way in. Two things follow. Say so clearly: Ledgerline returns **503 "The sign-in service isn't responding"**, not a 500 that looks like your outage (Part 2 found the 500). And agree a **break-glass** route with the customer, typically one named admin who can sign in another way, with that use alerted and audited.

### SAML

Many enterprise IdPs default to SAML, and some customers will insist. The concepts are identical (connection, domains, JIT, roles); the protocol is XML signatures, which are easy to get dangerously wrong. Use a maintained library or an identity broker (Keycloak, Auth0, WorkOS) that speaks SAML to the customer and OIDC to you, rather than parsing SAML yourself.

---

## 13.4 Secrets that belong to customers

Each connection has a client secret: the customer's IdP gave it to you. It's stored **encrypted**, with an application key (Fernet: AES plus an HMAC, so a tampered value fails to decrypt) that lives in the secrets store, not the database. A database dump alone doesn't reveal it. In AWS the usual next step is envelope encryption with KMS. Ledgerline's operators add a connection with the secret in an environment variable, never on the command line, which would leave it in shell history.

---

## 13.5 The tenant admin

Enterprise customers expect to manage access themselves. Ledgerline adds an **admin** role, and an admin page:

- People: role, active or deactivated, last sign-in, how they're signed in now
- Invite; change role; **deactivate** (effective immediately: their sessions end); reactivate; **sign out everywhere** (a lost laptop)
- How the organisation signs in (read-only: changing SSO is a support action, with verification)
- Audit log export

Guard rails, each a common way to get this wrong:

- **Admin is not approver.** Who controls access and who approves payments are separate duties; an admin who could make themselves an approver could approve their own invoices.
- **Never remove the last admin**, including yourself. The customer would be locked out of their own administration and need you to recover it.
- **Only their own organisation**, enforced in the data layer (row-level security) as well as the code.
- **Every change audited**, with who did it.
- **Deactivate, don't delete**: the audit log refers to the person.

---

## 13.6 The audit log, exported and verifiable

Chapter 8 made the audit log insert-only. Customers want it **out**: for their auditors, to feed their SIEM (Splunk, Sentinel), and to keep for longer than you do.

- **CSV** for people.
- **Signed JSON lines** for tools. Each line carries the hash of the line before it (a hash chain), and the last line is a manifest (tenant, period, count, final hash) signed with Ledgerline's Ed25519 key. The public key is published at `/.well-known/ledgerline-signing-key`, and a small standalone script verifies a file with nothing but that key.

In Part 2, changing one word on line 86 was caught as "its content doesn't match its hash"; removing the first line as "doesn't follow line 0".

Be precise about what the signature proves: **this file is exactly what Ledgerline exported.** It doesn't prove the database wasn't altered before the export; that's what the insert-only grants and trigger are for. Stronger options: chain at insert time, or stream events out as they happen (to the customer's SIEM, or to write-once storage like S3 Object Lock).

Exporting the audit log is itself audited.

---

## 13.7 Offboarding: export, delete, prove

Every customer leaves eventually. The contract (and, for personal data, the law) expects three things.

### 1. Their data back, in a usable form

Everything the tenant owns: one JSON-lines file per table, the original documents, and a manifest with every file's SHA-256, signed. The export runs **as the app, inside the tenant**: row-level security guarantees nothing of another tenant's can end up in it. Leave out what isn't theirs to have (sign-in sessions) and secrets (the SSO client secret).

### 2. Deletion, with a grace period

A deletion request blocks sign-in and ends sessions at once, then waits (Ledgerline: 30 days) before anything is destroyed: requests are sometimes mistakes, sometimes made by the wrong person. The grace period can't be shortened in production.

The purge itself:

- **Runs as a privileged operator role**, not the app. The app's database user can't delete audit or usage events by design, and shouldn't be able to delete a tenant. Ledgerline's append-only audit trigger has one narrow exception: deleting one tenant's events, in a transaction that names that tenant.
- **Deletes rows children-first, in one transaction**, then checks nothing is left before committing.
- **Deletes files by the tenant's storage prefix**, not just the ones the database knows about. In Part 2 that found five files with no database record at all. In a versioned S3 bucket, deleting an object only hides it; deleting means removing **every version** and delete marker.
- **Writes a certificate**: what was deleted (rows per table, files), when, that nothing remains, and what still exists elsewhere and until when. Signed, like the export. The only thing kept in the database is the tenant's ID, the counts and the certificate's hash.

### 3. Honesty about other copies

Deleted data survives for a while in places a purge doesn't reach. Say so, with dates:

| Where | How long | Ledgerline's certificate says |
|---|---|---|
| Database backups (RDS) | Backup retention (7 days) | "Until <date>, when the last backup taken before deletion expires" |
| Application logs | Log retention | IDs and event names only, no invoice content (Chapter 8 kept content out) |
| Model provider | The provider's API data terms | Content sent for extraction |
| The customer's own export | Theirs | |

Restoring one tenant from a backup isn't possible with shared tables, which is also why backups aren't edited after a deletion.

### Retention: your obligations and theirs

Tax law often requires *the customer* to keep their records: in India, GST records for 72 months from the due date of the annual return. That's their obligation, met with the export, not a reason for you to keep their data after they've asked you to delete it. As a processor, you delete on their instruction. Your own records (that you billed them, that you deleted their data) you keep, without their content.

India's DPDP Rules were notified in November 2025, with obligations phasing in over 18 months; data retention and erasure, and processors' obligations, are among them. Get legal advice for your actual obligations; the mechanics in this section are what any of those obligations will need.

---

## 13.8 Security questionnaires

Every enterprise sends one: a spreadsheet of 100 to 300 questions (or a standard one: SIG, CAIQ). The answers draw on the whole guide:

| They ask about | Evidence from |
|---|---|
| Access control, MFA, SSO | Chapter 7, this chapter |
| Tenant isolation | Chapter 7 (row-level security, the RLS check) |
| Encryption in transit and at rest | Chapters 4 to 6 (TLS, RDS and S3 encryption), this chapter (customer secrets) |
| Logging, audit, monitoring | Chapters 3, 8, 11, this chapter |
| Vulnerability management | Chapter 8 (scanning, signed images, dependency updates) |
| Backups and disaster recovery | Chapters 5, 6 |
| Incident response | Chapter 11 (SLOs, alerts, drills) |
| Data retention and deletion | This chapter |
| Subprocessors | AWS, Gemini, Sentry: name them, with regions |
| AI: training on customer data, model providers | Chapter 9 (paid tier, no training; synthetic data on free tiers) |

Keep the answers in one living document (a "trust pack"), with links to evidence, and update it when the architecture changes. Answering from scratch for every customer costs weeks.

### Certifications

**SOC 2 Type II** (common with US customers) and **ISO 27001** (common in India, Europe) are audits of whether you do what your policies say, over a period. They don't require a big company, but they do require the controls to be real and evidenced for months before the audit. Much of this guide is that evidence. Start when deals start stalling without one, not before.

---

## 13.9 Contracts

| Document | What it settles | Watch for |
|---|---|---|
| **MSA** (master agreement) | The relationship, liability, termination | Unlimited liability; data return on termination |
| **DPA** | How you process their personal data; subprocessors; breach notice; deletion | Breach notice in hours you can't meet; audit rights |
| **SLA** | Availability you promise; credits if you miss | Promising more than your SLO (Chapter 11). Set the SLA below the SLO |
| **Order form** | Plan, price, term | Custom terms that your code doesn't support |

Two rules: never promise in a contract what the system doesn't do today, and keep a list of every non-standard term you've agreed to, because someone will have to honour it.

---

## 13.10 Data residency

Some customers require their data to stay in a country or region. Ledgerline runs in one AWS region; India-only residency would mean the Mumbai region (ap-south-1), and Indian-region model endpoints. Residency is cheapest to decide early: it affects the region of every service, backups, logs and the model provider. For now, be exact in the questionnaire about where data is and which subprocessors see it.

---

## 13.11 What Ledgerline does

| Piece | Where |
|---|---|
| SSO connections, verified domains, JIT, roles from groups, enforcement, CLI | [`app/sso.py`](../ledgerline/app/sso.py) |
| Sign-in through Ledgerline's provider or a customer's; 503 when one is down; shorter SSO sessions | [`app/auth.py`](../ledgerline/app/auth.py) |
| Encrypting customer secrets; signing exports and certificates | [`app/keys.py`](../ledgerline/app/keys.py) |
| The admin page | [`app/admin.py`](../ledgerline/app/admin.py), [`admin.html`](../ledgerline/app/templates/admin.html) |
| Audit export (CSV, signed JSON lines), and its verifier | [`app/audit_export.py`](../ledgerline/app/audit_export.py), [`scripts/verify_audit_export.py`](../ledgerline/scripts/verify_audit_export.py) |
| Export, deletion request, purge, certificate | [`app/tenant_data.py`](../ledgerline/app/tenant_data.py) |
| Schema; the audit trigger's purge exception | [`migrations/versions/0011_enterprise.py`](../ledgerline/migrations/versions/0011_enterprise.py) |
| Globex's identity provider (local) | [`deploy/keycloak/globex-realm.json`](../ledgerline/deploy/keycloak/globex-realm.json) |
| Signing in as Globex's people, like a browser | [`scripts/sso_check.py`](../ledgerline/scripts/sso_check.py) |

In AWS ([`infra/modules/environment`](../ledgerline/infra/modules/environment)):

- **Keys** ([`secrets.tf`](../ledgerline/infra/modules/environment/secrets.tf)): `ENCRYPTION_KEY` and `AUDIT_SIGNING_KEY` are SSM parameters, given to every task. Terraform creates placeholders; the real values are generated once and set from the CLI, so they never appear in code, state or CI logs. Until then staging uses the development keys; production refuses to start.
- **Offboarding** ([`offboard.tf`](../ledgerline/infra/modules/environment/offboard.tf), [`scripts/offboard.ps1`](../ledgerline/scripts/offboard.ps1)): a role that can delete objects and every old version, which the app's role can't. The script runs `app.tenant_data` as a one-off task from the migrate task definition (the deployed image, the database owner's credentials) with that role. Exports and certificates are also saved to the documents bucket under `offboarding/`; a lifecycle rule deletes exports after 30 days, since an export is the customer's data, not ours to keep.

---

## 13.12 Checklist

You're ready for enterprise customers when:

- [ ] Each customer can sign in through their own IdP (OIDC, and SAML through a broker if needed)
- [ ] Only verified domains are routed, and an IdP can't vouch for another tenant's people
- [ ] New people are provisioned, with roles from their groups, and leavers lose access within hours (minutes with SCIM)
- [ ] SSO can be enforced, with a clear error and a break-glass plan for when the IdP is down
- [ ] Customer secrets are encrypted with a key outside the database
- [ ] Tenant admins manage people themselves, can't lock themselves out, and every change is audited
- [ ] The audit log can be exported, in a form the customer can verify
- [ ] A tenant can be exported, deleted after a grace period, and the deletion certified, including files and every object version
- [ ] You can say where every copy of their data is, and until when
- [ ] Security questionnaire answers are kept current, with evidence
- [ ] Contracts promise only what the system does; the SLA sits below the SLO

---

**Next:** Chapter 14, Team and process: from one developer to a team — code review, on-call, incidents and postmortems, planning, and the documents that let people work without asking.
