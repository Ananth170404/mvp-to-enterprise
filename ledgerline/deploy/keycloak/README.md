# Local identity provider (Keycloak)

`docker compose up` starts Keycloak with this realm imported, so local sign-in
works like staging's Amazon Cognito: the app redirects to a sign-in page,
the provider checks the password, and the app verifies the ID token it gets
back. Guide Chapter 7.

| Sign in as | Password | Is |
|---|---|---|
| priya@acme.example | priya-local-pw | Acme clerk |
| arjun@acme.example | arjun-local-pw | Acme approver |
| meera@globex.example | meera-local-pw | Globex approver |
| anita@acme.example | anita-local-pw | Acme admin (Chapter 13) |
| outsider@example.com | outsider-local-pw | known to Keycloak, not invited to Ledgerline |

These passwords and the client secret exist only for local development; they
are in the repository on purpose and must never be used anywhere else.

The users have fixed IDs, so the identity-provider subject each one is linked
to in Ledgerline (`users.oidc_subject`) stays the same when Keycloak is
recreated. Without that, rebuilding Keycloak would lock everyone out with
"This email is linked to a different sign-in" (guide 7B), the same thing that
happens when a real company moves to a new identity provider. The fix there is
`python -m app.maintenance unlink-identity --email …`.

Keycloak's admin console: http://localhost:8180/admin (user `admin`, password
`admin`, local only). The realm is re-imported only when Keycloak's data is
empty: after changing this file, `docker compose down -v` or delete the realm.

## MCP clients (Chapter 10)

Two more clients let command-line tools and AI agents sign in to Ledgerline's
MCP server (`app/mcp_server.py`, port 8008) with the OAuth 2.0 device flow:
the tool shows a code, you open a Keycloak page in your browser, sign in, and
the tool gets an access token. Both are public clients (no secret: they run on
people's machines), and both add the audience `ledgerline-mcp` to their access
tokens, which is what the MCP server checks.

| Client | Allowed on the MCP server (`MCP_CLIENTS`) |
|---|---|
| `ledgerline-mcp-cli` | everything it offers: lookups and starting agent runs |
| `ledgerline-mcp-readonly` | lookups only |

To pick up changes to this file without losing anything else: `docker compose
up -d --force-recreate keycloak`. Keycloak's development mode keeps its data
inside the container, so a new container imports the realm again; the fixed
user IDs keep everyone's links to Ledgerline.

## Globex's own identity provider (Chapter 13)

A second realm, `globex` ([`globex-realm.json`](globex-realm.json)), plays
the part of a customer's company sign-in (their Okta or Entra ID). Ledgerline
is one client in it, as it would be in a real customer's provider. Its ID
tokens carry a `groups` claim.

| Sign in as | Password | Groups | What Ledgerline should do |
|---|---|---|---|
| meera@globex.example | meera-globex-pw | ap-approvers | Existing user: link to this provider; approver |
| ravi@globex.example | ravi-globex-pw | finance | New: create on first sign-in (JIT), clerk |
| kiran@globex.example | kiran-globex-pw | it-admins | New: create on first sign-in, admin |
| priya@acme.example | fake-priya-pw | ap-approvers | Refuse: Globex's provider can't vouch for an Acme address |

The last one is a deliberate attack: an administrator at one customer creating
an account, in their own provider, with another customer's email address.

The passwords and client secret (`globex-local-client-secret`) are local only.
