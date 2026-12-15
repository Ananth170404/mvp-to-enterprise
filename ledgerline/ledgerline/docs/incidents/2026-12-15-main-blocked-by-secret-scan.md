# Every push to main blocked by the secret scanner

| | |
|---|---|
| Date | 2026-12-15 |
| Severity | 3: no customer impact; nothing could be built or deployed |
| Duration | 44 minutes: 17:00 UTC (first failed run) to 17:44 (the fix's secret scan passed) |
| Detected by | the delivery metrics (`scripts/dora.py`): the last pushes had no deployment at all; their CI runs had failed earlier, at "Scan for committed secrets" |
| Impact | Chapter 13 (and the AWS changes after it) never built; a real fix would have been blocked the same way |

## Summary

Chapter 13 added `app/keys.py` with two hard-coded development keys: deliberately public,
refused in production. CI's secret scanner (gitleaks, Chapter 8) recognised them as key-shaped
and failed the build, correctly by its rules, on every push from then on. The keys were replaced
by keys derived at runtime, and the commit that held them was recorded in `.gitleaksignore` as
reviewed.

## Timeline (UTC)

- Before pushing   Chapter 13 checked locally: 168 tests and lint passed. The secret scan wasn't run
- 2026-12-15 17:00  Pushed to main (`a535005`). CI: "Secrets, dependencies and infrastructure" fails at "Scan for committed secrets"; build and deploy skipped
- 2026-12-15 17:25  The next push (`de05132`, AWS changes) fails the same way
- 2026-12-15 17:38  Found while building the delivery metrics; reproduced locally with gitleaks 8.30.1: 2 findings, `generic-api-key`, `app/keys.py` lines 32-33
- 2026-12-15 17:40  Fix: keys derived with SHA-256 of a fixed label; the two findings in `a535005` listed in `.gitleaksignore`; local scan: no leaks found
- 2026-12-15 17:43  Fix pushed (`d113c25`). 17:44: "Secrets, dependencies and infrastructure" passes; lint, tests, migrations, build and signing pass. (Its staging deploy then failed for a different reason: the database was stopped. See the other 15 December postmortem)
- 2026-12-15 18:22  Chapter 14 pushed (`ae52367`): all checks pass

## What went wrong, and why

- *Why did CI fail?* A key-shaped string literal: exactly what the scanner exists to catch.
- *Why did it reach main?* Changes were pushed straight to main, and the local checks run before
  pushing (tests, lint) weren't the same as CI's (which also scans for secrets).
- *Why wasn't the failure noticed for half an hour?* A failure on main isn't announced anywhere
  someone is looking. It was noticed by accident.

## What went well

- The scanner worked: if those had been real keys, they would have been stopped before deploying
  anywhere.
- Nothing broken was deployed: a failed check stops the build.

## What was lucky

- The keys were public by design. The same path with a real key would have meant rotating it, since
  it was now in the repository's history, and in every clone.

## Action items

| Action | Kind | Owner | Due | Done |
|---|---|---|---|---|
| `scripts/check.ps1` / `check.sh`: CI's checks (lint, tests, gitleaks) on your machine before pushing | prevent | Ananth | 2026-12-16 | ✓ (Chapter 14) |
| Changes reach main only by pull request with the four checks required (`.github/rulesets/main.json`) | prevent | Ananth | 2026-12-16 | ✓ (Chapter 14) |
| Never write a literal that looks like a key, even a public one: derive it | prevent | everyone | | ✓ |
| A runbook for "CI failing on main" ([deploys.md#main-ci-failing](../runbooks/deploys.md#main-ci-failing)) | mitigate | Ananth | 2026-12-16 | ✓ |
