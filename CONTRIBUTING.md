# How we work on Ledgerline

The page to read on your first day (guide Chapter 14). If something here is wrong or missing,
fixing it is a good first pull request.

## Day one

```powershell
git clone https://github.com/Ananth170404/mvp-to-enterprise.git
cd mvp-to-enterprise\ledgerline
.\scripts\setup.ps1        # Docker, settings, build, start, wait, check: about 5 minutes the first time
```

Then open http://localhost:8007/login, use the development sign-in as Priya (Acme's clerk), and
upload one of the synthetic invoices setup generated in `data/generated/`. `./scripts/setup.sh` does the same on macOS and Linux.

Read, in this order: [`README.md`](README.md) (what Ledgerline is), the
[decision records](ledgerline/docs/adr/README.md) (why it's built this way), and the
[runbooks](ledgerline/docs/runbooks/README.md) (what happens when it breaks).

## Making a change

1. **Branch** from `main`: `git switch -c short-description`.
2. **Small changes.** A pull request someone can review properly in 20 minutes. Big features
   go in behind a setting, in steps that each work.
3. **Tests with the change**, in `ledgerline/tests/`. A bug fix starts with a test that fails.
4. **Check locally** before pushing: `.\scripts\check.ps1` (lint, tests, and the secret scan
   CI runs; `-Quick` skips tests).
5. **Pull request** using the template. Say what and why, how you checked it, and tick the
   risks that apply.
6. **Merge** when the checks pass (and a code owner has reviewed, once there's more than one of
   us). Squash-merge: one commit on `main` per pull request.

`main` only changes through pull requests whose checks pass ([`.github/rulesets/main.json`](.github/rulesets/main.json)).
Every merge to `main` deploys to staging; production is promoted from staging (Chapter 6).

## Reviewing

Review for what tests can't catch:

- **Does it do the right thing?** Read the description first, then the tests, then the code.
- **What happens when it fails?** Timeouts, retries, partial writes, a provider down.
- **Tenants:** could this read or change another tenant's data? (Row-level security is the
  backstop, not the plan.)
- **Migrations:** does the old code still run after this migration? (They run before the new code.)
- **Secrets and cost:** anything logged that shouldn't be; any new model call or AWS resource.
- **Can we operate it?** A new failure mode needs a log line, a metric, and a runbook section.

Comment on the code, not the person. Say which comments block merging and which are suggestions.

## Decisions

A decision someone will ask "why?" about in a year (a new service, a data model change, a
dependency, a trade-off) gets an [ADR](ledgerline/docs/adr/template.md), in the pull request
that makes it.

## When something breaks

Follow [the runbooks](ledgerline/docs/runbooks/README.md). Keep a log as you go
(`python -m app.incident start ...`). Sev 1-2 incidents get a blameless postmortem within 5
working days ([template](ledgerline/docs/incidents/template.md), [past ones](ledgerline/docs/incidents/)).

## Secrets

Never in code, commits, issues or chat, even "just for development". Real values go in SSM
(AWS) or your local `.env` (never committed). If one is committed, it's compromised: rotate it,
then clean up. Development values are derived in code, not written out (the secret scanner can't
tell the difference, and shouldn't have to).
