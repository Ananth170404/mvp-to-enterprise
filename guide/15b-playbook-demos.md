# Chapter 15, part 2: Playbooks in practice

> **In this part:** the readiness check run over Ledgerline's own history. As a B2B SaaS with AI, version 0 had evidence for 9 of the 22 practices that matter *now*; Chapter 7 had 19; today, all 22. At each point, its "next" line named roughly what the following chapters did. The same code judged as a consumer app gets a different list: analytics and abuse controls first. The check was wrong four times (a user role called "clerk" counted as the Clerk sign-in product), and right once in a way nobody expected: it found a copy of the repository inside itself, committed two PRs earlier with every check green. Concepts are in [part 1](15-playbooks-by-product-type.md).

Run on 16 December 2026 on a Windows laptop (PowerShell 5, Docker Desktop). Re-runs after the fixes come from my Linux workspace and are marked "(workspace)".

---

## Contents

- [15B.1 What changed](#15b1-what-changed)
- [15B.2 Demo A: Ledgerline over time](#15b2-demo-a-ledgerline-over-time)
- [15B.3 Demo B: the same code as a different product](#15b3-demo-b-the-same-code-as-a-different-product)
- [15B.4 What the check got wrong](#15b4-what-the-check-got-wrong)
- [15B.5 What the check found](#15b5-what-the-check-found)
- [15B.6 Troubleshooting](#15b6-troubleshooting)
- [15B.7 Checklist](#15b7-checklist)

---

## 15B.1 What changed

| File | What it does |
|---|---|
| [`scripts/readiness.py`](../ledgerline/scripts/readiness.py) | New. 51 practices, each with its chapter, its priority for 7 product types, and the evidence to look for. `--type` (several combine), `--path`, `--json`, `--list-types`. Standard library only |
| [`tests/test_readiness.py`](../ledgerline/tests/test_readiness.py) | New. An empty repository; evidence found and Markdown ignored; types combining; an unknown type. 174 tests in all |

It needs only Python, so it runs in a plain Python container. For old versions, `git worktree` checks a commit out into a separate folder without touching the working copy:

```powershell
git worktree add ..\ledgerline-v0 679fd31        # "Chapter 0-1 guide and Ledgerline v0"
git worktree add ..\ledgerline-ch7 a52dabf       # "Chapter 7: sign-in ..., row-level security"
docker run --rm -v "D:\mvp-to-enterprise\ledgerline-v0:/r" -v "${PWD}:/w" -w /w python:3.12-slim python ledgerline/scripts/readiness.py --type saas,ai --path /r
```

The script comes from today's checkout (`/w`), and the version it checks is mounted at `/r`. Afterwards: `git worktree remove ..\ledgerline-v0`.

---

## 15B.2 Demo A: Ledgerline over time

As `--type saas,ai`:

| | Now | Soon | Later | "Next" |
|---|---|---|---|---|
| Version 0 (19 Oct) | 9 of 22 | 1 of 19 | 0 of 10 | CI (ch 2); structured logs (ch 3); alerts (ch 3) |
| Chapter 7 (22 Nov) | 19 of 22 | 8 of 19 | 1 of 10 | security headers (ch 8); prompt-injection defences (ch 9); cloud budgets (ch 12) |
| Today (16 Dec) | **22 of 22** | 17 of 19 | 6 of 10 | abuse and spam controls (ch 15) |

Version 0 in full, the part that matters:

```
NOW  9 of 22
  ✗ CI runs the checks on every change                      ch 2
  ✗ Structured (JSON) logs                                  ch 3
  ✗ Alerts that reach a person                              ch 3
  ✗ Error tracking                                          ch 3
  ✗ Automated backups with a retention you chose            ch 5
  ✗ Slow work on a queue, not in the request                ch 6
  ✗ Each customer's data isolated (RLS or enforced scoping) ch 7
  ✗ Rate limits                                             ch 8
  ✗ Secret scanning in CI                                   ch 8
  ✗ Dependency updates and vulnerability scans              ch 8
  ✗ Security headers (CSP, HSTS)                            ch 8
  ✗ Prompt-injection defences                               ch 9
  ✗ Cloud budgets and anomaly alerts                        ch 12
  ✓ Automated tests                                         ch 1   ledgerline/tests/test_flow.py
  ✓ A README that says how to run it                        ch 1   README.md
  ✓ Settings from the environment, with an example file     ch 2   ledgerline/.env.example
  ✓ A health/readiness endpoint                             ch 2   ledgerline/app/main.py:82
  ✓ Versioned schema migrations                             ch 5   ledgerline/migrations/env.py
  ✓ Sign-in through an identity provider                    ch 7   ledgerline/app/models.py:58
  ✓ Evals gate model and prompt changes                     ch 9   ledgerline/scripts/run_evals.py
  ✓ Model cost tracked per call                             ch 9   ledgerline/app/extraction.py:78
  ✓ An append-only audit log                                ch 13  ledgerline/app/audit.py:3
```

Reading the three runs together:

- **Version 0 was an honest MVP** (Chapter 1's word). Tests, migrations, evals, cost per call and an audit log from the start: the things that are cheap on day one and expensive to add later. Everything about *running* it (CI, logs, alerts, backups) was missing, and that's exactly where the check says to start, and where Chapters 2 and 3 went.
- **The guide's order mostly matched the playbook's.** At Chapter 7, the check's next three were headers (Chapter 8), injection defences (Chapter 9) and budgets (Chapter 12).
- **Except budgets.** Cloud budgets are *now* for every type in the table, and Ledgerline ran on AWS from Chapter 2 to Chapter 12 without one. The free plan's credits made it feel safe; Chapter 12 then found that budgets on cost *after* credits would have stayed at zero while real usage grew. A budget costs ten minutes and belongs in Chapter 2. That's the one place where following the playbook would have beaten following the guide.
- **"Now" isn't "done".** 22 of 22 means there's evidence for each practice, not that each works. Chapter 14 found the deploys had been failing for weeks while "CI" and "alerts" both had perfectly good evidence.

---

## 15B.3 Demo B: the same code as a different product

```powershell
docker run --rm -v "${PWD}:/w" -w /w python:3.12-slim python ledgerline/scripts/readiness.py --type consumer
```
```
NOW  20 of 22
  ✗ Abuse and spam controls (captcha, moderation)           ch 15
  ✗ Product analytics (what people actually do)             ch 15
  ...
SOON  13 of 15
  ✗ Payment webhooks verified and idempotent                ch 12
  ✗ Feature flags                                           ch 15
  ...
LATER  5 of 5
  ✓ An append-only audit log                                ch 13  ledgerline/app/admin.py:30
  ...
Next: Abuse and spam controls (captcha, moderation) (ch 15); Product analytics (what people actually do) (ch 15)
```

The same files, a different verdict:

- **Two gaps become urgent.** As a SaaS, abuse controls and analytics were *soon*; as a consumer app they're *now*, because consumer apps have public sign-up (bots arrive on day one) and live or die by whether people come back.
- **Fewer practices count.** 15 *soon* instead of 19, 5 *later* instead of 10: customer SSO, audit export and metering drop out entirely. A consumer app built to Ledgerline's enterprise list would have spent weeks on things its users will never see.
- **The ✗ is a question.** Does Ledgerline itself need a captcha? It has no public sign-up: people are invited or arrive through their company's SSO. So for Ledgerline the answer is "not yet, and here's why". For a consumer app, the same ✗ is the top of the list.

---

## 15B.4 What the check got wrong

The evidence column is worth reading line by line. Four were wrong:

| Run | Line | Evidence | What it really was |
|---|---|---|---|
| Version 0 | ✓ Sign-in through an identity provider | `app/models.py:58` | A comment about the user role **"clerk"**, matched as **Clerk**, a sign-in product. Version 0 had development sign-in only; real sign-in came in Chapter 7 |
| Chapter 7 | ✓ Rate limits | `infra/lambda-demo/main.tf:184` | API Gateway throttling in Chapter 4's Lambda demo: real rate limiting, but not on the app customers use. That arrived in Chapter 8 |
| Today | ✓ Rate limits | `ledgerline/.env:32` | The laptop's own `.env`, a local secrets file that isn't in the repository at all. It printed a path and line number, never contents; it still had no business opening that file |
| Today | ✓ Data export and deletion | `.github/CODEOWNERS:16` | The line in CODEOWNERS that names `tenant_data.py`. A list of paths, not the feature (which does exist, in `tenant_data.py` itself) |

Fixes in `readiness.py`: the sign-in pattern looks for real provider configuration (`openid-configuration`, `OIDC_DISCOVERY`, `@clerk/`...) and ignores CI's own OIDC login to AWS; `.env` files are never opened (only `.env.example`); files with no extension aren't searched. Re-run (workspace): version 0 is **8 of 22**, sign-in ✗; Chapter 7 and today are unchanged, now with sign-in evidence from `docker-compose.yml` (Keycloak's discovery URL).

The Lambda-demo throttling stays a ✓. The pattern is right, but the code it found isn't the product. A heuristic can't tell the two apart, which is why the output says what it found, where.

---

## 15B.5 What the check found

One evidence line pointed somewhere that shouldn't exist:

```
  ✓ One-command setup for a new developer                   ch 14  ledgerline/ledgerline/scripts/setup.ps1
```

`ledgerline/ledgerline/`? On GitHub, the Chapter 14 guides PR (#12, commit `a722451`) had added:

```
added    ledgerline/guide/13b-enterprise-demos.md
added    ledgerline/guide/14-team-and-process.md
added    ledgerline/guide/14b-team-demos.md
added    ledgerline/ledgerline/docs/incidents/... (2 files)
added    ledgerline/ledgerline/scripts/check.ps1, check.sh, setup.ps1, setup.sh
modified ledgerline/README.md
```

alongside the correct changes. The Chapter 14 archive had most likely been expanded twice, once at the repository root and once inside `ledgerline/`, and both went into the commit. The copies were harmless clutter. **`ledgerline/README.md` wasn't**: it had been overwritten by the guide's README, so Ledgerline's own README (what it is, how to run it, how it grew) was gone from main.

All four required checks passed on that PR. None of them looks at *where* files are: the tests ran against the right files, and the wrong ones were simply never imported. Branch rules and CI protect against broken code, not against a misplaced folder. A person reading the PR's "Files changed" tab would have seen `ledgerline/guide/` and stopped. With required approvals at 0 (Chapter 14), nobody had to.

The fix: restore `ledgerline/README.md` from the commit before, delete both copies. And a habit for PRs: read the list of files changed before merging, every time, even your own. It takes ten seconds.

---

## 15B.6 Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `can't open file '/w/ledgerline/scripts/readiness.py'` | Main pulled before the PR was merged | Wait for "Merged", then `git pull` |
| `failed to connect to the docker API at npipe:...` | Docker Desktop not running | Start it; wait for "Engine running" |
| Checking an old version: the script's missing | Old commits don't have it | Run today's script (`/w`) against the old worktree (`--path /r`) |
| `git worktree add`: already exists | A previous worktree wasn't removed | `git worktree remove ..\ledgerline-v0` (or `git worktree prune`) |
| A ✓ that's wrong | Heuristic match | Read the evidence path; fix the pattern in `CHECKS` |
| A ✗ for something you have | Done with a tool the patterns don't know | Add it to the practice's pattern, or note why |
| Evidence under an odd path | A stray copy in the repository | `git status`, and look at the folder (15B.5) |

---

## 15B.7 Checklist

You've seen the playbooks in practice when you can:

- [ ] Run the readiness check for your product's types, and explain its top three
- [ ] Run it against an old commit, and see where your product came from
- [ ] Explain why the same code gets different "next" lines as a SaaS and as a consumer app
- [ ] Find a wrong ✓ by reading its evidence
- [ ] Say which practice Ledgerline took too late, and what it would have cost

---

That's the end of the guide. Ledgerline went from a script that read invoices to a product a large company could buy, and every chapter's part 2 recorded what actually happened on the way, including everything that went wrong. Find your product's type in [part 1](15-playbooks-by-product-type.md), run the check, and start at the top of your list.
