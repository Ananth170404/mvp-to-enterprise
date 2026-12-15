## What and why

<!-- One or two sentences. Link the issue, ADR or incident if there is one. -->

## How it was checked

<!-- Tests added or changed; what you ran by hand; screenshots for UI. -->

## Risk

- [ ] Database migration (is it backward compatible: does the old code still run after it?)
- [ ] Infrastructure change (`terraform plan` output read, not just counted)
- [ ] Sign-in, permissions or tenant isolation
- [ ] Cost (model calls, AWS resources)
- [ ] None of these

## Before merging

- [ ] Tests and lint pass locally (`scripts/check.ps1` or `scripts/check.sh`)
- [ ] New settings are in `.env.example`, and safe defaults refuse in production where they must
- [ ] Guide or runbook updated if behaviour or operations changed
