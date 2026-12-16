# Chapter 14, part 2: Team and process in practice

> **In this part:** Ledgerline's own history, measured and acted on. The delivery metrics showed 14 of 25 staging deployments failed, every one at the same step, including a 22.9-day stretch with nothing deployed, and six commits on main that had never reached staging. Two incidents nobody had noticed came out of it, with postmortems and fixes; the next deploy to a paused staging failed in 22 seconds with the reason, instead of minutes later with a timeout. Main now takes changes only by pull request: a direct push was refused, and a PR with an unused import couldn't merge until it was fixed. An incident drill ran from symptom to resolution with a timeline. A fresh clone ran with one command in 197 seconds. And the local checks reported 31 failing tests that weren't failing at all. Concepts are in [part 1](14-team-and-process.md).

Run on 15 December 2026 on a Windows laptop (PowerShell 5, Docker Desktop), against the real GitHub repository and AWS staging.

---

## Contents

- [14B.1 What changed](#14b1-what-changed)
- [14B.2 Demo A: delivery metrics](#14b2-demo-a-delivery-metrics)
- [14B.3 Demo B: branch rules and local checks](#14b3-demo-b-branch-rules-and-local-checks)
- [14B.4 Demo C: an incident drill](#14b4-demo-c-an-incident-drill)
- [14B.5 Demo D: decisions and onboarding](#14b5-demo-d-decisions-and-onboarding)
- [14B.6 What went wrong](#14b6-what-went-wrong)
- [14B.7 Troubleshooting](#14b7-troubleshooting)
- [14B.8 Checklist](#14b8-checklist)

---

## 14B.1 What changed

| File | What it does |
|---|---|
| [`scripts/dora.py`](../ledgerline/scripts/dora.py) | New. The five DORA metrics from GitHub's deployment records; failures by step; runs of failures; commits not yet deployed. Standard library only; `--json` for the raw data |
| [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) | "Does this push change anything that runs?": pushes that change only `guide/` or Markdown don't publish an image, so they don't deploy |
| [`scripts/deploy_ecs.sh`](../ledgerline/scripts/deploy_ecs.sh), [`ci.tf`](../ledgerline/infra/modules/environment/ci.tf) | Checks the database is `available` before migrating; otherwise fails at once with "Environment paused". CI's role may describe the database |
| [`observability.tf`](../ledgerline/infra/modules/environment/observability.tf), [`jobs.tf`](../ledgerline/infra/modules/environment/jobs.tf) | Every alarm's description ends with its runbook's URL (`runbook_base_url`) |
| [`.github/rulesets/main.json`](../.github/rulesets/main.json), [`CODEOWNERS`](../.github/CODEOWNERS), [`pull_request_template.md`](../.github/pull_request_template.md) | New. Branch rules as code; who reviews what; what a PR states |
| [`scripts/check.ps1`](../ledgerline/scripts/check.ps1), `check.sh` | New. CI's checks locally: lint, tests, gitleaks over the whole history |
| [`tests/conftest.py`](../ledgerline/tests/conftest.py) | The tests clear every setting the app reads before setting their own (14B.3) |
| [`app/incident.py`](../ledgerline/app/incident.py) | New. `start`, `note`, `resolve`, `show`: a timestamped incident log in `data/incidents/` (not committed) |
| [`docs/runbooks/`](../ledgerline/docs/runbooks/README.md) | New. Severity, the first 15 minutes, roles; one section per alert |
| [`docs/incidents/`](../ledgerline/docs/incidents/) | New. The postmortem template and the first two postmortems |
| [`docs/adr/`](../ledgerline/docs/adr/README.md) | New. ADRs 0001–0011 for Chapters 1–13's decisions |
| [`scripts/setup.ps1`](../ledgerline/scripts/setup.ps1), `setup.sh`, [`CONTRIBUTING.md`](../CONTRIBUTING.md) | New. One-command setup with timings; how we work |
| [`app/keys.py`](../ledgerline/app/keys.py), [`.gitleaksignore`](../.gitleaksignore) | Development keys derived, not written out (14B.2) |
| Tests | `test_incident.py`. 170 in all |

Applying the infrastructure change (runbook links and the CI permission):

```
Plan: 0 to add, 12 to change, 0 to destroy.
Apply complete! Resources: 0 added, 12 changed, 0 destroyed.
```

---

## 14B.2 Demo A: delivery metrics

```powershell
cd ledgerline
docker run --rm -v "${PWD}:/w" -w /w python:3.12-slim python scripts/dora.py --repo Ananth170404/mvp-to-enterprise
```

(`dora.py` needs only Python's standard library, so any Python image runs it. The first try used the app's dev container and got "can't open file": the dev image copies the source in when it's built, and it had been built before `dora.py` existed. The same stale image comes back in 14B.3.)

```
Delivery metrics for Ananth170404/mvp-to-enterprise, environment staging: 2026-10-29 to 2026-12-15 (6.7 weeks)

  2026-10-29 16:53  4f6883a  ok      Step 6: staging on ECS, deployed by CI
  2026-10-29 17:22  4a18726  FAILED  Refactor code structure for improved readability and maintainability  [Migrate, then roll out the new version]
  2026-10-30 16:27  62ca6fc  ok      Chapter 3: observability on AWS staging
  2026-10-30 16:45  6920ae5  FAILED  Enhance documentation for staging on AWS and observability setup  [Migrate, then roll out the new version]
  ...
  2026-11-22 09:39  d877b00  FAILED  Guide: Chapter 8, security (concepts and demos)  [Migrate, then roll out the new version]
  2026-12-07 13:48  54d9e69  FAILED  Chapter 9: model routing, prompt-injection defences, guide  [Migrate, then roll out the new version]
  2026-12-09 08:04  5368283  FAILED  Chapter 10: exception agent, agent evals, durable runs, MCP server, an  [Migrate, then roll out the new version]
  2026-12-09 08:10  0fbc39c  FAILED  Guide 10B: Demo B uses the local settings  [Migrate, then roll out the new version]
  2026-12-15 06:53  acc6125  ok      Declare ix_invoices_unqueued on the model (alembic check)
  2026-12-15 07:08  da2a389  ok      make_work moves to app/: the production image contains only app/
  2026-12-15 07:49  85ea5b3  FAILED  Chapter 11 guide: reliability and scale  [Migrate, then roll out the new version]
  2026-12-15 14:08  084aa37  FAILED  Chapter 12: plans, quotas, metering, unit economics, cost levers, AWS   [Migrate, then roll out the new version]
  2026-12-15 17:50  d113c25  FAILED  keys: derive development keys instead of hard-coding them (gitleaks)  [Migrate, then roll out the new version]
  2026-12-15 18:25  ae52367  FAILED  Chapter 14: delivery metrics, CI fixes, rules, runbooks, postmortems,   [Migrate, then roll out the new version]

Throughput
  Deployment frequency        1.64 successful a week (11 of 25; on 7 different days)
  Change lead time            median 17 min, p90 7.7 days (21 commits)
  Failed deployment recovery  median 5.9 days
Instability
  Change fail rate            56% (14 of 25)
  Deployment rework rate      0% (commit message starts with fix/revert/hotfix)

Failed deployments, by the step that failed:
   14  Migrate, then roll out the new version

Runs of failures (nothing deployed in between):
  2026-10-29 17:22 → 2026-10-30 16:27: 1 failed deployment(s), 23.1 h
  2026-10-30 16:45 → 2026-11-04 07:21: 1 failed deployment(s), 4.6 days
  2026-11-04 11:14 → 2026-11-14 06:22: 1 failed deployment(s), 9.8 days
  2026-11-14 09:19 → 2026-11-21 17:06: 1 failed deployment(s), 7.3 days
  2026-11-21 18:49 → 2026-11-22 06:30: 1 failed deployment(s), 11.7 h
  2026-11-22 06:46 → 2026-11-22 07:55: 1 failed deployment(s), 1.2 h
  2026-11-22 09:39 → 2026-12-15 06:53: 4 failed deployment(s), 22.9 days
  2026-12-15 07:49 → now: 4 failed deployment(s), 10.9 h, still failing

Commits on main not yet running in staging:
  ae52367  waiting    23 min  Chapter 14: delivery metrics, CI fixes, rules, runbooks, pos
  d113c25  waiting     1.0 h  keys: derive development keys instead of hard-coding them (g
  de05132  waiting     1.3 h  AWS: SSM keys for every task; offboarding role, export expir
  a535005  waiting     1.9 h  Chapter 13: customer SSO, admin page, signed audit export, t
  084aa37  waiting     4.7 h  Chapter 12: plans, quotas, metering, unit economics, cost le
  85ea5b3  waiting    11.0 h  Chapter 11 guide: reliability and scale
```

### Reading it

- **Every failure is at one step.** Fourteen failures, one cause: staging's database is stopped between working sessions (Chapter 12, to save money), and a deploy to a stopped database waited at the migration until it timed out. Nothing was ever wrong with the code being deployed.
- **Six of the fourteen didn't need deploying.** Checked commit by commit: `4a18726`, `6920ae5`, `dca0e17`, `823853f`, `d877b00` and `0fbc39c` changed only the guide. They were pushed after a session, with the database already stopped.
- **The median and the tail disagree.** Lead time: 17 minutes for a commit pushed while staging was up; 7.7 days at p90 for the ones stuck behind a stopped database. Chapters 8, 9 and 10's code first ran in staging on 15 December, after 22.9 days with nothing deployed.
- **Rework 0% is the proxy failing.** "migration fixes for GitHub Actions CI/CD..." and "keys: derive development keys..." were both fixes; neither starts with "fix". The proxy needs a convention (fix: in the commit title) to mean anything.
- **Commits not yet running.** Two of the six, `a535005` (Chapter 13) and `de05132`, have no deployment at all, not even a failed one: their CI runs had stopped before the build. That was the second incident.

### Two incidents nobody had noticed

Both postmortems are in [`docs/incidents/`](../ledgerline/docs/incidents/):

1. **[Staging deploys failed for weeks, and nobody was told](../ledgerline/docs/incidents/2026-12-15-staging-deploys-failed-for-weeks.md)** (sev 4). A failed staging deploy changes nothing anyone uses (the old version keeps running), so nothing made anyone look.
2. **[Every push to main blocked by the secret scanner](../ledgerline/docs/incidents/2026-12-15-main-blocked-by-secret-scan.md)** (sev 3). Chapter 13 put two deliberately public development keys in `app/keys.py`; CI's gitleaks scan (Chapter 8) saw key-shaped strings and failed, correctly, on every push for 44 minutes (17:00 to 17:44 UTC). My mistake: I'd run the tests and lint before handing Chapter 13 over, not the secret scan. Fixed by deriving the keys at runtime and recording the reviewed findings in `.gitleaksignore`; the fix's CI run passed the scan at 17:44.

### The fixes, tested on the next push

The Chapter 14 push (`ae52367`) carried the CI changes. Its staging deploy, with the database still stopped:

```
Environment paused: Not deployed: the database ledgerline-staging is 'stopped' (paused?).
Start it, wait until it's 'available', then re-run this job.
```

22 seconds, with the reason. The previous push's deploy (`d113c25`) had waited 3 minutes 41 seconds and failed with a timeout that didn't say why. Guide-only pushes now skip publishing entirely, so they don't deploy at all.

What's left is in the postmortem's action items: start staging for a working session on a schedule, rather than by hand, and look at this report weekly.

---

## 14B.3 Demo B: branch rules and local checks

### The ruleset

GitHub → Settings → Rules → Rulesets → New ruleset → **Import a ruleset** → `.github/rulesets/main.json` → Create. Then a direct push:

```powershell
Add-Content README.md "`n"; git commit -am "try a direct push"; git push
```
```
remote: error: GH013: Repository rule violations found for refs/heads/main.
remote: - Changes must be made through a pull request.
remote: - 4 of 4 required status checks are expected.
 ! [remote rejected] main -> main (push declined due to repository rule violations)
```
```powershell
git reset --hard HEAD~1        # throw the test commit away
```

### A pull request that fails, then passes

A branch carrying a real change (the test fix below) plus a deliberate mistake, an unused import:

```powershell
git switch -c fix-local-tests
Expand-Archive -Force $HOME\Downloads\ch14-fix-tests.zip .
Add-Content ledgerline\app\incident.py "import os"
git add -A; git commit -m "Tests ignore the machine's settings"; git push -u origin fix-local-tests
```

Opening the PR started CI. **Lint and test failed** on the import; migrations, secrets and evals passed; build, signing and deploys were skipped. The merge button was blocked. Then:

```powershell
git checkout HEAD~1 -- ledgerline/app/incident.py     # the file as it was before the mistake
git commit -am "Remove the unused import"; git push
```

All four required checks passed; **Squash and merge** made it one commit on main (`015498a`).

(A first attempt pushed a branch, `try-a-bad-pr`, and fixed it, but never opened a pull request. Nothing ran: CI runs on pull requests and on pushes to main, not on pushes to other branches. The branch was deleted.)

### Local checks that lied

Before pushing Chapter 14, `scripts/check.ps1`:

```
== lint (ruff)
All checks passed!
== tests (pytest)
31 failed, 137 passed in 251.81s (0:04:11)
== secrets (gitleaks, whole history, as CI does)
35 commits scanned. no leaks found
```

The same code passed in CI. The 31 failures were all the same story: invoices stuck at `uploaded`, rate limits not reached (`assert 303 == 429`), an agent feature answering 404 instead of 402. The tests run in the dev container, and `docker compose run` gives it the stack's settings: the real job queue (so nothing was extracted in-process, as the tests expect), and `.env`'s `RATE_LIMITS` override from Chapter 13's demo. CI has neither.

A local check that fails where CI passes is worse than none: people learn to ignore it. The fix is in the tests, not the script: [`conftest.py`](../ledgerline/tests/conftest.py) now clears every variable the app reads before setting its own, so the tests run the same anywhere. Checked in my workspace with the compose stack's settings exported: 170 passed. On the laptop, after merging:

```powershell
cd ledgerline
docker compose build -q api       # the tests are baked into the dev image
.\scripts\check.ps1
```
```
All checks passed!
170 passed in 143.34s (0:02:23)
44 commits scanned. no leaks found
All checks passed.
```

Two more things the first run showed, both now handled by the script: run from the repository root, `docker compose` found no compose file ("no configuration file provided"); and without a rebuild, the tests that ran were the ones baked into the old image. `check.ps1` now changes into `ledgerline/` itself and rebuilds the dev image first.

---

## 14B.4 Demo C: an incident drill

The scenario: invoices stop being extracted. The worker is stopped on purpose.

```powershell
docker compose run --rm --no-deps api python -m app.incident start "Invoices stuck at uploaded" --sev 2
```
```
Opened 2026-12-15-1855-invoices-stuck-at-uploaded.md
```
```powershell
docker compose stop worker
docker compose run --rm api python -m scripts.upload_many --url http://api:8000 --count 10
```
```
Sent 10 uploads (10 new, 0 repeats) in 2.8 s (277 ms each). Answers: 10 x HTTP 303
```

Uploads still work, so nothing a user sees is an error: they just never come back. What does the on-call person look at?

```powershell
docker compose run --rm --no-deps api python -m app.jobs status
```
```
jobs          waiting     9   in progress     0
dead letters  waiting     0   in progress     0
```

(The queue's counts are approximate; the tenth message hadn't been counted yet.)

```powershell
docker compose run --rm --no-deps api python -m scripts.slo_report
```
```
SLO                     target     good 5m    good 30m     good 1h     good 6h   burn 5m / 1h / 6h
upload_availability      99.5%  no traffic  no traffic  no traffic  no traffic   - / - / -
upload_latency           99.0%  no traffic  no traffic  no traffic  no traffic   - / - / -
job_wait                 95.0%  no traffic  no traffic     100.00%      69.29%   - / 0.0 / 6.1
extraction_success       99.0%  no traffic  no traffic  no traffic      66.23%   - / - / 33.8

Alerts that would be firing:
  TICKET Extraction starts promptly: burn 2.9x over 3d and 6.1x over 6h, above 1x (the whole budget in 30 days)
  TICKET Extraction succeeds: burn 2.3x over 3d and 33.8x over 6h, above 1x (the whole budget in 30 days)
```

The lesson of the drill is in that table: **the job-wait SLO can't see a stopped worker.** A job's wait is recorded when it *starts*; with no worker, nothing starts, so the last 5 and 30 minutes show "no traffic", not a problem. The two alerts that would fire are about earlier hours (Chapter 11 and 12's load tests), not this. What does catch it is the queue itself: in AWS, the "oldest waiting job over 15 minutes" alarm ([`jobs.md#oldest-waiting`](../ledgerline/docs/runbooks/jobs.md#oldest-waiting)), whose first instruction is "are workers running?". An SLO measures what users experienced; a queue-age alarm measures what they're about to.

```powershell
docker compose run --rm --no-deps api python -m app.incident note "10 jobs waiting, no worker running; job_wait SLO shows <what you see>"
docker compose start worker
docker compose run --rm --no-deps api python -m app.jobs status
```
```
jobs          waiting     9   in progress     0
```
```powershell
docker compose run --rm --no-deps api python -m app.incident resolve "Worker restarted; backlog drained"
```
```
Resolved after 1 min: 2026-12-15-1855-invoices-stuck-at-uploaded.md
```

Two honest flaws, both typical of a real incident:

- The note went in with the placeholder `<what you see>` still in it: copied, not written. A timeline is only as good as what's typed into it.
- "Backlog drained" was declared seconds after starting the worker, with the queue still showing 9. Resolve when the symptom is gone (`waiting 0`, the invoices in review), not when the fix has been applied.

The incident file is in `data/incidents/`, not committed: a real one may name customers. The postmortem is what gets committed.

---

## 14B.5 Demo D: decisions and onboarding

### Decisions

[`docs/adr/`](../ledgerline/docs/adr/README.md) has eleven ADRs, one per decision from Chapters 1–13 that would be expensive to reverse, each with the options rejected. They were written after the fact, from the chapters; the test of one is whether it answers "why didn't we just...?" without anyone to ask. For example, ADR 0002 says why tenant isolation is in the database (row-level security) and not only in the app's queries: a forgotten filter returns nothing instead of another tenant's rows. And what it costs: lookups before sign-in need tables outside RLS, and every system job has to go through tenants one by one.

### A fresh clone, timed

```powershell
cd D:\mvp-to-enterprise
git clone https://github.com/Ananth170404/mvp-to-enterprise.git fresh-clone
cd fresh-clone\ledgerline
.\scripts\setup.ps1 -Project ledgerline-fresh     # its own containers and volumes
```

(The working copy's stack was stopped first: both use ports 8007 and 8180.)

**The first attempt failed.** The images built from nothing in 230 seconds (`pip install` alone 218 s), the app was ready, and then:

```
== Sign-in ready (Keycloak's first start takes ~2 minutes)
http://localhost:8180/realms/ledgerline/.well-known/openid-configuration did not answer within 420 s. See: docker compose logs
```

And I'd said to clean up with `docker compose -p ledgerline-fresh down -v` straight away, so the Keycloak log went with the containers, and the cause is unknown. That's the most common way to lose an incident's evidence: tidying up first. The setup script now prints the last 40 lines of the service's log itself when a wait times out.

**The second attempt**, with the build cache warm:

```
Ledgerline is running.
Docker is running                                           2 s
Settings (.env)                                             0 s
Build and start                                            36 s
App ready                                                  22 s
Sign-in ready (Keycloak's first start takes ~2 minutes)   132 s
Smoke check                                                 0 s
Sample invoices                                             4 s
Total                                                     197 s
```

Keycloak's log explains the 132 seconds: 84.5 s of "augmentation" (it rebuilds itself on the first start of a new container), then 71.8 s to start, import both realms and listen. It's the slowest step by far, and it happens on every new container, not only the first clone. On a truly fresh machine, add the 230-second build: about seven minutes from `git clone` to signed in. That's the number to beat.

**And the script broke the next command.** Back in the working copy:

```
PS D:\mvp-to-enterprise\mvp-to-enterprise\ledgerline> docker compose start
service "db" has no container to start
```

`-Project` set `COMPOSE_PROJECT_NAME` in the PowerShell session, and it stayed set after the script ended, so every `docker compose` in that window pointed at the deleted copy. `Remove-Item Env:COMPOSE_PROJECT_NAME` fixed the window; the script now restores the variable when it finishes, however it finishes.

---

## 14B.6 What went wrong

> **My hard-coded development keys broke main for 44 minutes.** Covered in the postmortem. Its real lesson is the reason for `check.ps1` and the ruleset: the checks I ran before pushing weren't CI's checks, and nothing stopped a push to main.

> **The local checks reported 31 failures that weren't there.** The tests used whatever the developer's environment said. Now they clear it first (14B.3).

> **A branch without a pull request runs nothing.** The first "bad PR" was never opened as one.

> **`dora.py` in the app's container: "can't open file".** The dev image predated the file. Run it with a plain Python image (14B.2).

> **The fresh-clone timeout's cause is unknown**, because the evidence was deleted before it was read. Read the logs before `down -v`; the script now shows them.

> **`setup.ps1 -Project` leaked into the session.** Fixed.

> **The drill was resolved before it was over**, with a placeholder in its timeline (14B.4).

---

## 14B.7 Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `GH013: Repository rule violations` | Pushing to main directly | A branch and a pull request |
| A pushed branch shows no checks | No pull request yet | Open the PR (the link `git push` prints) |
| The merge button is blocked | A required check failed or is still running | Open the failed check; push a fix to the same branch |
| `check.ps1`: tests fail locally, pass in CI | Tests reading the stack's settings (before the `conftest.py` fix), or an old dev image | `docker compose build -q api`; make sure `conftest.py` is current |
| `no configuration file provided: not found` | `docker compose` run outside `ledgerline/` | `cd ledgerline` (current `check.ps1` does it) |
| `dora.py`: can't open file | The dev image was built before the file existed | `docker run --rm -v "${PWD}:/w" -w /w python:3.12-slim python scripts/dora.py ...` |
| `dora.py`: HTTP 403 | GitHub's 60 requests an hour without a token | Wait, or set `GITHUB_TOKEN` (read-only is enough) |
| Deploy: "Environment paused" | Staging's database is stopped | Start it; when `available`, re-run the job |
| Setup: Keycloak "did not answer within 420 s" | First start of a new container is slow; or a real failure | Read the log the script prints, before `down -v` |
| `service "db" has no container to start` | `COMPOSE_PROJECT_NAME` left set in the window | `Remove-Item Env:COMPOSE_PROJECT_NAME` |
| Port already allocated (8007, 8180) | Two copies of the stack running | Stop one: `docker compose stop` |

---

## 14B.8 Checklist

You've seen team process in practice when you can:

- [ ] Compute your delivery metrics, and find a cause in "failed deployments, by step"
- [ ] Explain why the median lead time and the p90 tell different stories
- [ ] Show a direct push to main being refused, and a PR blocked by a failing check
- [ ] Run CI's checks locally, and explain why they must run in CI's conditions
- [ ] Run an incident drill with a timeline, and say what the SLO couldn't see
- [ ] Write a blameless postmortem whose action items have owners and dates
- [ ] Point to the ADR that explains a decision someone questions
- [ ] Time a fresh clone to a running app, and name the slowest step

---

**Next:** [Chapter 15, Playbooks by product type](15-playbooks-by-product-type.md).
