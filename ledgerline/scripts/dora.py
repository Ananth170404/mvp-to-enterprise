"""Software delivery metrics (DORA) from a GitHub repository's real history (guide Chapter 14).

    python scripts/dora.py --repo Ananth170404/mvp-to-enterprise
    python scripts/dora.py --repo OWNER/REPO --env staging --json data/dora.json

Reads, never writes. Uses GitHub's deployment records (Actions creates one for
every job with an `environment:`), their statuses, the commits on the default
branch and, for failed deployments, which step failed. GITHUB_TOKEN is
optional for a public repository (without it, GitHub allows 60 requests an
hour; this needs about one per deployment).

The five metrics, as DORA defines them (dora.dev, 2025):
  throughput
    change lead time                 commit → running in the environment
    deployment frequency             successful deployments per week
    failed deployment recovery time  a failed deployment → the next good one
  instability
    change fail rate                 failed deployments ÷ all deployments
    deployment rework rate           deployments made to fix a problem ÷ all
                                     (here: the deployed commit's message
                                     starts with fix/revert/hotfix, a proxy)

DORA measures production. Ledgerline's production has been deployed once
(Chapter 6), so staging is the environment that tells the story; the report
says which one it measured.
"""

import argparse
import json
import os
import re
import statistics
import sys
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

API = "https://api.github.com"
REWORK = re.compile(r"^(fix|revert|hotfix)\b", re.I)


def get(path: str) -> list | dict:
    url = path if path.startswith("http") else f"{API}{path}"
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "ledgerline-dora"}
    if os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:  # noqa: S310
        return json.load(r)


