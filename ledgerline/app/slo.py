"""Ledgerline's service level objectives (guide Chapter 11).

An SLO is a promise about what users experience, measured from the metrics the
app already exports (app/observability.py), with an error budget: the share
of events allowed to be bad over the window. Alerts fire on how FAST the
budget is being spent (the burn rate), not on single errors.

    burn rate = (bad events / all events over a window) / (1 - objective)

A burn rate of 1 spends exactly the budget over the SLO window (30 days); 14.4
spends 2% of it in an hour, which is worth waking someone for. Two windows,
one long and one short, must both be over the line: the long one says it's
been going on for a while, the short one that it's still happening, so the
alert clears soon after the problem does (Google SRE workbook, "Alerting on
SLOs").

These definitions feed scripts/slo_report.py (the numbers, from the command
line) and scripts/setup_grafana.py (a dashboard and alert rules).
"""

from dataclasses import dataclass

WINDOW_DAYS = 30


@dataclass(frozen=True)
class SLO:
    name: str
    title: str
    user_sees: str     # what breaking it looks like to a user
    objective: float   # share of events that must be good, e.g. 0.995
    good: str          # PromQL for the rate of good events, with $w for the window
    total: str         # PromQL for the rate of all events

    def error_ratio(self, window: str) -> str:
        return f"(1 - ({self.good.replace('$w', window)}) / ({self.total.replace('$w', window)}))"

    def burn_rate(self, window: str) -> str:
        return f"({self.error_ratio(window)} / {1 - self.objective:.6g})"


# Upload requests: the POST that saves an invoice. Labels follow OpenTelemetry's
# HTTP semantic conventions, as Prometheus stores them (dots become underscores).
# Bucket labels are "60" from some exporters and "60.0" from others: le=~ takes both.
UPLOAD = 'http_route="/invoices",http_request_method="POST"'

SLOS = [
    SLO(
        name="upload_availability",
        title="Uploads succeed",
        user_sees="An error page instead of 'uploaded'",
        objective=0.995,
        # 5xx is our fault; 4xx (bad file, rate limit, CSRF) is a correct answer.
        good='sum(rate(http_server_request_duration_seconds_count{' + UPLOAD + ',http_response_status_code!~"5.."}[$w]))',
        total='sum(rate(http_server_request_duration_seconds_count{' + UPLOAD + '}[$w]))',
    ),
    SLO(
        name="upload_latency",
        title="Uploads are fast",
        user_sees="The upload button spins for more than a second",
        objective=0.99,
        good='sum(rate(http_server_request_duration_seconds_bucket{' + UPLOAD + r',le=~"1|1\\.0"}[$w]))',
        total='sum(rate(http_server_request_duration_seconds_count{' + UPLOAD + '}[$w]))',
    ),
    SLO(
        name="job_wait",
        title="Extraction starts promptly",
        user_sees="An invoice sits at 'uploaded' for more than a minute",
        objective=0.95,
        good=r'sum(rate(ledgerline_jobs_wait_seconds_bucket{le=~"60|60\\.0"}[$w]))',
        total="sum(rate(ledgerline_jobs_wait_seconds_count[$w]))",
    ),
    SLO(
        name="extraction_success",
        title="Extraction succeeds",
        user_sees="'Extraction failed' on an invoice",
        objective=0.99,
        good='sum(rate(ledgerline_invoices_extracted_total{outcome!="extraction_failed"}[$w]))',
        total="sum(rate(ledgerline_invoices_extracted_total[$w]))",
    ),
]

# Multiwindow, multi-burn-rate alerts for a 30-day SLO (SRE workbook, table 5-8).
# (severity, long window, short window, burn rate, what that rate spends)
ALERTS = [
    ("page", "1h", "5m", 14.4, "2% of the 30-day budget per hour"),
    ("page", "6h", "30m", 6.0, "5% of the 30-day budget per 6 hours"),
    ("ticket", "3d", "6h", 1.0, "the whole budget in 30 days"),
]


def by_name(name: str) -> SLO:
    return next(s for s in SLOS if s.name == name)
