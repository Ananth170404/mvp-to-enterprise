# Staging deploys failed for weeks, and nobody was told

| | |
|---|---|
| Date | 2026-10-29 to 2026-12-15 (found 2026-12-15) |
| Severity | 4: staging only, no customer impact; but every fix behind it was stuck |
| Duration | longest run: 22.9 days without a successful deploy (22 Nov to 15 Dec) |
| Detected by | nobody, at the time. Found while building the delivery metrics (`scripts/dora.py`) |
| Impact | 12 of 23 staging deployments failed. Chapters 8 to 10's code never ran in staging until 15 Dec |

## Summary

Between 29 October and 15 December, 12 of 23 deployments to staging failed, all at the same
step: "Migrate, then roll out the new version". Staging's database is stopped between working
sessions to save money, and a deployment made while it was stopped timed out at the migration.
GitHub reported each failure, but nothing made anyone look: the longest run of failures lasted
22.9 days. Six of the twelve were pushes that changed only the guide and didn't need deploying.

## Timeline (UTC)

From GitHub's deployment records (`python scripts/dora.py --repo Ananth170404/mvp-to-enterprise`):

- 2026-10-29 16:53  First deployment to staging succeeds
- 2026-10-29 17:22  First failure, at the migration step: a guide-only push, database already stopped
- ...  The same pattern each week: code pushed during a session deploys; the guide, pushed after
  the database is stopped again, fails
- 2026-11-22 09:39  Chapter 8's guide fails to deploy. Staging stays on Chapter 8's code
- 2026-12-07 13:48  Chapter 9 fails to deploy (database stopped)
- 2026-12-09 08:04  Chapter 10 fails (database stopped)
- 2026-12-14         RDS restarts the database by itself (7-day limit); stopped again by hand next day
- 2026-12-15 06:53  Chapter 11 deploys: first success in 22.9 days
- 2026-12-15 07:49  Chapter 11's guide fails again (database stopped)
- 2026-12-15 17:30  Found: the delivery metrics show 52% change fail rate, every failure at one step
- 2026-12-15 17:46  `d113c25` fails the same way, after waiting 3 min 41 s for the migration
- 2026-12-15 18:24  `ae52367` (Chapter 14, with the database check) fails in 22 s with "Not deployed: the
  database ledgerline-staging is 'stopped' (paused?)". Total by then: 14 of 25 failed, 6 of them guide-only

## What went wrong, and why

- *Why did deployments fail?* The migration task couldn't reach a stopped database, and waited until its timeout.
- *Why deploy to a stopped environment?* The pipeline deploys every push to main, including
  guide-only pushes, and has no idea staging can be paused.
- *Why wasn't the failure noticed for weeks?* A failed staging deploy changes nothing anyone uses
  (the previous version keeps running), GitHub's failure email went to the person who pushed, among
  others, and nothing tracked "how long since staging last matched main".
- *Why did it matter?* Staging is where changes meet real AWS before production. For three weeks,
  three chapters of code were never tested there.

## What went well

- Deployments are recorded per environment (GitHub's `environment:`), so the full history could be
  reconstructed weeks later, to the minute and the step.
- A failed deploy never broke staging: the migration runs first, and the old version kept running.

## What was lucky

- No production deploy depended on staging during those weeks.
- The 15 December success came because the database happened to be running for another reason.

## Action items

| Action | Kind | Owner | Due | Done |
|---|---|---|---|---|
| Don't publish or deploy pushes that only change the guide or Markdown (`ci.yml`, "Does this push change anything that runs?") | prevent | Ananth | 2026-12-16 | ✓ (Chapter 14) |
| `deploy_ecs.sh` checks the database first and fails in seconds with "Not deployed: the database is 'stopped'" | detect | Ananth | 2026-12-16 | ✓ (Chapter 14) |
| A runbook for failed deploys ([deploys.md#deploy-failed](../runbooks/deploys.md#deploy-failed)) | mitigate | Ananth | 2026-12-16 | ✓ |
| Look at delivery metrics weekly (`scripts/dora.py`): "commits not yet running in staging" | detect | Ananth | weekly | |
| Start staging for the length of a working session, not by hand per push (a scheduled start/stop, or an `environment_paused` flag CI reads) | prevent | Ananth | 2027-01 | |
