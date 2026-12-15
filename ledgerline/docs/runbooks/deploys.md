# Deploy and platform runbooks

## deploy-failed

**Means:** "Deploy to staging" (or production) failed in GitHub Actions. Nothing new is running;
the previous version still is.

**First:** which step (`python scripts/dora.py --repo OWNER/NAME` lists failures by step).
- **"Not deployed: the database ... is 'stopped'"** (since Chapter 14): staging is paused.
  Start the database, wait for `available`, re-run the job. Or leave it: nothing is broken.
- **Migration failed:** the task's log is printed in the job. Fix forward with a new migration;
  don't edit a migration that ran anywhere.
- **Service didn't become stable / rolled back:** the new tasks crashed. Read their last log lines;
  usually configuration (a missing secret: production refuses to start without its keys).

A failed deploy is Sev 4 by itself (customers still have the old version), but it stops every
fix behind it. **Don't let it sit**: staging deploys once failed for 22.9 days unnoticed
([postmortem](../incidents/2026-12-15-staging-deploys-failed-for-weeks.md)).

## main-ci-failing

**Means:** CI failed on a push to `main`. Nothing after it builds or deploys.

**First:** the failed job and step on GitHub. Fix forward on a branch, through a pull request.
Since Chapter 14, changes reach `main` only through pull requests with passing checks, so this
should only happen when something outside changes (a new vulnerability published, an expired
credential). Chapter 13 once broke it for every push after it: the secret scanner, on keys it
couldn't tell were for development ([postmortem](../incidents/2026-12-15-main-blocked-by-secret-scan.md)).

## sign-in-provider-down

**Means:** sign-in answers 503 "The sign-in service isn't responding": Ledgerline can't reach an
identity provider: its own (Cognito/Keycloak) or a customer's (SSO, Chapter 13).

**First:** which one? The log line `idp_unreachable` names the discovery URL. Ours: Cognito's
status, or the Keycloak container. A customer's: tell their admin; their people can't sign in
anywhere that uses it. People already signed in keep working until their sessions end. If it's
long and they need in: their break-glass account (agreed in advance, Chapter 13).
