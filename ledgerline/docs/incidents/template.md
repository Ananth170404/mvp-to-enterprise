# <What users experienced, in a few words>

| | |
|---|---|
| Date | YYYY-MM-DD |
| Severity | 1 / 2 / 3 / 4 (docs/runbooks/README.md) |
| Duration | from first impact to resolved |
| Detected by | alert / customer / someone noticing (and how long after it started) |
| Impact | who, how many, what they couldn't do; data lost or exposed? |
| Author, reviewers | |

## Summary

Three or four sentences a customer could read: what happened, the effect, the fix.

## Timeline (UTC)

From the incident log (`python -m app.incident`), plus what happened *before* anyone knew:
the change that caused it, when impact started.

## What went wrong, and why

Work back from the effect, asking "why?" until the answers are about the system (the process,
the tooling, a missing check), not a person. "X pushed a bad change" is never the end: why could
a bad change reach users unnoticed?

## What went well

Detection, tooling, decisions worth keeping.

## What was lucky

The things that limited the damage without anyone designing them to. Each is an action item in
disguise.

## Action items

| Action | Kind (prevent / detect / mitigate) | Owner | Due | Done |
|---|---|---|---|---|

Few, specific, owned and dated. "Be more careful" isn't an action item.
