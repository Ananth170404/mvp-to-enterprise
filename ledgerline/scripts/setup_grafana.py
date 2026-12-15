"""Create the SLO dashboard and burn-rate alert rules in Grafana (guide Chapter 11).

    docker compose run --rm --no-deps api python -m scripts.setup_grafana
    docker compose run --rm --no-deps api python -m scripts.setup_grafana --dry-run   # print, change nothing

Everything comes from app/slo.py, so the dashboard, the alerts and
scripts/slo_report.py always agree. Run it again after changing an SLO: it
replaces what it made (same UIDs) and touches nothing else.

Locally it talks to the otel-lgtm container's Grafana, which lets anyone in as
an admin (it's a development image). Elsewhere, set GRAFANA_URL and a service
account token in GRAFANA_TOKEN.
"""

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.request

from app.slo import ALERTS, SLOS, by_name

GRAFANA = os.getenv("GRAFANA_URL", "http://otel-lgtm:3000").rstrip("/")
FOLDER_UID = "ledgerline-slos"
DASHBOARD_UID = "ledgerline-slos"
RULE_GROUP = "slo-burn-rates"


def call(method: str, path: str, body: dict | None = None, ok_missing: bool = False):
    headers = {"Content-Type": "application/json", "Accept": "application/json",
               # Rules made by this script stay editable in the Grafana UI.
               "X-Disable-Provenance": "true"}
    if os.getenv("GRAFANA_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GRAFANA_TOKEN']}"
    elif os.getenv("GRAFANA_PASSWORD"):
        user = os.getenv("GRAFANA_USER", "admin")
        headers["Authorization"] = "Basic " + base64.b64encode(f"{user}:{os.environ['GRAFANA_PASSWORD']}".encode()).decode()
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(f"{GRAFANA}{path}", data=data, method=method, headers=headers)  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=15) as response:  # noqa: S310 (a configured URL)
            text = response.read().decode()
            return json.loads(text) if text else None
    except urllib.error.HTTPError as exc:
        if ok_missing and exc.code == 404:
            return None
        sys.exit(f"Grafana {method} {path}: HTTP {exc.code} {exc.read().decode()[:400]}")


def prometheus_uid() -> str:
    sources = [s for s in call("GET", "/api/datasources") if s.get("type") == "prometheus"]
    if not sources:
        sys.exit("No Prometheus data source in Grafana.")
    return sources[0]["uid"]


# ---------------------------------------------------------------- the dashboard

def dashboard(prom: str) -> dict:
    ds = {"type": "prometheus", "uid": prom}
    panels, y = [], 0
    for slo in SLOS:
        panels.append({
            "type": "timeseries", "title": f"{slo.title}: good events (target {slo.objective:.1%})",
            "description": f"{slo.user_sees}. Good / all, over each window.",
            "gridPos": {"h": 8, "w": 12, "x": 0, "y": y}, "datasource": ds,
            "targets": [{"refId": w, "expr": f"1 - {slo.error_ratio(w)}", "legendFormat": w, "datasource": ds}
                        for w in ["5m", "1h"]],
            "fieldConfig": {"defaults": {
                "unit": "percentunit", "min": 0, "max": 1,
                "thresholds": {"mode": "absolute", "steps": [{"color": "red", "value": None},
                                                             {"color": "green", "value": slo.objective}]},
                "custom": {"thresholdsStyle": {"mode": "line"}},
            }, "overrides": []},
        })
        panels.append({
            "type": "timeseries", "title": f"{slo.title}: burn rate",
            "description": "1 = spending exactly the 30-day budget; the red line (14.4) pages if the 1h and 5m lines are both above it.",
            "gridPos": {"h": 8, "w": 12, "x": 12, "y": y}, "datasource": ds,
            "targets": [{"refId": w, "expr": slo.burn_rate(w), "legendFormat": w, "datasource": ds}
                        for w in ["5m", "1h", "6h"]],
            "fieldConfig": {"defaults": {
                "min": 0,
                "thresholds": {"mode": "absolute", "steps": [{"color": "green", "value": None},
                                                             {"color": "orange", "value": 6},
                                                             {"color": "red", "value": 14.4}]},
                "custom": {"thresholdsStyle": {"mode": "line"}},
            }, "overrides": []},
        })
        y += 8
    # What the load test and the drills push on (Chapter 11).
    panels.append({
        "type": "timeseries", "title": "Database connections in use (per process)",
        "gridPos": {"h": 8, "w": 12, "x": 0, "y": y}, "datasource": ds,
        "targets": [{"refId": "A", "expr": 'max by (instance) (ledgerline_db_pool_connections{state="in_use"})',
                     "legendFormat": "{{instance}}", "datasource": ds}],
        "fieldConfig": {"defaults": {"min": 0}, "overrides": []},
    })
    panels.append({
        "type": "timeseries", "title": "Uploads per second, by status",
        "gridPos": {"h": 8, "w": 12, "x": 12, "y": y}, "datasource": ds,
        "targets": [{"refId": "A", "expr": 'sum by (http_response_status_code) (rate(http_server_request_duration_seconds_count{'
                     + 'http_route="/invoices",http_request_method="POST"}[1m]))',
                     "legendFormat": "{{http_response_status_code}}", "datasource": ds}],
        "fieldConfig": {"defaults": {"min": 0, "unit": "reqps"}, "overrides": []},
    })
    return {"uid": DASHBOARD_UID, "title": "Ledgerline SLOs", "tags": ["ledgerline", "slo"],
            "time": {"from": "now-1h", "to": "now"}, "refresh": "30s", "schemaVersion": 39, "panels": panels}