def pages(path: str, limit: int = 10) -> list:
    out = []
    for page in range(1, limit + 1):
        batch = get(f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
        out += batch
        if len(batch) < 100:
            break
    return out


def ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def human(delta: timedelta | None) -> str:
    if delta is None:
        return "-"
    s = delta.total_seconds()
    if s < 3600:
        return f"{s / 60:.0f} min"
    if s < 86400 * 2:
        return f"{s / 3600:.1f} h"
    return f"{s / 86400:.1f} days"


def failed_step(status: dict) -> str:
    """Which job step failed, from the Actions job the status links to."""
    m = re.search(r"/actions/runs/\d+/job/(\d+)", status.get("log_url") or status.get("target_url") or "")
    if not m:
        return "?"
    try:
        job = get(f"/repos/{REPO}/actions/jobs/{m.group(1)}")
    except Exception:  # noqa: BLE001 (old jobs expire; the report goes on)
        return "?"
    steps = [s["name"] for s in job.get("steps", []) if s.get("conclusion") == "failure"]
    return steps[0] if steps else job.get("conclusion") or "?"


def collect(env: str) -> dict:
    deployments = [d for d in pages(f"/repos/{REPO}/deployments?environment={env}")]
    commits = pages(f"/repos/{REPO}/commits?sha={get(f'/repos/{REPO}')['default_branch']}")
    order = {c["sha"]: i for i, c in enumerate(commits)}  # 0 = newest
    rows = []
    for d in sorted(deployments, key=lambda d: d["created_at"]):
        statuses = get(d["statuses_url"] + "?per_page=100")
        states = [s["state"] for s in statuses]
        # "inactive" = it succeeded, then a newer deployment replaced it.
        ok = any(s in ("success", "inactive") for s in states)
        done = next((s for s in statuses if s["state"] in ("success", "failure", "error")), statuses[0] if statuses else None)
        message = next((c["commit"]["message"] for c in commits if c["sha"] == d["sha"]), "")
        rows.append({
            "created": d["created_at"], "sha": d["sha"], "ok": ok,
            "finished": done["created_at"] if done else d["created_at"],
            "failed_step": None if ok else (failed_step(done) if done else "?"),
            "title": message.splitlines()[0][:70] if message else "",
            "rework": bool(REWORK.match(message)),
        })
    return {"deployments": rows, "commits": commits, "order": order}


def report(env: str, data: dict) -> dict:
    rows, commits, order = data["deployments"], data["commits"], data["order"]
    now = datetime.now(UTC)
    if not rows:
        sys.exit(f"No deployments to {env}.")
    start = ts(rows[0]["created"])
    weeks = max((now - start).days / 7, 1)
    good = [r for r in rows if r["ok"]]
    bad = [r for r in rows if not r["ok"]]

    # Change lead time: each commit → the first successful deployment that contains it.
    lead, waiting = [], []
    for c in commits:
        when = ts(c["commit"]["committer"]["date"])
        if when < start:
            continue
        carriers = [r for r in good if r["sha"] in order and order[r["sha"]] <= order[c["sha"]] and ts(r["finished"]) >= when]
        if carriers:
            lead.append(min(ts(r["finished"]) for r in carriers) - when)
        else:
            waiting.append((c["sha"][:7], now - when, c["commit"]["message"].splitlines()[0][:60]))

    # Failed deployment recovery time: a failure → the next success.
    recovery = []
    for r in bad:
        nxt = next((g for g in good if ts(g["finished"]) > ts(r["finished"])), None)
        recovery.append((r, ts(nxt["finished"]) - ts(r["finished"]) if nxt else None))
    streaks, current = [], None
    for r in rows:  # runs of consecutive failures
        if not r["ok"]:
            current = current or {"from": r["finished"], "count": 0}
            current["count"] += 1
            current["to"] = r["finished"]
        elif current:
            current["recovered"] = r["finished"]
            streaks.append(current)
            current = None
    if current:
        streaks.append(current)

    steps: dict[str, int] = {}
    for r in bad:
        steps[r["failed_step"]] = steps.get(r["failed_step"], 0) + 1
    recovered = [d for _, d in recovery if d is not None]
    return {
        "environment": env, "from": rows[0]["created"], "to": now.isoformat(), "weeks": round(weeks, 1),
        "deployments": len(rows), "successful": len(good), "failed": len(bad),
        "deployment_frequency_per_week": round(len(good) / weeks, 2),
        "days_with_a_deployment": len({r["finished"][:10] for r in good}),
        "lead_time_median": human(statistics.median(lead)) if lead else "-",
        "lead_time_p90": human(sorted(lead)[int(0.9 * (len(lead) - 1))]) if lead else "-",
        "commits_measured": len(lead), "commits_not_deployed": waiting,
        "change_fail_rate": round(len(bad) / len(rows), 2),
        "failed_by_step": dict(sorted(steps.items(), key=lambda kv: -kv[1])),
        "recovery_median": human(statistics.median(recovered)) if recovered else "-",
        "failure_streaks": streaks,
        "rework_rate": round(sum(r["rework"] for r in rows) / len(rows), 2),
        "rows": rows,
    }


def print_report(r: dict) -> None:
    print(f"Delivery metrics for {REPO}, environment {r['environment']}: {r['from'][:10]} to {r['to'][:10]} "
          f"({r['weeks']} weeks)\n")
    for row in r["rows"]:
        mark = "ok    " if row["ok"] else "FAILED"
        why = f"  [{row['failed_step']}]" if not row["ok"] else ""
        print(f"  {row['finished'][:16].replace('T', ' ')}  {row['sha'][:7]}  {mark}  {row['title']}{why}")
    print("\nThroughput")
    print(f"  Deployment frequency        {r['deployment_frequency_per_week']} successful a week "
          f"({r['successful']} of {r['deployments']}; on {r['days_with_a_deployment']} different days)")
    print(f"  Change lead time            median {r['lead_time_median']}, p90 {r['lead_time_p90']} "
          f"({r['commits_measured']} commits)")
    print(f"  Failed deployment recovery  median {r['recovery_median']}")
    print("Instability")
    print(f"  Change fail rate            {r['change_fail_rate']:.0%} ({r['failed']} of {r['deployments']})")
    print(f"  Deployment rework rate      {r['rework_rate']:.0%} (commit message starts with fix/revert/hotfix)")
    if r["failed_by_step"]:
        print("\nFailed deployments, by the step that failed:")
        for step, n in r["failed_by_step"].items():
            print(f"  {n:>3}  {step}")
    if r["failure_streaks"]:
        print("\nRuns of failures (nothing deployed in between):")
        for s in r["failure_streaks"]:
            end = s.get("recovered")
            length = human(ts(end) - ts(s["from"])) if end else f"{human(datetime.now(UTC) - ts(s['from']))}, still failing"
            print(f"  {s['from'][:16].replace('T', ' ')} → {(end or 'now')[:16].replace('T', ' ')}: "
                  f"{s['count']} failed deployment(s), {length}")
    if r["commits_not_deployed"]:
        print(f"\nCommits on main not yet running in {r['environment']}:")
        for sha, age, title in r["commits_not_deployed"]:
            print(f"  {sha}  waiting {human(age):>9}  {title}")


def main() -> None:
    global REPO
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", required=True, help="OWNER/NAME")
    parser.add_argument("--env", default="staging")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    REPO = args.repo
    result = report(args.env, collect(args.env))
    print_report(result)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        result["commits_not_deployed"] = [(s, str(a), t) for s, a, t in result["commits_not_deployed"]]
        args.json.write_text(json.dumps(result, indent=2, default=str))
        print(f"\nSaved {args.json}")


REPO = ""

if __name__ == "__main__":
    main()
