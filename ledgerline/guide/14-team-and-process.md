# Chapter 14: Team and process

> **In this chapter:** the habits that let more than one person change a production system safely, and let the same person do it at 3 a.m. Measuring delivery (the five DORA metrics) from the history you already have. Pull requests with required checks, code owners, and checking locally what CI will check. On-call: severity, runbooks linked from every alert, an incident log. Blameless postmortems. Architecture decision records. Onboarding that takes one command.
>
> **Part 2, [Team and process in practice](14b-team-demos.md),** runs all of it on Ledgerline's real history. The delivery metrics found two incidents nobody had noticed: 14 of 25 staging deployments had failed, every one at the same step, with one 22.9-day stretch where nothing deployed; and every push to main had been blocked by the secret scanner for 44 minutes. A direct push to main was refused; a pull request with an unused import couldn't merge until it was fixed. An incident drill ran from first symptom to resolution. A fresh clone was running in 197 seconds, after a first attempt that timed out and left no evidence.

---

## 14.1 Why process, and how much

Up to now, Ledgerline has been built by one person pushing to main. That works until one of three things happens: a second person joins, the first person forgets what they decided in October, or something breaks while nobody is looking. Process is the set of habits that make those survivable.

Good process makes the right thing the easy thing. It is mostly automation and short written records, not meetings:

| Without it | With it | Ledgerline |
|---|---|---|
| "Is shipping getting slower?" is a feeling | Five numbers, from the history you already have | `scripts/dora.py` |
| Main breaks; everyone's next push fails too | Changes reach main only after the checks pass | Ruleset + required checks |
| The checks fail in CI, after the push | The same checks run on your machine first | `scripts/check.ps1` |
| An alert fires; the person on call guesses | Every alert links to what to do | `docs/runbooks/` |
| The same incident happens twice | Written down, causes fixed, tracked | `docs/incidents/` |
| "Why on earth did we do it this way?" | One page per decision, with the options rejected | `docs/adr/` |
| A new person's first week is setup | One command, timed | `scripts/setup.ps1` |

How much depends on the cost of a mistake, not on the size of the team. A solo developer with paying customers needs required checks and runbooks; a ten-person team building a prototype may not. Add a habit when its absence has cost you something, or obviously will. Every piece of this chapter was added to Ledgerline because something in its own history showed it was missing (part 2).

---

## 14.2 Measuring delivery: the DORA metrics

DORA (DevOps Research and Assessment, dora.dev) has studied for a decade what separates teams that deliver well from those that don't. Its current model has five metrics, in two groups:

| Metric | Question | Measured as |
|---|---|---|
| **Change lead time** | How long from a change being committed to it running? | Commit time → first successful deployment containing it |
| **Deployment frequency** | How often do we ship? | Successful deployments per week |
| **Failed deployment recovery time** | When a deployment fails, how long until we've recovered? | Failed deployment → the next good one |
| **Change fail rate** | How often does a deployment fail? | Failed deployments ÷ all deployments |
| **Deployment rework rate** | How much shipping is fixing what we just shipped? | Deployments made to fix a problem ÷ all |

The first three are **throughput**; the last two are **instability**. DORA's central finding is that they move together: the teams that ship most often also fail least, because small, frequent changes are easy to check and easy to undo. Speed and stability are not a trade-off to manage, they're one capability.

### Where the numbers come from

You don't need a metrics product. Everything is in the history you already have:

- **Deployments:** GitHub records one for every Actions job that names an `environment:`, with statuses (success, failure) and the commit. Ledgerline's CI has done that since Chapter 2.
- **Commits:** the default branch, with times.
- **Why a deployment failed:** the job's steps.

`scripts/dora.py` reads those through GitHub's API (no token needed for a public repository) and prints the five numbers, the deployment list, failures by step, runs of failures, and the commits on main not yet deployed.

### Reading them honestly