# ---------------------------------------------------------------- the alert rules

def rules(prom: str) -> list[dict]:
    out = []
    for slo in SLOS:
        for severity, long_w, short_w, rate, meaning in ALERTS:
            out.append({
                "uid": f"slo-{slo.name}-{long_w}"[:40],
                "title": f"{slo.title}: burning budget ({long_w} and {short_w} > {rate:g}x)",
                "condition": "C",
                "data": [
                    {"refId": "A", "relativeTimeRange": {"from": 600, "to": 0}, "datasourceUid": prom,
                     "model": {"refId": "A", "expr": slo.burn_rate(long_w), "instant": True, "range": False}},
                    {"refId": "B", "relativeTimeRange": {"from": 600, "to": 0}, "datasourceUid": prom,
                     "model": {"refId": "B", "expr": slo.burn_rate(short_w), "instant": True, "range": False}},
                    {"refId": "C", "relativeTimeRange": {"from": 0, "to": 0}, "datasourceUid": "__expr__",
                     "model": {"refId": "C", "type": "math", "expression": f"$A > {rate} && $B > {rate}"}},
                ],
                # No traffic is nothing to measure, not an outage (that's what other alerts are for).
                "noDataState": "OK",
                "execErrState": "Error",
                "for": "1m",
                "labels": {"severity": severity, "slo": slo.name},
                "annotations": {
                    "summary": f"{slo.title}: error budget burning faster than {rate:g}x ({meaning})",
                    "description": f"Users see: {slo.user_sees}. Objective {slo.objective:.1%} over 30 days. "
                                   "Run scripts.slo_report for the numbers; Chapter 11 has the runbook.",
                },
            })
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    by_name("job_wait")  # fail early if app/slo.py changed shape

    if args.dry_run:
        print(json.dumps({"dashboard": dashboard("PROMETHEUS_UID"), "rules": rules("PROMETHEUS_UID")}, indent=2))
        return

    prom = prometheus_uid()
    if call("GET", f"/api/folders/{FOLDER_UID}", ok_missing=True) is None:
        call("POST", "/api/folders", {"uid": FOLDER_UID, "title": "Ledgerline SLOs"})
    call("POST", "/api/dashboards/db", {"dashboard": dashboard(prom), "folderUid": FOLDER_UID, "overwrite": True})
    group = {"title": RULE_GROUP, "folderUid": FOLDER_UID, "interval": 60, "rules": rules(prom)}
    for rule in group["rules"]:
        rule.update({"folderUID": FOLDER_UID, "ruleGroup": RULE_GROUP})
    call("PUT", f"/api/v1/provisioning/folder/{FOLDER_UID}/rule-groups/{RULE_GROUP}", group)
    print(f"Dashboard: {os.getenv('GRAFANA_PUBLIC_URL', 'http://localhost:3000')}/d/{DASHBOARD_UID}")
    print(f"Alert rules: {len(group['rules'])} in folder 'Ledgerline SLOs', group '{RULE_GROUP}' (evaluated every minute)")


if __name__ == "__main__":
    main()
