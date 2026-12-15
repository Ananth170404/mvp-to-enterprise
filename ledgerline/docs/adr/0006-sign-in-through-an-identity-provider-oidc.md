# ADR 0006: Sign-in through an identity provider (OIDC)

| | |
|---|---|
| Status | Accepted |
| Chapter | 7, 13 |

## Context

Storing passwords means owning breaches, resets and MFA.

## Decision

OIDC with PKCE against Cognito (AWS) or Keycloak (local); server-side sessions. Customers can bring their own provider (per-tenant SSO, Chapter 13).

## Consequences

No passwords stored. Enterprise SSO is configuration, not a rewrite. Costs: sign-in depends on the provider being up (a 503 when it isn't); SAML needs a broker.
