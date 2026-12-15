"""Where each SLO stands right now, from Prometheus (guide Chapter 11).

    docker compose run --rm --no-deps api python -m scripts.slo_report
    docker compose run --rm --no-deps api python -m scripts.slo_report --watch 30

For each SLO in app/slo.py: how many events were good over the last 5 minutes,
hour and 6 hours; the burn rate over each window; and which alerts would be
firing (both of an alert's windows over its burn rate). "no traffic" means no
events in that window: nothing to measure, which is not the same as good.
"""

import argparse
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import UTC, datetime

from app.slo import ALERTS, SLOS

PROMETHEUS = os.getenv("PROMETHEUS_URL", "http://otel-lgtm:9090")
WINDOWS = ["5m", "30m", "1h", "6h"]


def query(expr: str) -> float | None:
    url = f"{PROMETHEUS}/api/v1/query?" + urllib.parse.urlencode({"query": expr})
    with urllib.request.urlopen(url, timeout=10) as response:  # noqa: S310 (a configured, internal URL)
        body = json.load(response)
    if body.get("status") != "success":
        raise RuntimeError(f"Prometheus: {body.get('error', body)}")
    result = body["data"]["result"]
    if not result:
        return None
    value = float(result[0]["value"][1])
    return None if value != value else value  # NaN: 0 events / 0 events


def report() -> str:
    now = datetime.now(UTC).strftime("%H:%M:%S UTC")
    lines = [f"SLOs at {now} (Prometheus {PROMETHEUS})", ""]
    head = f"{'SLO':<22}{'target':>8}" + "".join(f"{'good ' + w:>12}" for w in WINDOWS) + "   burn 5m / 1h / 6h"
    lines += [head, "-" * len(head)]
    firing = []
    for slo in SLOS:
        good = {w: query(f"1 - {slo.error_ratio(w)}") for w in WINDOWS}
        burn = {w: query(slo.burn_rate(w)) for w in [*WINDOWS, "3d"]}
        cells = "".join(f"{('no traffic' if good[w] is None else f'{good[w]:.2%}'):>12}" for w in WINDOWS)
        burns = " / ".join("-" if burn[w] is None else f"{burn[w]:.1f}" for w in ["5m", "1h", "6h"])
        lines.append(f"{slo.name:<22}{slo.objective:>8.1%}{cells}   {burns}")
        for severity, long_w, short_w, rate, meaning in ALERTS:
            if (burn[long_w] or 0) > rate and (burn[short_w] or 0) > rate:
                firing.append(f"  {severity.upper():<7}{slo.title}: burn {burn[long_w]:.1f}x over {long_w} and "
                              f"{burn[short_w]:.1f}x over {short_w}, above {rate:g}x ({meaning})")
    lines += ["", "Alerts that would be firing:" if firing else "No SLO alerts would be firing.", *firing]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--watch", type=int, default=0, help="repeat every N seconds")
    args = parser.parse_args()
    while True:
        try:
            print(report(), flush=True)
        except OSError as exc:
            sys.exit(f"Can't reach Prometheus at {PROMETHEUS}: {exc}")
        if not args.watch:
            return
        print(flush=True)
        time.sleep(args.watch)


if __name__ == "__main__":
    main()
