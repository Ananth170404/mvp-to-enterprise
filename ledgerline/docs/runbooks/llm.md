# Model runbooks

## llm-cost

**Means:** estimated model spend in the last hour is above the alarm's threshold.

**First:** `Ledgerline/<Env>/LLM spend by model and tenant`. One tenant? One model? A loop
(the same invoice extracted again and again: count per invoice_id)?

**Usual causes:** a retry loop; an agent without its budget (Chapter 10 budgets per run); abuse
through one tenant's uploads (rate limits, plan quotas: Chapter 12); a leaked API key used
elsewhere (the provider's console shows usage we didn't record: **rotate the key now**, Sev 1).

## provider-overloaded

**Means:** the model provider is answering 503/504 (no alarm of its own: it shows as
**extraction-failures** and as skipped calls from open circuit breakers).

**What to do:** confirm on the provider's status page. Wait; don't raise retries (it makes their
overload, and your cost, worse). Afterwards re-extract the failed invoices with
`python -m app.make_work`. If it lasts hours, consider a second provider for the fallback route:
a fallback on the same provider doesn't help when the provider is down (Chapter 12, part 2).