- **Measure the environment that tells the story.** DORA means production. Ledgerline's production has been deployed once, so staging is measured, and the report says so.
- **Medians and the tail.** A median lead time of 17 minutes and a p90 of 7.7 days (Ledgerline's real numbers) are different stories: the median is the pipeline, the tail is what's stuck behind it.
- **Proxies are proxies.** "Rework" needs to know which deployments were fixes. Ledgerline uses "the commit message starts with fix, revert or hotfix", and its real history shows the gap: commits that were fixes didn't say so, so it reads 0%.
- **Look at the lists, not just the numbers.** The most useful lines in the report are "failed deployments, by the step that failed" and "commits not yet running". Both of Ledgerline's incidents in part 2 were found there.
- **Never a target for individuals.** The moment deployment frequency is someone's goal, the numbers improve and delivery doesn't. Use them to find where the system is stuck, then fix the system.

Look weekly. A number that changes is a question; a list that grows is an answer.

---

## 14.3 Changes go through pull requests

A pull request (PR) is a proposed change that the checks and, ideally, another person look at before it reaches main. The rule that makes it work is that main **can't** be changed any other way.

### Branch rules

GitHub's rulesets (Settings → Rules) apply to branches by name. Ledgerline's, kept in the repo as [`.github/rulesets/main.json`](../.github/rulesets/main.json) so it's reviewed like code:

| Rule | Why |
|---|---|
| Changes through a pull request | Nothing reaches main without the checks |
| Required status checks: lint and test, migrations, secrets and infrastructure, the production image | The four jobs that protect main. Model evals and deploys aren't required: they don't run on every PR |
| The branch needn't be up to date with main ("strict" off) | Checks re-run on every push to the PR anyway; requiring a rebase before each merge costs a CI run for little, with one author. Turn it on when several PRs land a day |
| Squash merge only, linear history | One commit per change on main: easy to read, easy to revert |
| Stale approvals dismissed; conversations resolved | An approval is for the code as it was |
| No deletion, no force push | Main's history can't be rewritten |
| No bypass | Including for the owner. Emergencies go through a PR too; a fast one |

Required approvals are 0 today, because there is one person: a rule nobody can satisfy gets switched off, and then nothing protects main. Set it to 1 the day a second person can review.

### Code owners

[`.github/CODEOWNERS`](../.github/CODEOWNERS) says who must review what. GitHub asks them automatically and, with "require review from code owners" on, won't merge without one. That rule is off in Ledgerline's ruleset for the same reason approvals are 0: the only owner can't approve their own PR. List the paths where a mistake loses data, opens a hole or costs money: migrations, infrastructure, sign-in, tenant deletion, CI itself. As the team grows, give each area to the people who carry its pager.

### What review is for

Not style: the linter does that. A reviewer asks:

- Does it do what the PR says, and does the PR say why?
- What happens when it fails, half-way, or runs twice?
- Can one tenant see or change another's data?
- Is it reversible? Migrations especially (Chapter 5).
- Will the person on call understand the logs and alerts it adds?

The [pull request template](../.github/pull_request_template.md) asks the author first: what and why, how it was checked, and which risks it touches (a migration, infrastructure, sign-in or tenant isolation, cost). Small PRs get real reviews; a 2,000-line PR gets "LGTM". Dependency PRs from Dependabot (Chapter 8) are reviewed like anyone's: read the changelog for majors, let the checks speak for minors.

### Check locally what CI checks

A PR that fails CI costs a round trip; a push to main that fails CI (before the rules) cost everyone. `scripts/check.ps1` (and `check.sh`) runs CI's checks in the dev container: lint, the tests, and the secret scan over the whole history, as CI does. The local checks must be **the same** checks, in the same conditions: part 2 shows what happens when the tests quietly use the developer's settings instead of CI's.

---

## 14.4 A pipeline that tells the truth

CI is part of the process: it is what every change goes through. Two properties matter as much as speed:

- **It only does what's needed.** A push that changes only Markdown doesn't need an image built, signed and deployed. Ledgerline's CI now asks "does this push change anything that runs?" and skips publishing if not. Six of Ledgerline's fourteen failed deployments were guide-only pushes.
- **When it fails, it says why, quickly.** A deployment to an environment that's paused used to wait for the migration to time out, minutes later, with a message about tasks. Now the deploy script checks the database first and fails in seconds: "Not deployed: the database ledgerline-staging is 'stopped' (paused?)".

And a failure on main is an incident, however small: everything behind it is stuck. Someone must find out within minutes, not by accident.

---

## 14.5 On-call and incidents

On-call means someone is responsible, at a given time, for responding when production needs a person. For a small team that's a rotation of a week each; for one person, it's knowing which alerts wake you and which wait.

### Severity

Agree in advance what each level means and how fast it gets a response, so nobody decides at 3 a.m.:

| Sev | Means | Response |
|---|---|---|
| 1 | Customers can't use it, or data is at risk | Now, any hour |
| 2 | A core function degraded for many | Within 30 min in working hours |
| 3 | Degraded for few, or a workaround exists | Next working day |
| 4 | Nothing user-facing yet | Normal flow of work |

When unsure, pick the higher one: downgrading is free.

### Runbooks

A runbook is what the person paged needs: what the alert means, what to look at first, the usual causes and fixes, when to escalate. Ledgerline's alarms (Chapters 3, 6, 11, 12) each now say where theirs is: every alarm description ends with `Runbook: https://github.com/.../runbooks/jobs.md#oldest-waiting`, so the link is in the email and the console. A runbook that didn't help is fixed as part of the incident.

### Roles

For anything sev 2 or worse, three hats, even if one person wears two:

- **Incident lead:** decides, delegates, doesn't debug.
- **Comms:** updates customers and the team on a schedule ("every 30 minutes, even if nothing changed").
- **Scribe:** writes the timeline as it happens.

The timeline is the one that gets skipped and the one the postmortem needs. `python -m app.incident start/note/resolve` keeps it with timestamps, from the same terminal you're debugging in.

### The first 15 minutes

Acknowledge (so nobody starts in parallel without knowing). Set the severity. Open the incident log. **Mitigate before you diagnose**: roll back, scale up, pause the worker, turn off the feature. Then find the cause. Customers care about the first, and the second is easier when nothing is on fire.

---

## 14.6 Blameless postmortems

After an incident, write down what happened so it doesn't happen again. **Blameless** means the question is "what let this happen?", never "who did this?". People make the mistakes the system allows; if the answer is "be more careful", the next person will make the same one.

A postmortem ([template](../ledgerline/docs/incidents/template.md)):

- **Summary:** what happened, impact, in a paragraph.
- **Timeline:** from the incident log, in UTC.
- **What went wrong, and why:** ask "why" until the answer is something you can change. "The deploy failed" → "the database was stopped" → "the pipeline doesn't know staging can be paused" → "and a failure tells nobody".
- **What went well:** what to keep.
- **What was lucky:** the most important section. Luck is a control you don't own.
- **Action items:** each with a kind (*prevent*, *detect*, *mitigate*), an owner and a date, tracked like any other work. A postmortem with no done action items was a story.

Write one for every sev 1–2, and for anything that surprised you. Ledgerline's first two (part 2) are both sev 3–4, both found by the delivery metrics, both with every "prevent" item done in this chapter.

---

## 14.7 Decisions, written down

An **architecture decision record (ADR)** is one short page: the context, the decision, the options rejected and why, and the consequences, good and bad. Numbered, never edited after acceptance; a changed mind is a new ADR that *supersedes* the old one.

Write one when a decision is expensive to reverse, or when someone will one day ask "why didn't we just...?". Not for every library choice.

Ledgerline's eleven ([`docs/adr/`](../ledgerline/docs/adr/README.md)) are written after the fact, from Chapters 1–13: one app and one database; tenant isolation by row-level security; a queue with an outbox; ECS and Terraform; every change checked, signed and deployed by CI; OIDC sign-in; cheap model first with evals as the gate; agents propose, people approve; SLOs with burn-rate alerts; billing from an insert-only ledger; offboarding as a certified operation. Writing them later is still worth it: the "options rejected" section is what saves the next person a week.

---

## 14.8 Onboarding

The measure is **time to first merged change**. The biggest part of it, usually, is getting the thing running.

- **One command**, from a fresh clone to a working app with sample data: `scripts/setup.ps1` (Windows) or `setup.sh`. It checks Docker, creates `.env` from the example (fake model, development sign-in: no keys needed), builds, waits for each service, smoke-tests the sign-in page, and generates sample invoices. It prints how long each step took, because the slow one is what to fix next.
- **One page** for how we work: [`CONTRIBUTING.md`](../CONTRIBUTING.md): day one, making a change, reviewing, decisions, incidents, secrets.
- **A first task** that touches the real flow: a small bug, a runbook made better after reading it.

Run the onboarding yourself, from a fresh clone, every few months. It rots silently: part 2's first attempt timed out.

---

## 14.9 As the team grows

| Team | What changes |
|---|---|
| 1 | Required checks, runbooks, postmortems for yourself. Approvals 0 |
| 2–5 | One required approval. Code owners by area. A weekly on-call rotation with a handover note. Postmortems read together |
| 5–15 | Teams own services or areas end to end (they're on call for what they ship). An incident commander rota. ADRs reviewed before, not after |
| 15+ | Platform team for CI, environments, observability. Service ownership in a catalogue. Error budgets (Chapter 11) decide when a team stops shipping features to fix reliability |

The habits from this chapter carry over unchanged; who does them changes.

---

## 14.10 What Ledgerline does

| Concern | Where |
|---|---|
| Delivery metrics | [`scripts/dora.py`](../ledgerline/scripts/dora.py) |
| Skip publishing pushes that change nothing that runs | [`.github/workflows/ci.yml`](../.github/workflows/ci.yml), "Does this push change anything that runs?" |
| Fail fast when staging is paused | [`scripts/deploy_ecs.sh`](../ledgerline/scripts/deploy_ecs.sh); `rds:DescribeDBInstances` in [`ci.tf`](../ledgerline/infra/modules/environment/ci.tf) |
| Branch rules, owners, PR template | [`.github/rulesets/main.json`](../.github/rulesets/main.json), [`CODEOWNERS`](../.github/CODEOWNERS), [`pull_request_template.md`](../.github/pull_request_template.md) |
| CI's checks locally | [`scripts/check.ps1`](../ledgerline/scripts/check.ps1), `check.sh` |
| Runbooks, linked from every alarm | [`docs/runbooks/`](../ledgerline/docs/runbooks/README.md); `runbook_base_url` in the environment module |
| Incident log | [`app/incident.py`](../ledgerline/app/incident.py) |
| Postmortems | [`docs/incidents/`](../ledgerline/docs/incidents/) |
| Decisions | [`docs/adr/`](../ledgerline/docs/adr/README.md) |
| Onboarding | [`scripts/setup.ps1`](../ledgerline/scripts/setup.ps1), `setup.sh`, [`CONTRIBUTING.md`](../CONTRIBUTING.md) |

---

## 14.11 Checklist

- [ ] The five delivery metrics computed from your real history, weekly
- [ ] Nothing reaches main except by pull request, with the protecting checks required and no bypass
- [ ] Code owners for the paths where a mistake loses data, opens a hole or costs money
- [ ] The checks CI runs can be run locally, in the same conditions
- [ ] CI skips what doesn't need to run, and fails fast with a reason
- [ ] A failure on main is noticed in minutes
- [ ] Severity levels agreed in advance
- [ ] Every alert links to a runbook
- [ ] Incidents have a timeline written as they happen
- [ ] Blameless postmortems with owned, dated, tracked action items
- [ ] Decisions that are expensive to reverse have an ADR
- [ ] A fresh clone runs with one command, and someone timed it recently

---

**Next:** [Part 2, Team and process in practice](14b-team-demos.md).
