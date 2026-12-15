# On-call runbooks

Every alert links to a section here (the alarm's description says which).
A runbook is what the person woken at 3 a.m. needs: what the alert means,
what to look at first, the usual causes and their fixes, and when to get help.
If you handle an alert this page didn't prepare you for, fixing the page is
part of resolving the incident.

| Area | Alerts |
|---|---|
| [web.md](web.md) | availability burn, latency p95, no healthy targets, uptime, error logs |
| [jobs.md](jobs.md) | dead letters, oldest waiting job, extraction slow, extraction failures |
| [llm.md](llm.md) | LLM cost per hour, model provider overloaded |
| [cost.md](cost.md) | AWS budget, cost anomaly |
| [deploys.md](deploys.md) | deployment failed, CI failing on main, sign-in provider down |

## Severity

| Sev | Means | Example | Response |
|---|---|---|---|
| 1 | Customers can't use Ledgerline, or data is at risk | Site down; one tenant sees another's data; a leaked key | Now, any hour. Incident lead + comms. Status updates every 30 min |
| 2 | A core function is degraded for many | Extractions failing or hours late; uploads slow | Within 30 min in working hours, 1 h otherwise |
| 3 | Degraded for few, or a workaround exists | One tenant's SSO misconfigured; a slow report | Next working day |
| 4 | Nothing user-facing yet | Budget forecast over; staging deploy failing | In the normal flow of work, with a ticket |

When unsure, pick the higher one: downgrading later is free.

## The first 15 minutes

1. **Acknowledge**, so nobody else starts in parallel without knowing.
2. **Open an incident log**: `python -m app.incident start "Extractions failing" --sev 2`. Every
   `python -m app.incident note "..."` is timestamped; the postmortem's timeline comes from it.
3. **Look before touching**: the dashboard (`dashboard_url` from Terraform, or Grafana locally),
   the alert's runbook section, recent deploys (`python scripts/dora.py --repo ...` lists them).
4. **Stop the bleeding before finding the cause**: roll back the last deploy, scale up, turn a
   feature off. A rollback you didn't need costs minutes; a diagnosis while customers wait costs more.
5. **Sev 1-2: say something**, to affected customers or the status page, even "we're
   investigating". Silence reads as not knowing.

## Roles (Sev 1-2)

- **Incident lead**: decides, delegates, keeps the log. Doesn't debug.
- **Fixer(s)**: investigate and change things, saying what they change before they do.
- **Comms**: customers and the rest of the company. Alone on call, you are all three: write
  the log anyway.

## After

`python -m app.incident resolve "..."`, then a postmortem within 5 working days for every
Sev 1-2 (and any Sev 3 that surprised you): [docs/incidents/template.md](../incidents/template.md).
Blameless: the question is what made the mistake easy, not who made it.
